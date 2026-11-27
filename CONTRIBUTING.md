# Contributing

## Workflow

1. Branch from `main`, commit as you like, push, open a pull request.
2. **Give the PR a [Conventional Commits](https://www.conventionalcommits.org/) title**, for example
   `feat: add attach_network command` or `fix(stop_vm): handle VMs that are already off`.
   Pull requests are squash-merged, and the PR title becomes the commit message on `main`.
   Commit messages on your branch don't matter.
3. CI checks the title, lints and tests. `ci-ok` must pass before merging.
4. Squash-merge. The branch is deleted automatically.

## How the title picks the version

| PR title | Version bump |
|---|---|
| `fix: ...`, `perf: ...`, `docs: ...` | patch: 0.4.1 -> 0.4.2 |
| `feat: ...` | minor: 0.4.1 -> 0.5.0 |
| `feat!: ...` or a `BREAKING CHANGE:` footer | minor while < 1.0, major after |
| `refactor`, `test`, `ci`, `chore`, `build`, `style` | no release, not in the changelog |

`docs:` changes appear in the changelog, so release-please counts them as releasable (patch).

## Releases

[release-please](https://github.com/googleapis/release-please) runs on every merge to `main`.
It opens or updates a **Release PR** (`chore(main): release X.Y.Z`) that bumps the version in
`pyproject.toml` and `uv.lock` and updates `CHANGELOG.md`. Nothing is released until you merge
that PR. Merging it tags `vX.Y.Z` and creates the GitHub Release. Several features can go out
in one release.

Releases are not published to PyPI. Install one with
`uv tool install git+https://github.com/Jitter00/teg@vX.Y.Z`.

## Local checks

```bash
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

## Repository setup (maintainers, once)

1. **Merging.** Settings → General → Pull Requests: allow only squash merging, default commit
   message *Pull request title*, and automatically delete head branches.
2. **Branch rules.** Settings → Rules → ruleset `protect-main` for the default branch: require
   a pull request, require the status check `ci-ok`, block force pushes and deletion.
   Create it from the file in the repository:
   `gh api -X POST repos/Jitter00/teg/rulesets --input .github/rulesets/protect-main.json`
   (GitHub Free enforces rulesets only on public repositories.)
3. **Release token.** Create a fine-grained personal access token limited to this repository with
   *Contents* and *Pull requests* read/write, and save it as the repository secret
   `RELEASE_PLEASE_TOKEN`. Without it, release-please falls back to `GITHUB_TOKEN`, and PRs it
   opens that way don't trigger CI, so the Release PR could never pass `ci-ok`.
