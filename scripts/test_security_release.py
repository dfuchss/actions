import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

script = Path(__file__).with_name("security-release.py")
specification = importlib.util.spec_from_file_location("security_release", script)
release = importlib.util.module_from_spec(specification)
sys.modules["security_release"] = release
specification.loader.exec_module(release)


def commit(subject="Change", login="dfuchss", paths=("src/main.rs",)):
    return release.Commit("0123456789abcdef", subject, login, list(paths))


ZBUS = release.Fix("zbus", "5.19.2", ["GHSA-v9rf-3vmw-55xv", "RUSTSEC-2026-0740"])

BRACKET_CHANGELOG = """# Changelog

## [Unreleased]

## [0.2.2] - 2026-12-28

### Fixed

- Something

[Unreleased]: https://github.com/dfuchss/hermod/compare/v0.2.2...HEAD
[0.2.2]: https://github.com/dfuchss/hermod/compare/v0.2.1...v0.2.2
"""

PLAIN_CHANGELOG = """# Changelog

## [Unreleased]

## 0.9.0

Highlights.
"""


class ClassificationTest(unittest.TestCase):
    def test_security_update(self):
        subject = "Update Rust crate zbus to v5.19.2 [SECURITY] (#67)"
        self.assertTrue(release.is_security_update(commit(subject, release.RENOVATE, ["Cargo.lock"])))
        self.assertFalse(release.is_security_update(commit(subject, "dfuchss", ["Cargo.lock"])))
        self.assertFalse(release.is_security_update(commit(subject, release.RENOVATE, [".github/workflows/a.yml"])))
        self.assertFalse(release.is_security_update(commit("Update x to v2", release.RENOVATE, ["Cargo.lock"])))

    def test_own_work(self):
        self.assertTrue(release.is_own_work(commit()))
        self.assertTrue(release.is_own_work(commit(login="")))
        self.assertFalse(release.is_own_work(commit(login=release.RENOVATE)))
        ignored = ["docs/a.png", ".github/CODEOWNERS", "app/README.md", "renovate.json", "LICENSE"]
        self.assertFalse(release.is_own_work(commit(paths=ignored)))
        self.assertFalse(release.is_own_work(commit(paths=[])))

    def test_next_development_cycle_only_counts_as_maven_bot(self):
        subject = "Prepare for next development cycle"
        self.assertFalse(release.is_own_work(commit(subject, "actions-user", ["pom.xml"])))
        self.assertTrue(release.is_own_work(commit(subject, "dfuchss", ["pom.xml"])))


class UpdateTest(unittest.TestCase):
    def test_titles(self):
        cases = {
            "Update Rust crate zbus to v5.19.2 [SECURITY] (#67)": ("zbus", "5.19.2"),
            "Update dependency org.foo:bar to v1.2.3 [SECURITY] (#12)": ("org.foo:bar", "1.2.3"),
            "Update foo monorepo [SECURITY] (#3)": ("the foo libraries", None),
            "Update dependency @types/node to v22 [SECURITY]": ("@types/node", "22"),
            "Update <img src=x> to v1 [SECURITY]": (None, None),
            "Something else [SECURITY]": (None, None),
        }
        for subject, expected in cases.items():
            with self.subTest(subject):
                self.assertEqual(release.parse_update(subject), expected)

    def test_advisories_only_from_the_advisory_part(self):
        body = (
            "[GHSA-v9rf-3vmw-55xv](https://redirect.github.com/advisories/GHSA-v9rf-3vmw-55xv) / RUSTSEC-2026-0740\n"
            "### Release Notes\nGHSA-aaaa-bbbb-cccc"
        )
        self.assertEqual(release.advisory_ids(body), ["GHSA-v9rf-3vmw-55xv", "RUSTSEC-2026-0740"])
        self.assertEqual(release.advisory_ids(None), [])

    def test_one_fix_per_package(self):
        fixes = [release.Fix("a", "1.0.1", ["X"]), release.Fix("b", "2", []), release.Fix("a", "1.0.2", ["Y", "X"])]
        self.assertEqual(release.merge_fixes(fixes), [release.Fix("a", "1.0.2", ["X", "Y"]), release.Fix("b", "2", [])])

    def test_fix_lines(self):
        self.assertEqual(
            release.fix_line(ZBUS),
            "- Updated zbus to 5.19.2, which fixes security problems "
            "([GHSA-v9rf-3vmw-55xv](https://github.com/advisories/GHSA-v9rf-3vmw-55xv), "
            "[RUSTSEC-2026-0740](https://rustsec.org/advisories/RUSTSEC-2026-0740.html))",
        )
        self.assertEqual(
            release.fix_line(release.Fix(None, None, [])), "- Updated libraries, which fixes security problems"
        )


class ChangelogTest(unittest.TestCase):
    def test_bracket_style(self):
        result = release.add_changelog_section(BRACKET_CHANGELOG, "0.2.2", "0.2.3", "2026-12-30", [ZBUS])
        self.assertIn("## [Unreleased]\n\n## [0.2.3] - 2026-12-30\n\n### Security\n\n- Updated zbus", result)
        self.assertIn(
            "[Unreleased]: https://github.com/dfuchss/hermod/compare/v0.2.3...HEAD\n"
            "[0.2.3]: https://github.com/dfuchss/hermod/compare/v0.2.2...v0.2.3\n",
            result,
        )

    def test_plain_style(self):
        result = release.add_changelog_section(PLAIN_CHANGELOG, "0.9.0", "0.9.1", "2026-12-30", [ZBUS])
        self.assertIn("## [Unreleased]\n\n## 0.9.1\n\nA maintenance release", result)
        self.assertIn("### Security\n\n#### All platforms\n\n- Updated zbus", result)
        self.assertIn("\n\n## 0.9.0\n", result)

    def test_unreleased(self):
        self.assertFalse(release.unreleased_has_content(BRACKET_CHANGELOG))
        self.assertFalse(release.unreleased_has_content("## [Unreleased]\n\n### Added\n\n## [1.0.0]\n\n- x\n"))
        self.assertTrue(release.unreleased_has_content("## [Unreleased]\n\n### Added\n\n- New\n\n## [1.0.0]\n"))


class VersionTest(unittest.TestCase):
    def test_bump_patch(self):
        self.assertEqual(release.bump_patch("0.9.9"), "0.9.10")
        with self.assertRaises(ValueError):
            release.bump_patch("1.0.0-rc.1")

    def test_cargo_toml(self):
        manifest = '[package]\nversion = "0.9.0"\n[workspace.package]\nedition = "2024"\nversion = "0.9.0"\n'
        self.assertEqual(
            release.set_workspace_version(manifest, "0.9.0", "0.9.1"),
            '[package]\nversion = "0.9.0"\n[workspace.package]\nedition = "2024"\nversion = "0.9.1"\n',
        )

    def test_cargo_lock_changes_only_own_packages(self):
        own = '[[package]]\nname = "own"\nversion = "0.9.0"\ndependencies = [\n "domain 0.9.0",\n]'
        registry = '[[package]]\nname = "domain"\nversion = "0.9.0"\nsource = "registry+x"'
        other = '[[package]]\nname = "other"\nversion = "0.9.0"'
        result = release.set_lock_versions("\n\n".join([own, registry, other]), ["own"], "0.9.0", "0.9.1")
        self.assertEqual(result, "\n\n".join([own.replace('version = "0.9.0"', 'version = "0.9.1"'), registry, other]))


def check(name, conclusion="success", status="completed", identifier=1):
    return {"id": identifier, "name": name, "status": status, "conclusion": conclusion}


class CheckTest(unittest.TestCase):
    def state(self, required, *runs):
        return release.evaluate_checks(required, list(runs))[0]

    def test_states(self):
        self.assertEqual(self.state(["a", "b"], check("a"), check("b", "skipped")), "ok")
        self.assertEqual(self.state(["a"], check("a", None, "queued")), "pending")
        self.assertEqual(self.state(["a"], check("a", "failure")), "blocked")
        self.assertEqual(self.state(["a"]), "blocked")
        self.assertEqual(self.state(["a"], check("before", None, "in_progress")), "pending")
        self.assertEqual(self.state(["a"], check("a"), check("extra", "failure")), "ok")

    def test_latest_run_counts(self):
        runs = check("a", identifier=2), check("a", "failure", identifier=1)
        self.assertEqual(self.state(["a"], *runs), "ok")

    def test_all_runs_without_required_checks(self):
        self.assertEqual(self.state([]), "blocked")
        self.assertEqual(self.state([], check("a")), "ok")
        self.assertEqual(self.state([], check("a"), check("b", "cancelled")), "blocked")


class IssueTest(unittest.TestCase):
    def test_marker_first_and_subjects_as_code(self):
        reasons = release.own_work_reasons([commit("Thank @someone for `this`")], None)
        body = release.issue_body([ZBUS], reasons)
        self.assertTrue(body.startswith(release.MARKER + "\n"))
        self.assertIn("`Thank @someone for 'this'`", body)

    def test_long_commit_list_is_cut(self):
        reasons = release.own_work_reasons([commit()] * 25, None)
        self.assertEqual(len(reasons), release.LISTED_COMMITS + 1)
        self.assertEqual(reasons[-1], "... and 5 more commits")

    def sent_requests(self, existing_issue):
        with (
            mock.patch.object(release, "find_issue", return_value=existing_issue),
            mock.patch.object(release, "gh_send") as send,
            mock.patch.object(release, "report"),
        ):
            release.open_or_update_issue("dfuchss/hermod", ["dfuchss"], "new text", dry_run=False)
        return [call.args for call in send.call_args_list]

    def test_new_issue_is_assigned(self):
        ((method, path, payload),) = self.sent_requests(None)
        self.assertEqual((method, path), ("POST", "repos/dfuchss/hermod/issues"))
        self.assertEqual(payload["assignees"], ["dfuchss"])

    def test_open_issue_is_updated_and_keeps_its_assignees(self):
        requests = self.sent_requests({"number": 24, "body": "old text"})
        self.assertEqual(requests, [("PATCH", "repos/dfuchss/hermod/issues/24", {"body": "new text"})])
        self.assertEqual(self.sent_requests({"number": 24, "body": "new text"}), [])


if __name__ == "__main__":
    unittest.main()
