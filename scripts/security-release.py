#!/usr/bin/env python3
"""Publishes one patch release for the security updates Renovate merged since the latest release.

Run by .github/workflows/security-release.yml, see docs/Security-Releases.md.
GH_TOKEN is used for everything except the release commit and tag of a Tauri app, which need PAT.
"""

import argparse
import base64
import datetime
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

RENOVATE = "renovate[bot]"
ACTIONS_BOT = "github-actions[bot]"
MARKER = "<!-- security-release -->"
ISSUE_TITLE = "Security updates wait for a release"
MAVEN_WORKFLOW = "maven-release.yml"
CALLER_WORKFLOW = ".github/workflows/security-release.yml"
RELEASE_FILES = ("Cargo.toml", "Cargo.lock", "CHANGELOG.md")
PASSED_CONCLUSIONS = {"success", "skipped", "neutral"}
LISTED_COMMITS = 20

PACKAGE_PATTERN = re.compile(r"@?[A-Za-z0-9][A-Za-z0-9._:/@-]*")
VERSION_PATTERN = re.compile(r"v?([0-9][A-Za-z0-9.+_-]*)")
UPDATE_SUBJECT = re.compile(
    r"update (?:rust crate |dependency |module )?(.+?)(?: to (\S+))? \[security\]", re.IGNORECASE
)
ADVISORY_ID = re.compile(r"\bGHSA(?:-[0-9a-z]{4}){3}\b|\bRUSTSEC-\d{4}-\d{4}\b")


@dataclass
class Commit:
    sha: str
    subject: str
    login: str
    paths: list


@dataclass
class Fix:
    package: str | None
    version: str | None
    advisories: list


# --- Decisions and texts (no input or output) ---


def is_security_update(commit):
    return (
        commit.login == RENOVATE
        and "[SECURITY]" in commit.subject
        and any(not path.startswith(".github/") for path in commit.paths)
    )


def is_release_relevant(path):
    return not (path.startswith(("docs/", ".github/")) or path.endswith(".md") or path in ("renovate.json", "LICENSE"))


def is_own_work(commit):
    if commit.login == RENOVATE:
        return False
    if commit.subject == "Prepare for next development cycle" and commit.login == "actions-user":
        return False
    return any(is_release_relevant(path) for path in commit.paths)


def parse_update(subject):
    """The package and version of a Renovate title; None for what is not safe to write into Markdown."""
    match = UPDATE_SUBJECT.search(subject)
    if not match:
        return None, None
    package, version = match.group(1), match.group(2)
    group = package.removesuffix(" monorepo")
    if not PACKAGE_PATTERN.fullmatch(group):
        return None, None
    if group != package:
        package = f"the {group} libraries"
    version_match = VERSION_PATTERN.fullmatch(version or "")
    return package, version_match.group(1) if version_match else None


def advisory_ids(pull_request_body):
    advisory_part = (pull_request_body or "").split("### Release Notes")[0]
    return list(dict.fromkeys(ADVISORY_ID.findall(advisory_part)))


def advisory_link(advisory):
    if advisory.startswith("GHSA-"):
        return f"[{advisory}](https://github.com/advisories/{advisory})"
    return f"[{advisory}](https://rustsec.org/advisories/{advisory}.html)"


def merge_fixes(fixes):
    """One fix per package, with the last version and all advisories. Expects the oldest first."""
    merged = {}
    for fix in fixes:
        earlier = merged.get(fix.package)
        advisories = (earlier.advisories if earlier else []) + fix.advisories
        merged[fix.package] = Fix(fix.package, fix.version, list(dict.fromkeys(advisories)))
    return list(merged.values())


def fix_line(fix):
    package = fix.package or "libraries"
    if package.startswith("@"):
        package = f"`{package}`"
    version = f" to {fix.version}" if fix.version else ""
    problems = "a security problem" if len(fix.advisories) == 1 else "security problems"
    links = f" ({', '.join(map(advisory_link, fix.advisories))})" if fix.advisories else ""
    return f"- Updated {package}{version}, which fixes {problems}{links}"


def unreleased_has_content(changelog):
    section = re.search(r"^## \[?Unreleased\]?.*?\n(.*?)(?=^## |^\[[^\]]+\]: |\Z)", changelog, re.MULTILINE | re.DOTALL)
    if not section:
        return False
    text = re.sub(r"<!--.*?-->", "", section.group(1), flags=re.DOTALL)
    return any(line.strip() and not line.startswith("#") for line in text.splitlines())


def add_changelog_section(changelog, old_version, new_version, date, fixes):
    """Adds the release in the style of the file: "## [X.Y.Z] - date" with links, or "## X.Y.Z" with highlights."""
    previous = re.search(r"^## (?!\[?Unreleased).*$", changelog, re.MULTILINE)
    insert_at = previous.start() if previous else len(changelog)
    bullets = "\n".join(map(fix_line, fixes))
    if previous and not previous.group().startswith("## ["):
        section = (
            f"## {new_version}\n\n"
            "A maintenance release with security updates of the libraries; there are no new features.\n\n"
            f"### Security\n\n#### All platforms\n\n{bullets}\n\n"
        )
    else:
        section = f"## [{new_version}] - {date}\n\n### Security\n\n{bullets}\n\n"
    changelog = changelog[:insert_at] + section + changelog[insert_at:]
    return re.sub(
        r"^\[Unreleased\]: (\S+/compare/)v\S+\.\.\.HEAD$",
        lambda link: (
            f"[Unreleased]: {link[1]}v{new_version}...HEAD\n[{new_version}]: {link[1]}v{old_version}...v{new_version}"
        ),
        changelog,
        flags=re.MULTILINE,
    )


def bump_patch(version):
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)
    if not match:
        raise ValueError(f"The version {version!r} is not of the form X.Y.Z")
    major, minor, patch = map(int, match.groups())
    return f"{major}.{minor}.{patch + 1}"


def set_workspace_version(cargo_toml, old_version, new_version):
    header = cargo_toml.index("[workspace.package]")
    updated, count = re.subn(
        rf'^(version\s*=\s*"){re.escape(old_version)}"',
        rf'\g<1>{new_version}"',
        cargo_toml[header:],
        count=1,
        flags=re.MULTILINE,
    )
    if count != 1:
        raise ValueError("No version found in [workspace.package] of Cargo.toml")
    return cargo_toml[:header] + updated


def set_lock_versions(cargo_lock, members, old_version, new_version):
    """Gives the workspace's own packages the new version; packages with a source are someone else's."""
    blocks = cargo_lock.split("\n\n")
    for index, block in enumerate(blocks):
        name = re.search(r'^name = "([^"]+)"$', block, re.MULTILINE)
        if name and name[1] in members and "\nsource = " not in block:
            blocks[index] = block.replace(f'\nversion = "{old_version}"', f'\nversion = "{new_version}"')
    updated = "\n\n".join(blocks)
    # Cargo writes "name version" in dependency lists when several packages share a name.
    for member in members:
        updated = updated.replace(f' "{member} {old_version}",', f' "{member} {new_version}",')
    return updated


def evaluate_checks(required, check_runs):
    """Returns ("ok" | "pending" | "blocked", descriptions). Without required checks all runs count."""
    latest = {}
    for run in sorted(check_runs, key=lambda run: run["id"]):
        latest[run["name"]] = run
    names = required or sorted(latest)
    if not names:
        return "blocked", ["No check has run on the head of the default branch"]
    missing = [name for name in names if name not in latest]
    unfinished = [name for name in names if name in latest and latest[name]["status"] != "completed"]
    failed = [
        name
        for name in names
        if name in latest
        and latest[name]["status"] == "completed"
        and latest[name]["conclusion"] not in PASSED_CONCLUSIONS
    ]
    if not failed:
        # A required check of a reusable workflow only appears once the jobs before it are done.
        running = [name for name, run in latest.items() if run["status"] != "completed"]
        if unfinished or (missing and running):
            return "pending", unfinished or missing
    problems = [f"Check {code(name)} failed ({latest[name]['conclusion']})" for name in failed]
    problems += [f"Check {code(name)} has not run on the head of the default branch" for name in missing]
    return ("blocked" if problems else "ok"), problems


def code(text):
    """Text of others as inline code, so that it cannot mention anyone or add Markdown."""
    return "`" + text.replace("`", "'") + "`"


def own_work_reasons(commits, changelog):
    own_commits = [commit for commit in commits if is_own_work(commit)]
    reasons = [f"Own work that is not released: {commit.sha[:8]} {code(commit.subject)}" for commit in own_commits]
    if len(reasons) > LISTED_COMMITS:
        reasons[LISTED_COMMITS:] = [f"... and {len(own_commits) - LISTED_COMMITS} more commits"]
    if changelog is not None and unreleased_has_content(changelog):
        reasons.append("`CHANGELOG.md` has entries under `## [Unreleased]`")
    return reasons


def issue_body(fixes, reasons):
    return "\n".join(
        [
            MARKER,
            "Security updates are merged but not released.",
            "",
            "### Waiting fixes",
            "",
            *map(fix_line, fixes),
            "",
            "### Why there is no automatic release",
            "",
            *(f"- {reason}" for reason in reasons),
            "",
            "### How to proceed",
            "",
            "- Own work that is not released: release it by hand, the fixes go with it.",
            "- Otherwise: solve what is listed above, then run the workflow `security-release` by hand (Actions tab) "
            "or wait for its next scheduled run.",
            "",
            "This issue is closed automatically once nothing waits for a release any more.",
        ]
    )


# --- git, GitHub and cargo ---


class ReleaseError(Exception):
    pass


def run(arguments, directory=None, token=None, stdin=None):
    environment = os.environ | ({"GH_TOKEN": token} if token else {})
    result = subprocess.run(
        arguments, cwd=directory, env=environment, input=stdin, capture_output=True, encoding="utf-8"
    )
    if result.returncode != 0:
        raise ReleaseError(f"{' '.join(arguments[:4])} failed: {(result.stderr or result.stdout).strip()}")
    return result.stdout


def gh_get(path):
    return json.loads(run(["gh", "api", path]))


def gh_pages(path):
    return json.loads(run(["gh", "api", "--paginate", "--slurp", path]))


def gh_send(method, path, payload, token=None):
    arguments = ["gh", "api", "--method", method, path, "--input", "-"]
    return json.loads(run(arguments, token=token, stdin=json.dumps(payload)))


def git(checkout, *arguments):
    return run(["git", "-c", "core.quotePath=false", *arguments], directory=checkout)


def changed_paths(checkout, sha, is_merge):
    if is_merge:
        # Only what the merge itself changed compared with an automatic merge; merged commits count on their own.
        output = git(checkout, "log", "-1", "--remerge-diff", "--name-only", "--format=", sha)
    else:
        output = git(checkout, "diff-tree", "--no-commit-id", "--name-only", "-r", sha)
    return [line for line in output.splitlines() if line]


def commits_since(repository, checkout, base_tag, head):
    """The unreleased commits, oldest first. Authors come from the API, git's author names can be forged."""
    pages = gh_pages(f"repos/{repository}/compare/{base_tag}...{head}?per_page=100")
    logins = {commit["sha"]: (commit["author"] or {}).get("login", "") for page in pages for commit in page["commits"]}
    log = git(checkout, "log", "--reverse", "--topo-order", "--format=%H%x1f%P%x1f%s", f"{base_tag}..{head}")
    commits = []
    for line in log.splitlines():
        sha, parents, subject = line.split("\x1f", 2)
        paths = changed_paths(checkout, sha, " " in parents)
        commits.append(Commit(sha, subject, logins.get(sha, ""), paths))
    return commits


def security_fix(repository, commit):
    pull_requests = gh_get(f"repos/{repository}/commits/{commit.sha}/pulls")
    body = next((pull["body"] for pull in pull_requests if pull["user"]["login"] == RENOVATE), "")
    return Fix(*parse_update(commit.subject), advisory_ids(body))


def check_state(repository, branch, head):
    rules = [rule for page in gh_pages(f"repos/{repository}/rules/branches/{branch}?per_page=100") for rule in page]
    required = [
        check["context"]
        for rule in rules
        if rule["type"] == "required_status_checks"
        for check in rule["parameters"]["required_status_checks"]
    ]
    # This workflow's own runs are attached to the head too and must not count.
    caller = os.environ.get("GITHUB_WORKFLOW_REF", "").partition("@")[0].removeprefix(f"{repository}/")
    workflow_pages = gh_pages(f"repos/{repository}/actions/runs?head_sha={head}&per_page=100")
    own_suites = {
        workflow["check_suite_id"]
        for page in workflow_pages
        for workflow in page["workflow_runs"]
        if workflow["path"].partition("@")[0] == (caller or CALLER_WORKFLOW)
    }
    check_pages = gh_pages(f"repos/{repository}/commits/{head}/check-runs?filter=latest&per_page=100")
    check_runs = [
        check for page in check_pages for check in page["check_runs"] if check["check_suite"]["id"] not in own_suites
    ]
    return evaluate_checks(required, check_runs)


def workspace_members(checkout):
    """The names of the workspace's packages that inherit the workspace version."""
    patterns = tomllib.loads((checkout / "Cargo.toml").read_text("utf-8"))["workspace"]["members"]
    directories = [match for pattern in patterns for match in glob.glob(pattern, root_dir=checkout)]
    names = []
    for directory in ["."] + directories:
        package = tomllib.loads((checkout / directory / "Cargo.toml").read_text("utf-8")).get("package", {})
        if package.get("version") == {"workspace": True}:
            names.append(package["name"])
    return names


def read_version(checkout, base_tag):
    manifest = tomllib.loads((checkout / "Cargo.toml").read_text("utf-8"))
    version = manifest.get("workspace", {}).get("package", {}).get("version")
    if not version:
        raise ReleaseError("Cargo.toml has no [workspace.package] version")
    tag = f"v{version}"
    if tag != base_tag or not git(checkout, "tag", "--list", tag):
        raise ReleaseError(
            f"Cargo.toml has version {version}, but the latest release is {base_tag}. "
            f"A release of {tag} is under way or got stuck; finish it by hand. Nothing was changed."
        )
    return version


def release_files(checkout, old_version, new_version, fixes):
    contents = {name: (checkout / name).read_text("utf-8") for name in RELEASE_FILES}
    today = datetime.datetime.now(datetime.UTC).date().isoformat()
    return {
        "Cargo.toml": set_workspace_version(contents["Cargo.toml"], old_version, new_version),
        "Cargo.lock": set_lock_versions(contents["Cargo.lock"], workspace_members(checkout), old_version, new_version),
        "CHANGELOG.md": add_changelog_section(contents["CHANGELOG.md"], old_version, new_version, today, fixes),
    }


def verify_lock(checkout, files):
    """Lets cargo check that the lock file needs no further change; the checkout is restored afterwards."""
    if not shutil.which("cargo"):
        print("cargo is not installed, Cargo.lock is not verified")
        return
    originals = {name: (checkout / name).read_bytes() for name in files}
    try:
        for name, content in files.items():
            (checkout / name).write_text(content, "utf-8")
        run(["cargo", "update", "--workspace", "--locked"], directory=checkout)
    finally:
        for name, content in originals.items():
            (checkout / name).write_bytes(content)


def push_release(repository, branch, head, new_version, files, token):
    additions = [
        {"path": name, "contents": base64.b64encode(content.encode()).decode()} for name, content in files.items()
    ]
    mutation = "mutation($input: CreateCommitOnBranchInput!) { createCommitOnBranch(input: $input) { commit { oid } } }"
    commit_input = {
        "branch": {"repositoryNameWithOwner": repository, "branchName": branch},
        "message": {"headline": f"Release {new_version}"},
        "expectedHeadOid": head,
        "fileChanges": {"additions": additions},
    }
    payload = {"query": mutation, "variables": {"input": commit_input}}
    answer = json.loads(run(["gh", "api", "graphql", "--input", "-"], token=token, stdin=json.dumps(payload)))
    commit = answer["data"]["createCommitOnBranch"]["commit"]["oid"]
    try:
        gh_send("POST", f"repos/{repository}/git/refs", {"ref": f"refs/tags/v{new_version}", "sha": commit}, token)
    except ReleaseError as error:
        raise ReleaseError(
            f"The release commit {commit} is on {branch}, but the tag v{new_version} is missing. Create it with: "
            f"gh api repos/{repository}/git/refs -f ref=refs/tags/v{new_version} -f sha={commit}\n{error}"
        ) from error
    return commit


def maven_release_is_running(repository):
    runs = gh_get(f"repos/{repository}/actions/workflows/{MAVEN_WORKFLOW}/runs?per_page=30")["workflow_runs"]
    return any(workflow["status"] != "completed" for workflow in runs)


def find_issue(repository):
    pages = gh_pages(f"repos/{repository}/issues?state=open&creator=github-actions%5Bbot%5D&per_page=100")
    matches = [
        issue
        for page in pages
        for issue in page
        if "pull_request" not in issue
        and issue["user"]["login"] == ACTIONS_BOT
        and MARKER in (issue["body"] or "")
    ]
    return min(matches, key=lambda issue: issue["number"], default=None)


# --- One run ---


def report(text):
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as file:
            file.write(text + "\n\n")


def open_or_update_issue(repository, assignees, body, dry_run):
    issue = find_issue(repository)
    if issue and issue["body"].replace("\r\n", "\n").strip() == body.strip():
        report(f"Issue #{issue['number']} is up to date.")
        return
    action = f"Update issue #{issue['number']}" if issue else "Open an issue"
    report(f"{action}: {ISSUE_TITLE}\n\n{body}")
    if dry_run:
        return
    if issue:
        gh_send("PATCH", f"repos/{repository}/issues/{issue['number']}", {"body": body})
    else:
        gh_send("POST", f"repos/{repository}/issues", {"title": ISSUE_TITLE, "body": body, "assignees": assignees})


def close_issue(repository, comment, dry_run):
    issue = find_issue(repository)
    if not issue:
        return
    report(f"Close issue #{issue['number']}: {comment}")
    if dry_run:
        return
    path = f"repos/{repository}/issues/{issue['number']}"
    gh_send("POST", f"{path}/comments", {"body": comment})
    gh_send("PATCH", path, {"state": "closed"})


def release_maven(repository, branch, dry_run):
    if maven_release_is_running(repository):
        report(f"A run of {MAVEN_WORKFLOW} is not finished yet, nothing to do.")
        return
    report(f"Release: start {MAVEN_WORKFLOW} on {branch}.")
    if not dry_run:
        run(["gh", "workflow", "run", MAVEN_WORKFLOW, "--repo", repository, "--ref", branch])
    close_issue(repository, "A release was started.", dry_run)


def release_tauri(repository, checkout, branch, head, old_version, fixes, dry_run):
    new_version = bump_patch(old_version)
    files = release_files(checkout, old_version, new_version, fixes)
    verify_lock(checkout, files)
    changelog = files["CHANGELOG.md"]
    section = re.search(rf"^## \[?{re.escape(new_version)}\b.*?(?=^## |\Z)", changelog, re.MULTILINE | re.DOTALL)
    report(f"Release {new_version} with this changelog section:\n\n{section.group().rstrip()}")
    if not dry_run:
        commit = push_release(repository, branch, head, new_version, files, os.environ["PAT"])
        report(f"Pushed commit {commit} and tag v{new_version}.")
    close_issue(repository, f"Release {new_version} is on its way.", dry_run)


def security_release(repository, kind, checkout, dry_run):
    project = gh_get(f"repos/{repository}")
    branch = project["default_branch"]
    head = git(checkout, "rev-parse", "HEAD").strip()
    try:
        base_tag = gh_get(f"repos/{repository}/releases/latest")["tag_name"]
        git(checkout, "merge-base", "--is-ancestor", f"refs/tags/{base_tag}", head)
    except ReleaseError as error:
        raise ReleaseError(f"The tag of a published latest release must be an ancestor of {branch}. {error}") from error

    commits = commits_since(repository, checkout, base_tag, head)
    fixes = merge_fixes([security_fix(repository, commit) for commit in commits if is_security_update(commit)])
    if not fixes:
        report(f"Nothing to do: no unreleased security update since {base_tag}.")
        close_issue(repository, "Nothing waits for a release any more.", dry_run)
        return
    report("\n".join([f"Unreleased security updates since {base_tag}:", "", *map(fix_line, fixes)]))

    if kind == "tauri":
        version = read_version(checkout, base_tag)
        reasons = own_work_reasons(commits, (checkout / "CHANGELOG.md").read_text("utf-8"))
        if not os.environ.get("PAT"):
            reasons.append("The caller passes no secret `PAT`, which is needed to push the release")
        if not reasons:
            state, problems = check_state(repository, branch, head)
            if state == "pending":
                report(f"Checks are still running, the next run tries again: {', '.join(map(code, problems))}")
                return
            reasons = problems
    else:
        reasons = own_work_reasons(commits, None)

    if reasons:
        # Issues cannot be assigned to an organization.
        assignees = [project["owner"]["login"]] if project["owner"]["type"] == "User" else []
        open_or_update_issue(repository, assignees, issue_body(fixes, reasons), dry_run)
    elif kind == "tauri":
        release_tauri(repository, checkout, branch, head, version, fixes, dry_run)
    else:
        release_maven(repository, branch, dry_run)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="OWNER/NAME")
    parser.add_argument("--kind", required=True, choices=["tauri", "maven"])
    parser.add_argument("--directory", required=True, type=Path, help="full clone at the head of the default branch")
    parser.add_argument("--dry-run", action="store_true", help="only show what would happen")
    arguments = parser.parse_args()
    try:
        security_release(arguments.repo, arguments.kind, arguments.directory.resolve(), arguments.dry_run)
    except (ReleaseError, ValueError) as error:
        report(f"Failed: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()
