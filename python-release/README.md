# python-release

Composite actions for releasing a Python package from a version tag.
They make the decisions in the AIBS Informatics release workflows: **Bump Version**, **Release** and **Tag Latest**.
Each action runs one subcommand of [`release_tools.py`](release_tools.py), which holds the logic, and [`test_release_tools.py`](test_release_tools.py) tests it.

## Actions

| Action | Used by | What it does | Needs a checkout |
| --- | --- | --- | --- |
| [`next-version`](next-version/action.yml) | Bump Version | Asks the calling repository's bump-my-version for the new version from `part`, or takes `version`, and refuses one that is malformed, not newer or already tagged; refuses a final-release `part` on a pre-release, which would skip the pre-release's final version, and warns when an explicit `version` skips it; on a `release/X.Y.x` branch (its `ref` input, by default `github.ref`), refuses a version outside the `X.Y` line, so the next minor or major version is bumped on the default branch, and refuses any other `release/*` branch | Yes, with tags and bump-my-version |
| [`bump-summary`](bump-summary/action.yml) | Bump Version | Writes what the run pushed, or would push, to the run's summary | No |
| [`describe-tag`](describe-tag/action.yml) | Release | Fails unless the run is on a release tag, and returns `version`, `version-tag`, `short-version` and `is-prerelease` | No |
| [`rank-release`](rank-release/action.yml) | Release | Whether a tag is the highest final release, and the highest of its `X.Y` line, from the repository's tags through the API | No |
| [`check-distribution`](check-distribution/action.yml) | Release | Fails unless a directory holds exactly the project's wheel and sdist at a version, ignoring hidden files such as the `.gitignore` that `uv build` writes | Yes |
| [`check-release`](check-release/action.yml) | Release | Whether the GitHub release already has its wheel and sdist, deleting assets a failed upload left behind | Yes |
| [`check-latest`](check-latest/action.yml) | Tag Latest | Whether the `latest` git tag may move to a release tag, and the commit it points at | Yes, with tags |

Each `action.yml` documents its inputs and outputs.

## What a calling repository needs

- Versions are canonical [PEP 440](https://peps.python.org/pep-0440/): `X.Y.Z` for a final release and `X.Y.Z{a|b|rc}N`, with N from 1, for a pre-release.
  Release tags are `v<version>`.
- `pyproject.toml` has `[project] name`, which `check-distribution` and `check-release` use for the file names.
- `next-version` runs the repository's own bump-my-version, at `.venv/bin/bump-my-version` unless its `bump-my-version` input names another command (for example `uv run bump-my-version`).
  `uv sync` installs it there when bump-my-version is in the project's dependencies.
  bump-my-version reads the current version and works out `major`, `minor`, `patch`, `pre_n` and `pre_l` with the repository's configuration.
  `premajor`, `preminor` and `prepatch` give the first alpha of what `major`, `minor` or `patch` gives (`1.1.0` to `1.2.0a1`), and `release` drops the pre-release (`1.2.0rc2` to `1.2.0`).
  `next-version` then refuses a version that is not canonical PEP 440 as above.
  For example, with `"{major}.{minor}"` as the last `serialize` format instead of `"{major}.{minor}.{patch}"`, bump-my-version gives `1.2` for `minor` on `1.1.0`, and `next-version` refuses it.
- bump-my-version's defaults (an `X.Y.Z` pattern and format) only work for final releases.
  This configuration gives and writes every version these actions accept:

  ```toml
  [tool.bumpversion]
  parse = "^(?P<major>\\d+)\\.(?P<minor>\\d+)\\.(?P<patch>\\d+)(?:(?P<pre_l>a|b|rc)(?P<pre_n>\\d+))?$"
  serialize = ["{major}.{minor}.{patch}{pre_l}{pre_n}", "{major}.{minor}.{patch}"]

  [tool.bumpversion.parts.pre_l]
  values = ["a", "b", "rc", "final"]
  optional_value = "final"
  first_value = "final"

  [tool.bumpversion.parts.pre_n]
  first_value = "1"
  ```

- After `bump-my-version bump --new-version "$NEW_VERSION"`, the workflow must check that the tag bump-my-version created is exactly `v$NEW_VERSION`.
  `next-version` does not check that bump-my-version can write the version, and bump-my-version reports no error when it writes a different one.
  For example, a `parse` pattern without the pre-release parts makes it write and tag `1.2.0` when asked for `1.2.0a1`.
  The check needs `tag = true` and `tag_name = "v{new_version}"` (bump-my-version's default) in `[tool.bumpversion]`, because otherwise bump-my-version creates no `v$NEW_VERSION` tag and the check fails.
  These two lines check the tag on the bump commit:

  ```bash
  tags=$(git tag --points-at HEAD --list 'v*')
  [ "$tags" = "v$NEW_VERSION" ] || { echo "::error::bump-my-version tagged '$tags', not v$NEW_VERSION."; exit 1; }
  ```

- Bump Version runs on the default branch or on a `release/X.Y.x` maintenance branch, such as `release/1.1.x`.
  On `release/X.Y.x`, `next-version` refuses a version outside the `X.Y` line (`X.Y.Z` or `X.Y.Z{a|b|rc}N`), so on `release/1.1.x` it allows `1.1.2` and `1.1.2rc1` but refuses `1.2.0`.
  It refuses every other `release/*` branch, such as `release/v1.1.x`, `release/1.1` or `release/1.1.x/fix`, so a misnamed maintenance branch cannot release the next minor version.
  It reads the line from the branch name only, so a `release/1.2.x` branch cut from `release/1.1.x` can release `1.2.0` before the default branch does.
- The runner has `python3` 3.11 or newer, as `ubuntu-latest` does.
  The script uses only the standard library, so the actions need no install step of their own.
- `check-release` deletes release assets, so its job needs `contents: write`.
  It also cannot tell a failed upload from one that a concurrent run for the same tag is still making, and deletes both.
  So run Release in a concurrency group keyed on the tag, with `cancel-in-progress: false`, as the AIBS Informatics repositories do.

## Example

```yaml
jobs:
  version:
    runs-on: ubuntu-latest
    outputs:
      VERSION: ${{ steps.version.outputs.version }}
      IS_PRERELEASE: ${{ steps.version.outputs.is-prerelease }}
    steps:
      - name: Read the release tag
        id: version
        uses: AllenInstitute/aibs-informatics-github-actions/python-release/describe-tag@<sha> # v1.0.0
```

## What stays in the calling repository

PyPI does not accept a reusable workflow as a trusted publisher ("Reusable workflows cannot currently be used as the workflow in a Trusted Publisher", in PyPI's troubleshooting docs).
So the upload job, its `pypi` environment, and the workflow file named in the trusted publisher stay in the calling repository.
These actions only make the decisions around it.

## Developing

From the repository root:

```bash
uv run ruff check && uv run ruff format --check && uv run mypy
uv run pytest
```

CI also runs every action through `uses: ./python-release/<action>` against a small project and checks its outputs (the `smoke` job in `.github/workflows/ci.yml`).
