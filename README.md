# aibs-informatics-github-actions

Shared GitHub Actions and reusable workflows for the AIBS Informatics repositories.

The intended users are the AIBS Informatics repositories:
[aibs-informatics-core](https://github.com/AllenInstitute/aibs-informatics-core),
[aibs-informatics-aws-utils](https://github.com/AllenInstitute/aibs-informatics-aws-utils),
[aibs-informatics-aws-lambda](https://github.com/AllenInstitute/aibs-informatics-aws-lambda),
[aibs-informatics-cdk-lib](https://github.com/AllenInstitute/aibs-informatics-cdk-lib)
and [bkp-registry-client-python](https://github.com/AllenInstitute/bkp-registry-client-python).
Anyone else may use these actions, but we make no promise of support.

## Layout

Each composite action has its own directory, grouped by purpose:

```text
<group>/<action>/action.yml
```

For example, `python-release/rank-release/action.yml`.

Reusable workflows live directly in `.github/workflows/`, because GitHub does not read workflows from subdirectories there.

## Actions

| Group | Actions |
| --- | --- |
| [`python-release`](python-release/README.md) | Decisions for releasing a Python package from a version tag: the next version, reading a release tag, ranking tags, and checking the build, the GitHub release and the `latest` tag |

## Using an action

Pin the action to a full commit SHA, and put the version in a comment after it:

```yaml
- uses: AllenInstitute/aibs-informatics-github-actions/<group>/<action>@<sha> # v1.2.0
```

A reusable workflow is referenced the same way:

```yaml
jobs:
  example:
    uses: AllenInstitute/aibs-informatics-github-actions/.github/workflows/<workflow>.yml@<sha> # v1.2.0
```

Dependabot's `github-actions` ecosystem updates both the SHA and the version comment.
To turn it on, add this to the consuming repository's `.github/dependabot.yml`:

```yaml
version: 2
updates:
  - package-ecosystem: github-actions
    directory: /
    schedule:
      interval: weekly
```

## Versioning

The whole repository has one [SemVer](https://semver.org/) version.
Each release has a tag `vX.Y.Z`, and a floating tag `vX` points at the latest release of each major version.
A change to one action gives every action a new version.
That is expected.

### Compatibility within a major version

Within one major version:

- A new input must have a default, so existing callers keep working.
- Inputs and outputs are never renamed or removed.
- Before an input, output or behavior is removed in the next major version, the action prints a `::warning::` about it for at least one release.
- A breaking redesign of one action goes into a new directory, instead of a new major version for the whole repository.

## Releasing

Releases are cut by hand from `main`, after the pull request with the changes has merged.
You need to be on the bypass list of the `Release tags` ruleset, because it restricts creating and updating `v*` tags.

1. Find the merge commit to release, and check it is the one you expect:

   ```bash
   git fetch origin --tags --force
   sha=$(gh pr view <number> --json mergeCommit --jq .mergeCommit.oid)
   git log -1 --format='%h %s' "$sha"
   ```

   To release the head of `main` instead, use `sha=$(git rev-parse origin/main)`.

2. Pick a version by the rules in [Versioning](#versioning), newer than the latest release:

   ```bash
   git tag -l 'v*.*.*' --sort=-v:refname | head -n 1
   version=1.0.0
   ```

3. Tag the commit, move the floating major tag to it, and push both:

   ```bash
   major="v${version%%.*}"
   git tag -a "v$version" -m "v$version" "$sha"
   git tag -f "$major" "$sha"
   git push origin "refs/tags/v$version"
   git push --force origin "refs/tags/$major"
   ```

   Only the floating `vX` tag ever moves.
   Never move or delete a `vX.Y.Z` tag after pushing it.

4. Create the GitHub release:

   ```bash
   gh release create "v$version" --verify-tag --generate-notes
   ```

5. Update the callers' pins to the new commit, with the version in the comment: `@<sha> # v1.0.0`.
   Dependabot does this in repositories that enable its `github-actions` ecosystem.

## Contributing

Open a pull request against `main`.
A code owner reviews it, and CI must pass before it merges.
CI runs [actionlint](https://github.com/rhysd/actionlint) on every workflow.
It also runs ruff, mypy and pytest on the Python code with Python 3.11 to 3.14, and runs each action against a small project to check its outputs.

## Security

These actions run inside release jobs that hold publishing credentials.
For that reason, consumers pin each action to a commit SHA instead of a tag, and every change here needs a code owner's review.

## License

This repository uses the Allen Institute Software License, the same license as the AIBS Informatics packages.
See [LICENSE](LICENSE).
