# Publishing docsync (maintainers)

Users never need this page. It covers making the Action installable by other people.

## GitHub Action and Marketplace

The repo is public and the Action is listed on the Marketplace as **docsync-action** (the name
`docsync` was already taken, so `name:` in `action.yml` is `docsync-action`; the repository is still
`rk-vashista/docsync`, which is what users put in `uses:`).

To ship a new version, follow the release steps in the PyPI section below: bump the version, tag
`vX.Y.Z` and push. `release.yml` publishes to PyPI and creates the GitHub release. The Marketplace
listing follows the latest release; to list a release, edit it on GitHub and tick **Publish this
Action to the GitHub Marketplace** (the category and developer agreement were done once).

The floating major tag (`v1`, `v2`, ...) is only moved from `v1.0.0` onward; while the version is
`0.x` users pin an exact tag such as `@v0.1.1`, or use `@main`.

## PyPI (`docsync-ai`)

The package is published as `docsync-ai` (the `docsync` name on PyPI belongs to another project).
The import name and the command are still `docsync`.

**Releasing is automatic.** Bump `version` in `pyproject.toml`, commit, then tag and push:

```bash
git tag v0.2.0 && git push origin v0.2.0
```

`.github/workflows/release.yml` then: checks the tag matches the `pyproject.toml` version, runs
lint and tests, builds the sdist and wheel, runs `twine check`, publishes to PyPI, and creates a
GitHub release with the files attached. For `v1.0.0` and later it also moves the floating major tag
so Action users can write `@v1`.

**One-time PyPI setup** (pick one):

- *Trusted publishing (recommended, no secrets):* on PyPI go to the project's *Publishing* settings
  and add a GitHub publisher: owner `rk-vashista`, repository `docsync`, workflow `release.yml`,
  environment `pypi`.
- *API token:* create a **project-scoped** token for `docsync-ai` and save it as the repository
  secret `PYPI_API_TOKEN` (*Settings → Secrets and variables → Actions*). The workflow uses it when
  present.

A PyPI version number can never be reused, so every release needs a new version. To dry-run the
build locally: `uv build && uvx twine check dist/*`.

## Before announcing

- Run `docsync eval` with your provider and refresh the numbers in the README's Accuracy section.
- Do one real-repo trial (fork FastAPI or Pydantic, install the Action with `dry-run: true`).
