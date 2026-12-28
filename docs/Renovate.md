Shared [Renovate](https://docs.renovatebot.com) presets. A repository extends one of them in its `renovate.json` and adds only the rules it needs on top; a change to a preset applies everywhere with the next Renovate run.

| Preset | |
|---|---|
| `renovate-preset` | Recommended defaults, releases must be 7 days old, minor and patch updates are merged automatically once the checks passed, all kotlinx-serialization artifacts in one pull request |
| `renovate-tauri` | `renovate-preset`, and the Linux runners stay on the oldest supported Ubuntu LTS (for the [Tauri Workflows](Tauri-Workflows)) |

```json
{
  "$schema": "https://docs.renovatebot.com/renovate-schema.json",
  "extends": ["local><<REPO>>:renovate-preset"]
}
```

Security updates do not wait the 7 days. Renovate finds them in the OSV database (direct dependencies) and in the repository's Dependabot alerts (also indirect ones), so turn on the alerts in every new repository: `gh api -X PUT repos/<owner>/<repo>/vulnerability-alerts`. Leave Dependabot's own security updates off.

Lock file maintenance refreshes the indirect dependencies, which Renovate does not update one by one, in one automerged pull request per repository.
