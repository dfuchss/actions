# Security Releases
Renovate merges security updates by itself, but somebody has to release them. `security-release.yml` checks a project on a schedule and publishes **one** patch release for all security updates that are merged but not released. It works for Tauri apps and for Maven projects.

## What one run does
1. It looks for unreleased security updates: commits since the latest release by `renovate[bot]` with `[SECURITY]` in the subject that change something outside `.github/`. Without any it does nothing, and closes its issue if one is still open.
2. It does not release if the default branch holds unreleased work of your own: a commit not by Renovate that changes more than `docs/`, `.github/`, `*.md`, `renovate.json` and `LICENSE`, or (Tauri) an entry under `## [Unreleased]` in `CHANGELOG.md`. Instead it opens the issue "Security updates wait for a release", assigned to the owner of the repository (unless that is an organization), updates it while this lasts and closes it afterwards.
3. Tauri only: the required checks of the default branch must have passed on its head (without required checks: all checks on it). While they run, the next run tries again; if one failed or is missing, the issue says so. A commit with `[skip ci]` at the head has no checks, so nothing is released until a later commit has run them.
4. It releases:
   - **Tauri**: patch version + 1 in `Cargo.toml` and `Cargo.lock`, a changelog section, the commit `Release X.Y.Z` and the tag `vX.Y.Z`, which starts your release workflow. If the version in `Cargo.toml` is not the latest release, the run fails and changes nothing: an earlier release is under way or got stuck.
   - **Maven**: it starts your `maven-release.yml` ([Maven Workflows](Maven-Workflows)), unless a run of it is not finished yet. A failing Maven release is started again by every later run until it succeeds.

A security fix that was merged without `[SECURITY]` in the subject, for example one updated by hand, is not noticed.

## Caller for a Tauri app
`.github/workflows/security-release.yml`. Give each project another minute in the schedule, and keep the file name, so that the workflow can tell its own runs from your checks.

```yml
name: security-release

on:
  schedule:
    - cron: '17 */6 * * *'
  workflow_dispatch:
    inputs:
      dry-run:
        description: Only show what would happen
        type: boolean
        default: false

permissions:
  contents: read
  checks: read
  actions: read
  pull-requests: read
  issues: write

jobs:
  security-release:
    uses: <<REPO>>/.github/workflows/security-release.yml@main
    with:
      kind: tauri
      dry-run: ${{ inputs.dry-run || false }}
    secrets:
      PAT: ${{ secrets.PAT }}
```

## Caller for a Maven project
The project needs a `maven-release.yml` with `workflow_dispatch` that passes its own secret `PAT`.

```yml
name: security-release

on:
  schedule:
    - cron: '43 */6 * * *'
  workflow_dispatch:
    inputs:
      dry-run:
        description: Only show what would happen
        type: boolean
        default: false

permissions:
  contents: read
  pull-requests: read
  issues: write
  actions: write

jobs:
  security-release:
    uses: <<REPO>>/.github/workflows/security-release.yml@main
    with:
      kind: maven
      dry-run: ${{ inputs.dry-run || false }}
```

## Permissions and secrets
| Permission | Tauri | Maven | Used for |
|---|---|---|---|
| `contents` | `read` | `read` | Checkout, releases and commits |
| `pull-requests` | `read` | `read` | The advisories named in Renovate's pull requests |
| `issues` | `write` | `write` | The issue |
| `checks` | `read` | | The checks on the default branch |
| `actions` | `read` | `write` | Finding its own runs (Tauri), starting `maven-release.yml` (Maven) |

A release is pushed with a personal access token in the secret `PAT`, because `GITHUB_TOKEN` cannot push past the required checks of the default branch (the token's owner must be allowed to), and a tag it pushes starts no other workflow.

- **Tauri**: this workflow pushes commit and tag itself, so the caller passes `PAT`. Without it nothing is released and the issue says so. GitHub signs the commit; the tag is not signed.
- **Maven**: your `maven-release.yml` pushes, with the `PAT` it already gets. This workflow only starts it, which `GITHUB_TOKEN` with `actions: write` may do, so the caller passes no secret.

## By hand
Actions > security-release > Run workflow does the same as a scheduled run, at once and with the same checks. With `dry-run` it only shows what would happen, in the log and the run summary.

```sh
gh workflow run security-release.yml
gh workflow run security-release.yml -f dry-run=true
```

## Schedules switch off
In a public repository GitHub disables scheduled workflows after 60 days without activity. Turn it on again with:

```sh
gh workflow enable security-release.yml
```
