## github-release.yml
Create a new GitHub Release (Aggregate logs from "Maven Dependency Updates" action)

```yml
name: Create Release
on:
  workflow_dispatch:
  push:
    # Publish `v1.2.3` tags as releases.
    tags:
      - v*

jobs:
  release:
    uses: <<REPO>>/.github/workflows/github-release.yml@main
    
```

## docs.yml
Mirror `docs/` into the repository's GitHub wiki (`Home.md` is the start page, `_Sidebar.md` the navigation). The wiki's content is replaced on every run; links to the repository use the placeholder `<<REPO>>`. Needs the secret `PAT_TOKEN` (a personal access token that can push to the wiki), and the wiki must be initialised once by creating a first page.

```yml
name: docs

on:
  push:
    branches: [main]
    paths: ['docs/**', '.github/workflows/docs.yml']
  workflow_dispatch:

permissions:
  contents: read

jobs:
  docs:
    uses: <<REPO>>/.github/workflows/docs.yml@main
    secrets: inherit
```
