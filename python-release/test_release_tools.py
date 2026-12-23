"""Tests for release_tools.py. Run them with `uv run pytest` from the repository root."""

from __future__ import annotations

import functools
import importlib.util
import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import release_tools
from release_tools import (
    FINAL_PARTS,
    PRE_PARTS,
    START_PRE_PARTS,
    ReleaseError,
    Version,
)

ORDERED = [
    "0.9.9",
    "1.0.0",
    "1.1.0",
    "1.2.0a1",
    "1.2.0a2",
    "1.2.0a10",
    "1.2.0b1",
    "1.2.0rc1",
    "1.2.0",
    "1.10.0",
    "2.0.0a1",
]


# --- Version ------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["0.0.0", "1.2.3", "10.20.30", "1.2.0a1", "1.2.0b2", "1.2.0rc10"])
def test_parse_round_trips(text):
    assert str(Version.parse(text)) == text


@pytest.mark.parametrize(
    "text",
    [
        "1.2",
        "1.2.3.4",
        "1.2.0-alpha.1",
        "1.2.0.a1",
        "1.2.0a",
        "1.2.0a0",
        "1.2.0alpha1",
        "1.2.0final2",
        "1.012.0a1",
        "01.2.0",
        "1.2.0rc01",
        "v1.2.0",
        " 1.2.0",
        "1.2.0\n",
    ],
)
def test_parse_refuses(text):
    with pytest.raises(ReleaseError, match="not X.Y.Z"):
        Version.parse(text)


def test_ordering_is_pep_440():
    assert sorted(Version.parse(v) for v in reversed(ORDERED)) == [
        Version.parse(v) for v in ORDERED
    ]


def test_ordering_matches_packaging():
    packaging_version = pytest.importorskip("packaging.version")
    expected = sorted(ORDERED, key=packaging_version.Version)
    assert [str(v) for v in sorted(map(Version.parse, ORDERED))] == expected
    for text in ORDERED:
        assert str(packaging_version.Version(text)) == text, "accepted versions must be canonical"


# The [tool.bumpversion] configuration the python-release README asks for.
PARSE = r"^(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)(?:(?P<pre_l>a|b|rc)(?P<pre_n>\d+))?$"
SERIALIZE = ["{major}.{minor}.{patch}{pre_l}{pre_n}", "{major}.{minor}.{patch}"]
README_TOML = f"""[tool.bumpversion]
current_version = "1.1.0"
parse = '{PARSE}'
serialize = {json.dumps(SERIALIZE)}

[tool.bumpversion.parts.pre_l]
values = ["a", "b", "rc", "final"]
optional_value = "final"
first_value = "final"

[tool.bumpversion.parts.pre_n]
first_value = "1"
"""

# What `bump-my-version show --increment <part> new_version` prints with README_TOML, by
# current_version and part. FakeBumpMyVersion answers from it, and
# test_bump_my_version_answers checks it against the real bump-my-version.
ANSWERS = {
    "1.1.0": {"major": "2.0.0", "minor": "1.2.0", "patch": "1.1.1", "pre_n": "1.1.0final2"},
    "1.1.1a1": {"pre_n": "1.1.1a2"},
    "1.1.1a2": {"pre_l": "1.1.1b1"},
    "1.2.0a1": {
        "major": "2.0.0",
        "minor": "1.3.0",
        "patch": "1.2.1",
        "pre_l": "1.2.0b1",
        "pre_n": "1.2.0a2",
    },
    "1.2.0a2": {"pre_l": "1.2.0b1", "pre_n": "1.2.0a3"},
    "1.2.0b3": {"pre_l": "1.2.0rc1", "pre_n": "1.2.0b4"},
    "1.2.0rc2": {"major": "2.0.0", "patch": "1.2.1", "pre_l": "1.2.0", "pre_n": "1.2.0rc3"},
}


class FakeBumpMyVersion:
    """Stands in for `bump-my-version show`: answers from ANSWERS, or from answers if given."""

    def __init__(self, current: str, answers: dict[str, str] | None = None) -> None:
        self.current = current
        self.answers = ANSWERS.get(current, {}) if answers is None else answers
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *args: str) -> str:
        self.calls.append(args)
        if args == ("current_version",):
            return self.current
        assert args[0] == "--increment" and args[2:] == ("new_version",), args
        return self.answers[args[1]]


def choose(current, part, requested="", tags=(), answers=None, ref=""):
    show = FakeBumpMyVersion(current, answers)
    new = release_tools.choose_next_version(
        Version.parse(current), part, requested, tags, show, ref
    )
    return str(new), show.calls


# --- Bump Version -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "current, part, expected, asked",
    [
        ("1.1.0", "major", "2.0.0", "major"),
        ("1.1.0", "minor", "1.2.0", "minor"),
        ("1.1.0", "patch", "1.1.1", "patch"),
        # A pre-release of the version major, minor or patch bumps to.
        ("1.1.0", "premajor", "2.0.0a1", "major"),
        ("1.1.0", "preminor", "1.2.0a1", "minor"),
        ("1.1.0", "prepatch", "1.1.1a1", "patch"),
        ("1.2.0a1", "pre_n", "1.2.0a2", "pre_n"),
        ("1.2.0a2", "pre_l", "1.2.0b1", "pre_l"),
        ("1.2.0b3", "pre_l", "1.2.0rc1", "pre_l"),
        ("1.2.0rc2", "pre_l", "1.2.0", "pre_l"),
        ("1.2.0rc2", "pre_n", "1.2.0rc3", "pre_n"),
        # release needs no bump-my-version: it drops the pre-release.
        ("1.2.0rc2", "release", "1.2.0", None),
        ("1.2.0a2", "release", "1.2.0", None),
    ],
)
def test_choose_next_version(current, part, expected, asked):
    new, calls = choose(current, part)
    assert new == expected
    assert calls == ([("--increment", asked, "new_version")] if asked else [])


@pytest.mark.parametrize(
    "current, requested",
    [("1.1.0", "1.2.0a1"), ("1.2.0a2", "1.2.0rc1"), ("1.2.0a2", "1.2.0"), ("1.2.0a1", "1.2.1")],
)
def test_choose_next_version_uses_a_requested_version_as_given(current, requested):
    # part is ignored, even one that current refuses.
    for part in ["patch", "pre_n"]:
        assert choose(current, part, requested) == (requested, [])


@pytest.mark.parametrize(
    "current, part, error",
    [
        # A final-release part on a pre-release would skip its final version (1.2.0a1 -> 1.2.1).
        *[("1.2.0a1", part, "1.2.0a1 is a pre-release: use pre_n") for part in FINAL_PARTS],
        *[("1.2.0rc2", part, "is a pre-release") for part in FINAL_PARTS],
        *[("1.2.0a1", part, "is a pre-release") for part in START_PRE_PARTS],
        # A pre-release part on a final release: bump-my-version gives 1.1.0final2 for pre_n
        # and fails for pre_l.
        *[("1.1.0", part, "1.1.0 is not a pre-release: start one") for part in PRE_PARTS],
        ("1.1.0", "micro", "Unknown part"),
    ],
)
def test_choose_next_version_refuses_a_part_without_asking(current, part, error):
    show = FakeBumpMyVersion(current)
    with pytest.raises(ReleaseError, match=error):
        release_tools.choose_next_version(Version.parse(current), part, "", [], show)
    assert show.calls == []


@pytest.mark.parametrize(
    "current, requested, error",
    [
        # Malformed or non-canonical.
        ("1.1.0", "1.2.0-alpha.1", "not X.Y.Z"),
        ("1.1.0", "1.2.0.a1", "not X.Y.Z"),
        ("1.1.0", "1.2.0a", "not X.Y.Z"),
        ("1.1.0", "1.2.0a0", "not X.Y.Z"),
        ("1.1.0", "1.012.0a1", "not X.Y.Z"),
        ("1.1.0", "1.1.0final2", "not X.Y.Z"),
        # Not newer under PEP 440 ordering.
        ("1.1.0", "1.1.0rc1", "not newer"),
        ("1.1.0", "1.1.0", "not newer"),
        ("1.1.0", "1.0.0", "not newer"),
        ("1.1.0", "1.1.0a1", "not newer"),
        ("1.2.0a2", "1.2.0a1", "not newer"),
        ("1.2.0a2", "1.2.0a2", "not newer"),
    ],
)
def test_choose_next_version_refuses_a_requested_version(current, requested, error):
    with pytest.raises(ReleaseError, match=error):
        choose(current, "patch", requested)


@pytest.mark.parametrize(
    "part, answer, error",
    [
        # Not canonical, as with a serialize format that writes fewer parts.
        ("minor", "1.2", "bump-my-version bumps 1.1.0 by minor: '1.2' is not X.Y.Z"),
        ("prepatch", "1.1.1final1", "bump-my-version bumps 1.1.0 by patch: '1.1.1final1' is"),
        ("patch", "1.1.1 ", "bump-my-version bumps 1.1.0 by patch: '1.1.1 ' is not X.Y.Z"),
        # Not newer.
        ("patch", "1.1.0", "1.1.0 is not newer than the current version 1.1.0"),
        ("major", "1.0.0", "1.0.0 is not newer"),
    ],
)
def test_choose_next_version_refuses_what_bump_my_version_answers(part, answer, error):
    with pytest.raises(ReleaseError, match=error):
        choose("1.1.0", part, answers={part.removeprefix("pre"): answer})


@pytest.mark.parametrize("part, requested", [("minor", ""), ("preminor", ""), ("x", "1.2.0a1")])
def test_choose_next_version_refuses_an_existing_tag(part, requested):
    tags = ["v1.1.0", " v1.2.0a1", "v1.2.0\n", "latest"]
    with pytest.raises(ReleaseError, match="Tag v1.2.0(a1)? already exists"):
        choose("1.1.0", part, requested, tags)


@pytest.mark.parametrize(
    "current, part, requested, expected",
    [
        ("1.1.0", "patch", "", "1.1.1"),
        ("1.1.0", "prepatch", "", "1.1.1a1"),
        ("1.1.1a1", "pre_n", "", "1.1.1a2"),
        ("1.1.1a2", "pre_l", "", "1.1.1b1"),
        ("1.1.1a2", "release", "", "1.1.1"),
        ("1.1.0", "patch", "1.1.5", "1.1.5"),
        ("1.1.0", "patch", "1.1.1a1", "1.1.1a1"),
        ("1.1.0", "patch", "1.1.1b2", "1.1.1b2"),
        ("1.1.0", "patch", "1.1.1rc1", "1.1.1rc1"),
    ],
)
def test_choose_next_version_allows_the_release_branchs_line(current, part, requested, expected):
    new, _ = choose(current, part, requested, ref="refs/heads/release/1.1.x")
    assert new == expected


@pytest.mark.parametrize(
    "part, requested, new",
    [
        ("major", "", "2.0.0"),
        ("minor", "", "1.2.0"),
        ("premajor", "", "2.0.0a1"),
        # Refused as off the line, not as "Tag v1.2.0a1 already exists".
        ("preminor", "", "1.2.0a1"),
        ("patch", "1.2.0", "1.2.0"),
        ("patch", "1.2.0a1", "1.2.0a1"),
        ("patch", "2.0.0", "2.0.0"),
    ],
)
def test_choose_next_version_refuses_another_line_on_a_release_branch(part, requested, new):
    error = (
        f"{new} is not a 1.1.Z version, and release/1.1.x releases only 1.1.Z versions. "
        "Bump to a new minor or major version on the default branch."
    )
    with pytest.raises(ReleaseError, match=re.escape(error)):
        choose("1.1.0", part, requested, ["v1.2.0a1"], ref="refs/heads/release/1.1.x")


@pytest.mark.parametrize(
    "ref",
    [
        "refs/heads/main",
        "refs/heads/develop",
        "refs/heads/releases/1.1.x",
        "refs/heads/feature/release/1.1",
        "refs/tags/v1.0.0",
        "",
    ],
)
def test_choose_next_version_does_not_limit_other_branches(ref):
    assert choose("1.1.0", "minor", ref=ref)[0] == "1.2.0"
    assert choose("1.1.0", "patch", "2.0.0", ref=ref)[0] == "2.0.0"


@pytest.mark.parametrize(
    "branch",
    [
        "release/v1.1.x",
        "release/1.1",
        "release/1.1.x/fix",
        "release/01.1.x",
        "release/1.01.x",
        "release/1.1.X",
        "release/1.1.1",
        "release/v1",
        "release/",
        "Release/1.1.x",
        "RELEASE/1.1.x",
    ],
)
@pytest.mark.parametrize("part, requested", [("patch", ""), ("minor", ""), ("patch", "1.2.0")])
def test_choose_next_version_refuses_other_release_branches(branch, part, requested):
    error = (
        f"{branch} is not a release/X.Y.x branch, such as release/1.1.x. "
        "Run Bump Version on the default branch or a release/X.Y.x branch."
    )
    with pytest.raises(ReleaseError, match=re.escape(error)):
        choose("1.1.0", part, requested, ref=f"refs/heads/{branch}")


@pytest.mark.parametrize(
    "ref", ["release/1.1.x", "Release/1.1.x", "main", "heads/release/1.1.x", "v1.0.0"]
)
def test_choose_next_version_refuses_a_ref_that_is_not_a_full_ref(ref):
    error = (
        f"'{ref}' is not a full git ref. Pass github.ref (for example "
        "refs/heads/release/1.1.x), not github.ref_name."
    )
    with pytest.raises(ReleaseError, match=re.escape(error)):
        choose("1.1.0", "patch", ref=ref)


def test_read_current_version():
    assert release_tools.read_current_version(FakeBumpMyVersion("1.2.0rc2")) == Version(
        1, 2, 0, "rc", 2
    )
    with pytest.raises(ReleaseError, match="bump-my-version's current_version: '1.2.0-rc.2'"):
        release_tools.read_current_version(FakeBumpMyVersion("1.2.0-rc.2"))


MAXIMUM = (
    "The part has already the maximum value among ['a', 'b', 'rc', 'final'] and cannot be bumped."
)

# Error output as bump-my-version writes it: 1.2.6 for an error while bumping, 1.8.8 for the
# same error, and both for a usage error, with GitHub Actions' color codes.
TRACEBACK = f"""Traceback (most recent call last):
  File "functions.py", line 147, in bump
    return self._values[self._values.index(value) + 1]
IndexError: list index out of range

The above exception was the direct cause of the following exception:

Traceback (most recent call last):
  File "functions.py", line 149, in bump
    raise ValueError(
ValueError: {MAXIMUM}
"""
BOX = """ Usage: bump-my-version show [OPTIONS] [ARGS]...

 Try 'bump-my-version show -h' for help
\u256d\u2500 Error \u2500\u2500\u2500\u2500\u256e
\u2502 The part has already the maximum value among ['a', 'b', 'rc', 'final'] and   \u2502
\u2502 cannot be bumped.                                                            \u2502
\u2570\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u256f

"""
COLOR_BOX = (
    "\x1b[33mUsage:\x1b[0m \x1b[1mbump-my-version show\x1b[0m\n"
    "\x1b[31m\u256d\u2500\x1b[0m\x1b[31m Error \x1b[0m\x1b[31m\u2500\u256e\x1b[0m\n"
    "\x1b[31m\u2502\x1b[0m Unable to determine the current version.     \x1b[31m\u2502\x1b[0m\n"
    "\x1b[31m\u2570\u2500\u2500\u256f\x1b[0m\n"
)


@pytest.mark.parametrize(
    "stderr, message",
    [
        (TRACEBACK, f"ValueError: {MAXIMUM}"),
        (BOX, MAXIMUM),
        (COLOR_BOX, "Unable to determine the current version."),
        ("", "no error message"),
    ],
)
def test_bump_my_version_error(stderr, message):
    assert release_tools.bump_my_version_error(stderr) == message


def test_bump_my_version_reports_a_failure_in_one_line(capsys):
    script = f"import sys; sys.stderr.write({BOX!r}); sys.exit(2)"
    with pytest.raises(ReleaseError) as error:
        release_tools.bump_my_version([sys.executable, "-c", script], "show", "current_version")
    assert str(error.value).endswith(f"show current_version failed: {MAXIMUM}")
    assert "\n" not in str(error.value)
    assert "Usage: bump-my-version show" in capsys.readouterr().err


def test_bump_my_version_returns_the_output_without_the_final_newline():
    script = "import sys; print(' '.join(sys.argv[1:]))"
    command = [sys.executable, "-c", script]
    assert release_tools.bump_my_version(command, "show", "current_version") == (
        "show current_version"
    )


def test_bump_my_version_reports_a_missing_command(tmp_path):
    with pytest.raises(ReleaseError, match="Could not run .*: No such file or directory"):
        release_tools.bump_my_version([str(tmp_path / "missing")], "show", "current_version")


def test_bump_summary():
    assert (
        release_tools.bump_summary("v1.2.0", dry_run=True)
        == "Dry run: would tag and push v1.2.0. Nothing was pushed."
    )
    assert (
        release_tools.bump_summary("v1.2.0", dry_run=False)
        == "Pushed v1.2.0. The Release workflow runs on that tag."
    )
    assert "is a pre-release" in release_tools.bump_summary("v1.2.0rc1", dry_run=False)


# --- Release ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "tag, short, prerelease",
    [
        ("v1.2.3", "1.2", "false"),
        ("v10.0.0", "10.0", "false"),
        ("v1.2.0a1", "1.2", "true"),
        ("v1.2.0b2", "1.2", "true"),
        ("v1.2.0rc10", "1.2", "true"),
    ],
)
def test_describe_tag(tag, short, prerelease):
    assert release_tools.describe_tag("tag", tag) == {
        "version": tag[1:],
        "version-tag": tag,
        "short-version": short,
        "is-prerelease": prerelease,
    }


@pytest.mark.parametrize(
    "ref_type, tag",
    [
        ("branch", "main"),
        ("branch", "v1.2.3"),
        ("tag", "latest"),
        ("tag", "1.2.3"),
        ("tag", "v1.2"),
        ("tag", "v1.2.0-alpha.1"),
        ("tag", "v1.2.0a"),
        ("tag", "v1.2.0.a1"),
        ("tag", "v01.2.3"),
    ],
)
def test_describe_tag_refuses(ref_type, tag):
    with pytest.raises(ReleaseError, match="Run this workflow from a release tag"):
        release_tools.describe_tag(ref_type, tag)


@pytest.mark.parametrize(
    "tags, tag, highest, line_highest",
    [
        ("v1.0.0 v1.1.0 v1.2.0a1", "v1.1.0", True, True),
        ("v1.0.0 v1.1.0 v1.2.0a1", "v1.2.0a1", False, False),
        ("v1.0.0 v1.1.0 v1.2.0a1 v1.2.0rc1", "v1.1.0", True, True),
        ("v1.0.0 v1.1.0 v1.2.0a1 v1.2.0rc1", "v1.2.0rc1", False, False),
        ("v1.0.0 v1.1.0 v1.2.0a1 v1.2.0rc1 v1.2.0", "v1.2.0", True, True),
        ("v1.0.0 v1.1.0 v1.2.0a1 v1.2.0rc1 v1.2.0", "v1.1.0", False, True),
        ("v1.0.0 v1.1.0 v1.2.0a1 v1.2.0rc1 v1.2.0", "v1.2.0a1", False, False),
        ("v1.0.0 v1.1.0 v1.2.0 v1.2.1rc1", "v1.2.0", True, True),
        ("v1.0.0 v1.1.0 v1.2.0 v1.2.1rc1", "v1.2.1rc1", False, False),
        # Numeric, not text, order; tags other than release tags are ignored.
        ("v1.9.0 v1.10.0 latest v2.0 v1.10.1-beta", "v1.10.0", True, True),
        ("v1.9.0 v1.10.0", "v1.9.0", False, True),
        # A tag not (yet) among the tags is not highest unless it outranks them all.
        ("v1.0.0", "v1.1.0", False, False),
    ],
)
def test_rank(tags, tag, highest, line_highest):
    result = release_tools.rank(tag, tags.split())
    assert (result.is_highest, result.is_line_highest) == (highest, line_highest)


@pytest.mark.parametrize("tag", ["v1.2", "v1.2.0-alpha.1", "v1.2.0a", "v1.2.0.a1", "latest"])
def test_rank_refuses(tag):
    with pytest.raises(ReleaseError, match="not a release tag"):
        release_tools.rank(tag, ["v1.1.0"])


def test_dist_name(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "My.Pkg--name_x"\n')
    assert release_tools.dist_name(pyproject) == "my_pkg_name_x"


@pytest.mark.parametrize(
    "files, ok",
    [
        (["pkg-1.2.0-py3-none-any.whl", "pkg-1.2.0.tar.gz"], True),
        # uv build writes a .gitignore into the output directory it creates.
        (["pkg-1.2.0-py3-none-any.whl", "pkg-1.2.0.tar.gz", ".gitignore"], True),
        (["pkg-1.2.0a1-py3-none-any.whl", "pkg-1.2.0a1.tar.gz"], False),  # other version
        (["pkg-1.2.0-py3-none-any.whl"], False),
        (["pkg-1.2.0.tar.gz"], False),
        (["pkg-1.2.0-py3-none-any.whl", "pkg-1.2.0.tar.gz", "extra.txt"], False),
        (
            [
                "pkg-1.2.0-py3-none-any.whl",
                "pkg-1.2.0-cp312-abi3-linux_x86_64.whl",
                "pkg-1.2.0.tar.gz",
            ],
            False,
        ),
        ([], False),
    ],
)
def test_check_distribution(tmp_path, files, ok):
    for name in files:
        (tmp_path / name).touch()
    if ok:
        release_tools.check_distribution(tmp_path, "pkg", "1.2.0")
    else:
        with pytest.raises(ReleaseError, match="Expected exactly pkg-1.2.0-"):
            release_tools.check_distribution(tmp_path, "pkg", "1.2.0")


def test_check_distribution_refuses_directories(tmp_path):
    (tmp_path / "pkg-1.2.0-py3-none-any.whl").mkdir()
    (tmp_path / "pkg-1.2.0.tar.gz").mkdir()
    with pytest.raises(ReleaseError, match="found: pkg-1.2.0-py3-none-any.whl \\(not a file\\)"):
        release_tools.check_distribution(tmp_path, "pkg", "1.2.0")


def make_release(*assets, draft=False):
    return {
        "tag_name": "v1.2.0",
        "draft": draft,
        "assets": [
            {"id": i, "name": name, "state": state} for i, (name, state) in enumerate(assets)
        ],
    }


WHEEL = ("pkg-1.2.0-py3-none-any.whl", "uploaded")
SDIST = ("pkg-1.2.0.tar.gz", "uploaded")


def test_check_release_none():
    assert release_tools.check_release(None, "pkg", "1.2.0") == release_tools.ReleaseCheck(
        False, [], None
    )


def test_check_release_complete():
    result = release_tools.check_release(make_release(WHEEL, SDIST), "pkg", "1.2.0")
    assert result == release_tools.ReleaseCheck(True, [], None)


def test_check_release_missing_sdist():
    result = release_tools.check_release(make_release(WHEEL), "pkg", "1.2.0")
    assert not result.complete
    assert "exists without its sdist and wheel" in str(result.note)


def test_check_release_deletes_failed_uploads():
    result = release_tools.check_release(
        make_release(WHEEL, ("pkg-1.2.0.tar.gz", "starter")), "pkg", "1.2.0"
    )
    assert not result.complete
    assert result.stale_assets == [(1, "pkg-1.2.0.tar.gz", "starter")]


def test_check_release_draft_is_never_complete():
    result = release_tools.check_release(make_release(WHEEL, SDIST, draft=True), "pkg", "1.2.0")
    assert not result.complete
    assert "unpublished draft" in str(result.note)


@pytest.mark.parametrize(
    "tag, error",
    [
        ("v1.2.0rc1", "is a pre-release"),
        ("v1.2.0-alpha.1", "not a release tag"),
        ("v1.2", "not a release tag"),
    ],
)
def test_check_latest_target_refuses(tag, error):
    with pytest.raises(ReleaseError, match=error):
        release_tools.check_latest_target(tag)


# --- Command line, against a temporary git repository -------------------------------------


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A calling repository at 1.1.0 with tags v1.0.0, v1.1.0 and v1.2.0a1, as the cwd."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    (root / "pyproject.toml").write_text(f'[project]\nname = "my-pkg"\n\n{README_TOML}')
    for tag in ["v1.0.0", "v1.1.0", "v1.2.0a1"]:
        git(root, "commit", "-q", "--allow-empty", "-m", tag)
        git(root, "tag", tag)
    monkeypatch.chdir(root)
    output = tmp_path / "output"
    output.touch()
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    return root


def outputs(repo: Path) -> dict[str, str]:
    lines = (repo.parent / "output").read_text().splitlines()
    return dict(line.split("=", 1) for line in lines)


def real_bump_my_version() -> list[str]:
    """The installed bump-my-version (the dev dependency group has it), as a command."""
    if importlib.util.find_spec("bumpversion") is None:
        pytest.fail("bump-my-version is not installed: run the tests with `uv run pytest`.")
    return [sys.executable, "-m", "bumpversion"]


def next_version(*args: str) -> int:
    """Runs next-version with the real bump-my-version."""
    command = shlex.join(real_bump_my_version())
    return release_tools.main(["next-version", *args, "--bump-my-version", command])


def set_current_version(repo: Path, version: str) -> None:
    pyproject = repo / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace('"1.1.0"', f'"{version}"'))


@pytest.mark.parametrize(
    "current, part", [(current, part) for current in ANSWERS for part in ANSWERS[current]]
)
def test_bump_my_version_answers(repo, current, part):
    # The answers FakeBumpMyVersion gives are the real bump-my-version's.
    set_current_version(repo, current)
    show = functools.partial(release_tools.bump_my_version, real_bump_my_version(), "show")
    assert show("current_version") == current
    assert show("--increment", part, "new_version") == ANSWERS[current][part]


def test_bump_my_version_fails_to_bump_pre_l_from_a_final_release(repo):
    with pytest.raises(ReleaseError, match=f"failed: .*{re.escape(MAXIMUM)}"):
        release_tools.bump_my_version(
            real_bump_my_version(), "show", "--increment", "pre_l", "new_version"
        )


@pytest.mark.parametrize(
    "current, part, expected",
    [
        ("1.1.0", "minor", "1.2.0"),
        ("1.1.0", "prepatch", "1.1.1a1"),
        ("1.1.0", "premajor", "2.0.0a1"),
        ("1.2.0a1", "pre_l", "1.2.0b1"),
        ("1.2.0rc2", "pre_l", "1.2.0"),
        ("1.2.0rc2", "release", "1.2.0"),
    ],
)
def test_cli_next_version(repo, capsys, current, part, expected):
    set_current_version(repo, current)
    assert next_version("--part", part) == 0
    assert outputs(repo) == {"new-version": expected}
    assert f"{current} -> {expected}" in capsys.readouterr().out


@pytest.mark.parametrize(
    "args, error",
    [
        (["--part", "patch", "--version", "1.2.0a1"], "::error::Tag v1.2.0a1 already exists."),
        (["--part", "pre_n"], "::error::1.1.0 is not a pre-release: start one"),
        (["--part", "patch", "--version", "1.0.0"], "::error::1.0.0 is not newer"),
    ],
)
def test_cli_next_version_refuses(repo, capsys, args, error):
    assert next_version(*args) == 1
    assert error in capsys.readouterr().out
    assert outputs(repo) == {}


def test_cli_next_version_passes_ref_to_the_release_branch_check(repo, capsys):
    assert next_version("--part", "minor", "--ref", "refs/heads/release/1.1.x") == 1
    assert "::error::1.2.0 is not a 1.1.Z version" in capsys.readouterr().out
    assert outputs(repo) == {}
    assert next_version("--part", "patch", "--ref", "refs/heads/release/1.1.x") == 0
    assert outputs(repo) == {"new-version": "1.1.1"}


def test_cli_next_version_refuses_a_release_branch_that_is_not_release_x_y_x(repo, capsys):
    assert next_version("--part", "patch", "--ref", "refs/heads/release/v1.1.x") == 1
    assert "::error::release/v1.1.x is not a release/X.Y.x branch" in capsys.readouterr().out
    assert outputs(repo) == {}


def test_cli_next_version_refuses_a_short_ref(repo, capsys):
    assert next_version("--part", "minor", "--ref", "release/1.1.x") == 1
    assert "::error::'release/1.1.x' is not a full git ref" in capsys.readouterr().out
    assert outputs(repo) == {}


def test_cli_next_version_refuses_a_non_canonical_answer(repo, capsys):
    # With "{major}.{minor}" as the last serialize format, bump-my-version gives 1.2 for minor.
    pyproject = repo / "pyproject.toml"
    text = pyproject.read_text()
    assert json.dumps(SERIALIZE) in text
    pyproject.write_text(
        text.replace(json.dumps(SERIALIZE), json.dumps([SERIALIZE[0], "{major}.{minor}"]))
    )
    assert next_version("--part", "minor") == 1
    assert (
        "::error::bump-my-version bumps 1.1.0 by minor: '1.2' is not X.Y.Z"
        in capsys.readouterr().out
    )
    assert outputs(repo) == {}


def test_cli_next_version_reports_a_bump_my_version_error(repo, capsys):
    # Without a configured current_version, bump-my-version reads one from the git tags.
    (repo / "pyproject.toml").write_text('[project]\nname = "my-pkg"\n')
    git(repo, "tag", "-d", "v1.0.0", "v1.1.0", "v1.2.0a1")
    assert next_version("--part", "minor") == 1
    out = capsys.readouterr().out
    assert "::error::" in out and out.rstrip().endswith(
        "show current_version failed: Unable to determine the current version."
    )
    assert outputs(repo) == {}


def test_cli_next_version_runs_the_repositorys_bump_my_version_by_default(repo, capsys):
    # The fixture has no .venv, so the default command is missing.
    assert release_tools.main(["next-version", "--part", "minor"]) == 1
    assert (
        "::error::Could not run .venv/bin/bump-my-version show current_version: "
        "No such file or directory." in capsys.readouterr().out
    )


def test_cli_next_version_refuses_an_empty_command(repo, capsys):
    assert release_tools.main(["next-version", "--part", "minor", "--bump-my-version", " "]) == 1
    assert "::error::The bump-my-version input is empty" in capsys.readouterr().out


def test_cli_bump_summary(repo):
    assert release_tools.main(["bump-summary", "v1.2.0a1", "--dry-run", "true"]) == 0
    assert release_tools.main(["bump-summary", "v1.2.0", "--dry-run", "false"]) == 0
    summary = (repo.parent / "summary").read_text().splitlines()
    assert summary[0].startswith("Dry run: would tag and push v1.2.0a1.")
    assert "is a pre-release" in summary[0]
    assert summary[1] == "Pushed v1.2.0. The Release workflow runs on that tag."


def test_cli_describe_tag(repo):
    assert release_tools.main(["describe-tag", "v1.2.0rc1", "--ref-type", "tag"]) == 0
    assert outputs(repo)["is-prerelease"] == "true"


def test_cli_rank_reads_the_repositorys_tags(repo, monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    calls = []

    def fake_gh_api(*args):
        calls.append(args)
        return "refs/tags/v1.0.0\nrefs/tags/v1.1.0\nrefs/tags/v1.2.0a1\n"

    monkeypatch.setattr(release_tools, "gh_api", fake_gh_api)
    assert release_tools.main(["rank", "v1.1.0"]) == 0
    assert calls == [
        ("--paginate", "repos/owner/repo/git/matching-refs/tags/v", "--jq", ".[].ref")
    ]
    assert outputs(repo) == {"is-highest": "true", "is-line-highest": "true"}


def test_cli_check_dist(repo, tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "my_pkg-1.1.0-py3-none-any.whl").touch()
    (dist / "my_pkg-1.1.0.tar.gz").touch()
    assert release_tools.main(["check-dist", "--version", "1.1.0", "--directory", str(dist)]) == 0
    assert release_tools.main(["check-dist", "--version", "1.2.0", "--directory", str(dist)]) == 1


def test_cli_check_latest_moves_to_highest(repo, capsys):
    assert release_tools.main(["check-latest", "v1.1.0", "--only-if-highest", "true"]) == 0
    assert outputs(repo) == {
        "commit-sha": git(repo, "rev-parse", "v1.1.0").strip(),
        "skip": "false",
    }
    assert "latest does not exist yet" in capsys.readouterr().out


def test_cli_check_latest_skips_lower_when_only_if_highest(repo, capsys):
    git(repo, "tag", "latest", "v1.1.0")
    assert release_tools.main(["check-latest", "v1.0.0", "--only-if-highest", "true"]) == 0
    assert outputs(repo)["skip"] == "true"
    out = capsys.readouterr().out
    assert "::notice::v1.0.0 is not the highest release (v1.1.0)" in out
    assert "latest currently points at v1.1.0" in out


def test_cli_check_latest_moves_lower_by_hand_with_a_warning(repo, capsys):
    assert release_tools.main(["check-latest", "v1.0.0", "--only-if-highest", ""]) == 0
    assert outputs(repo)["skip"] == "false"
    assert (
        "::warning::v1.0.0 is not the highest release (v1.1.0); moving latest anyway."
        in capsys.readouterr().out
    )


@pytest.mark.parametrize(
    "tag, error", [("v1.2.0a1", "is a pre-release"), ("v9.9.9", "Tag v9.9.9 does not exist")]
)
def test_cli_check_latest_refuses(repo, capsys, tag, error):
    assert release_tools.main(["check-latest", tag]) == 1
    assert error in capsys.readouterr().out


def test_cli_check_release_finds_a_draft_and_deletes_failed_uploads(repo, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    draft = make_release(("my_pkg-1.1.0-py3-none-any.whl", "starter"), draft=True)
    draft["tag_name"] = "v1.1.0"
    calls = []

    def fake_gh_api(*args):
        calls.append(args)
        if args == ("repos/owner/repo/releases/tags/v1.1.0",):
            raise subprocess.CalledProcessError(1, "gh", stderr="gh: Not Found (HTTP 404)")
        if args[0] == "--paginate":
            return (
                json.dumps({"tag_name": "v1.1.0", "draft": False, "assets": []})
                + "\n"
                + json.dumps(draft)
                + "\n"
            )
        return ""

    monkeypatch.setattr(release_tools, "gh_api", fake_gh_api)
    assert release_tools.main(["check-release", "v1.1.0"]) == 0
    assert outputs(repo) == {"complete": "false"}
    assert ("-X", "DELETE", "repos/owner/repo/releases/assets/0") in calls
    assert "unpublished draft" in capsys.readouterr().out


def test_cli_check_release_fails_on_other_errors(repo, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")

    def fake_gh_api(*args):
        raise subprocess.CalledProcessError(1, "gh", stderr="gh: Server Error (HTTP 502)")

    monkeypatch.setattr(release_tools, "gh_api", fake_gh_api)
    assert release_tools.main(["check-release", "v1.1.0"]) == 1
    assert (
        "::error::Could not look up release v1.1.0: gh: Server Error (HTTP 502)"
        in capsys.readouterr().out
    )


@pytest.mark.parametrize("text", ["1.2.3\u0660", "1.2.1\u0661", "1.2.0a1\u0663"])
def test_parse_refuses_non_ascii_digits(text):
    with pytest.raises(ReleaseError, match="not X.Y.Z"):
        Version.parse(text)


def test_describe_tag_refuses_non_ascii_digits():
    with pytest.raises(ReleaseError, match="Run this workflow from a release tag"):
        release_tools.describe_tag("tag", "v1.2.3\u0660")


def test_cli_rank_a_pre_release_without_the_api(repo, monkeypatch):
    def failing_gh_api(*args):
        raise AssertionError(f"gh api called: {args}")

    monkeypatch.setattr(release_tools, "gh_api", failing_gh_api)
    assert release_tools.main(["rank", "v1.2.0a1"]) == 0
    assert outputs(repo) == {"is-highest": "false", "is-line-highest": "false"}


@pytest.mark.parametrize(
    "current, version, warns",
    [
        ("1.2.0a1", "1.2.1", True),
        ("1.2.0a1", "1.3.0a1", True),
        ("1.2.0a1", "1.2.0rc1", False),
        ("1.2.0a1", "1.2.0", False),
        ("1.1.0", "1.3.0", False),
    ],
)
def test_cli_next_version_warns_when_a_pre_release_line_is_left_unreleased(
    repo, capsys, current, version, warns
):
    set_current_version(repo, current)
    assert next_version("--part", "patch", "--version", version) == 0
    assert outputs(repo) == {"new-version": version}
    assert ("::warning::" in capsys.readouterr().out) == warns
