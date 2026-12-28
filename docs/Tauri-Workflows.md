Workflows for Rust + Tauri v2 apps with a Leptos UI built by Trunk. They expect the toolchain in `rust-toolchain.toml` (with the `wasm32-unknown-unknown` target), the checks in `scripts/check.sh` and the version only in the workspace `Cargo.toml` (`tauri.conf.json` must not set one). The build output is expected in `target/` of the repository.

## tauri-setup
Composite action used by the workflows below (after checkout): Rust from `rust-toolchain.toml`, the Rust cache, Trunk and optionally the Tauri CLI (both prebuilt via `taiki-e/install-action`) and the Linux system packages.

| Input | Default | |
|---|---|---|
| `cache-key` | `''` | Extra key for the Rust cache |
| `targets` | `''` | Extra Rust targets |
| `tauri-cli` | `'false'` | Install the Tauri CLI |
| `linux-packages` | `'false'` | Install the packages Tauri needs on Linux |
| `extra-packages` | `''` | Extra apt packages (with `linux-packages`) |
| `debug` | `'false'` | For debug builds: build the UI (always release profile) without LTO |

Only runs on the default branch save the Rust cache; pull requests and tags restore it.

## tauri-check.yml
Runs `scripts/check.sh` as the jobs "Check macOS arm64", "Check Linux x86_64" (Ubuntu 24.04) and "Check Windows x86_64" (Git Bash). Changes that touch only paths matching `docs-pattern` skip them (skipped jobs count as passed for required checks); the output `code` says whether they ran. In the caller the check names become `<job id> / Check macOS arm64` and so on. Inputs: `docs-pattern`, `extra-packages` (for the Linux check).

## tauri-build.yml
Builds `<slug>-macos-{arm64,x86_64}.zip`, `<slug>-linux-{x86_64,aarch64}` and `.AppImage`, `<slug>-windows-x86_64.exe`. The macOS bundles are signed ad hoc as a whole unless the app's own configuration (`signingIdentity`) has signed them; without an Apple certificate users still have to allow the first start. With `debug: true` these are debug builds with a `-debug` suffix, kept as workflow artifacts for two weeks. Otherwise it is a release: the tag must be `v<version>` (outside a tag run the tag is derived from the version), the `release` job writes `SHA256SUMS` and the release notes (the `CHANGELOG.md` section `## X.Y.Z` or `## [X.Y.Z] - date` plus `install-template` with `{{version}}` and `{{tag}}` replaced) and, with `publish: true`, creates the GitHub Release (the calling job needs `contents: write`); without it the files are uploaded as the artifact `release-<tag>` (a dry run).

Inputs: `package` (Cargo package and binary), `slug` (asset prefix, default the package), `app-name` (product name: `<app-name>.app`, release title), `bundle-id`, `app-dir` (default `app/src-tauri`), `extra-packages` (apt, Linux builds), `appimage-check` (script in the caller that checks the AppImage), `debug`, `publish`, `install-template` (default `.github/release-install.md`).

```yml
name: check

on:
  push:
    branches: [main]
  pull_request:

permissions:
  contents: read

jobs:
  check:
    uses: <<REPO>>/.github/workflows/tauri-check.yml@main

  debug-builds:
    needs: check
    if: needs.check.outputs.code == 'true'
    uses: <<REPO>>/.github/workflows/tauri-build.yml@main
    with:
      package: myapp
      app-name: MyApp
      bundle-id: org.example.myapp
      debug: true
```

```yml
name: release

on:
  push:
    tags: ['v*']
  workflow_dispatch:

permissions:
  contents: read

jobs:
  release:
    uses: <<REPO>>/.github/workflows/tauri-build.yml@main
    permissions:
      contents: write
    with:
      package: myapp
      app-name: MyApp
      bundle-id: org.example.myapp
      publish: ${{ github.event_name == 'push' }}
```
