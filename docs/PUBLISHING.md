# Publishing docsync (maintainers)

Users never need this page. It covers making the Action installable by other people.

## While the repo is private

Nothing needs publishing. The Action and the CLI work from a private repo:

- **Other private repos you own** can use it once you open access: in the docsync repo, *Settings
  → Actions → General → Access* and choose *Accessible from repositories owned by the user* (or
  the organization). Then `uses: rk-vashista/docsync@main` works in those repos.
- **Public repos cannot use a private Action.** Making docsync public is what lets anyone else
  install it.
- Until you push a release tag, reference the Action by branch (`@main`). Tags such as `@v1` only
  exist after step 2 below.

## Making it public and listing on the Marketplace

1. Make the repo **public**. `action.yml` is already at the root, which the Marketplace requires.
   Check that the Action `name` in `action.yml` ("docsync") is not already taken on the
   Marketplace; if it is, rename it.
2. Tag a release: `git tag v1.0.0 && git push origin v1.0.0`. The bundled `release.yml` then
   creates the GitHub release and moves the floating `v1` tag, so users can write `@v1`.
3. On the release page choose *Edit*, tick **Publish this Action to the GitHub Marketplace**, pick a
   category, and accept the Marketplace developer agreement (one time per account).
4. For each later release repeat step 2 with `v1.1.0`, `v1.2.0`, ... The `v1` tag keeps moving.
   Use `v2.0.0` for breaking changes.

## PyPI (`docsync-ai`)

The package is published as `docsync-ai` (the `docsync` name on PyPI belongs to another project).
The import name and the command are still `docsync`.

**Releasing is automatic.** Bump `version` in `pyproject.toml`, commit, then tag and push:

```bash
git tag v0.2.0 && git push origin v0.2.0
```

`.github/workflows/release.yml` then: checks the tag matches the `pyproject.toml` version, runs
lint and tests, builds the sdist and wheel, runs `twine check`, publishes to PyPI, and creates a
GitHub release with the files attached. For `v1` and later it also moves the floating major tag so
Action users can write `@v1`.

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
