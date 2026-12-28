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
