"""Tests for release_tools.py. Run them with `uv run pytest` from the repository root."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
import release_tools
from release_tools import ReleaseError, Version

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
PARTS = {
    "pre_l": {
        "values": ["a", "b", "rc", "final"],
        "optional_value": "final",
        "first_value": "final",
    },
    "pre_n": {"first_value": "1"},
}
README_CONFIG = {"parse": PARSE, "serialize": SERIALIZE, "parts": PARTS}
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


@pytest.mark.parametrize("text", ORDERED)
def test_check_bumpversion_accepts(text):
    release_tools.check_bumpversion_accepts(README_CONFIG, Version.parse(text))


@pytest.mark.parametrize("text", [v for v in ORDERED if not Version.parse(v).is_prerelease])
def test_check_bumpversion_accepts_a_final_release_with_the_defaults(text):
    release_tools.check_bumpversion_accepts({}, Version.parse(text))


@pytest.mark.parametrize("text", [v for v in ORDERED if Version.parse(v).is_prerelease])
def test_check_bumpversion_accepts_refuses_a_pre_release_with_the_default_parse(text):
    # With no parse, bump-my-version's X.Y.Z pattern takes 1.2.0 out of 1.2.0a1 and writes that.
    with pytest.raises(ReleaseError, match="does not match bump-my-version's default parse"):
        release_tools.check_bumpversion_accepts({}, Version.parse(text))


@pytest.mark.parametrize("config", [{"parse": PARSE}, {"parse": PARSE, "parts": PARTS}])
def test_check_bumpversion_accepts_refuses_a_pre_release_with_the_default_serialize(config):
    # The parse pattern has the pre-release parts, but bump-my-version writes the only format
    # it has, {major}.{minor}.{patch}, without an error.
    release_tools.check_bumpversion_accepts(config, Version.parse("1.2.0"))
    with pytest.raises(ReleaseError, match="would write 1.2.0, not 1.2.0a1: check .* serialize"):
        release_tools.check_bumpversion_accepts(config, Version.parse("1.2.0a1"))


@pytest.mark.parametrize(
    "serialize, text",
    [
        # bump-my-version prefers a format with every part not at its optional value, then the
        # fewest parts, then the first, so the order of these formats does not matter.
        (list(reversed(SERIALIZE)), "1.2.0a1"),
        (list(reversed(SERIALIZE)), "1.2.0"),
        (["{major}.{minor}.{patch}{pre_l}{pre_n}"], "1.2.0a1"),
    ],
)
def test_check_bumpversion_accepts_other_serialize_formats(serialize, text):
    config = {**README_CONFIG, "serialize": serialize}
    release_tools.check_bumpversion_accepts(config, Version.parse(text))


@pytest.mark.parametrize(
    "serialize, text, written",
    [
        # Only format, so a final release gets the optional values written out.
        (["{major}.{minor}.{patch}{pre_l}{pre_n}"], "1.2.0", "1.2.0final1"),
        # Fewer parts, and patch 0 is at its optional value, so 1.2.0 is written as 1.2.
        (["{major}.{minor}", *SERIALIZE], "1.2.0", "1.2"),
        # A format spec applies to a part whose value int() takes.
        (
            ["{major}.{minor}.{patch}{pre_l}{pre_n:02}", "{major}.{minor}.{patch}"],
            "1.2.0a1",
            "1.2.0a01",
        ),
        # !s and !r write the repr of bump-my-version's VersionComponent, not the value.
        (
            ["{major!s}.{minor}.{patch}"],
            "1.2.0",
            "<bumpversion.VersionPart:NumericFunction:1>.2.0",
        ),
        (
            ["{major}.{minor}.{patch}{pre_l!r}{pre_n}", "{major}.{minor}.{patch}"],
            "1.2.0a1",
            "1.2.0<bumpversion.VersionPart:ValuesFunction:a>1",
        ),
    ],
)
def test_check_bumpversion_accepts_refuses_what_bump_my_version_rewrites(serialize, text, written):
    config = {**README_CONFIG, "serialize": serialize}
    with pytest.raises(ReleaseError, match=f"would write {re.escape(written)}, not {text}"):
        release_tools.check_bumpversion_accepts(config, Version.parse(text))


@pytest.mark.parametrize("text", ["1.2.0a1", "2.0.0b10"])
def test_check_bumpversion_accepts_ignores_a_format_spec_on_a_non_numeric_part(text):
    # bump-my-version writes a value that int() refuses as it is, without the format spec.
    config = {**README_CONFIG, "serialize": ["{major}.{minor}.{patch}{pre_l:>2}{pre_n}"]}
    release_tools.check_bumpversion_accepts(config, Version.parse(text))


@pytest.mark.parametrize("text", ["1.2.0", "1.2.3", "1.2.0a1"])
def test_check_bumpversion_accepts_an_empty_values_list_as_a_numeric_part(text):
    # bump-my-version treats values = [] like no values: the part counts up from 0.
    parts = {**PARTS, "major": {"values": []}, "patch": {"values": []}}
    release_tools.check_bumpversion_accepts({**README_CONFIG, "parts": parts}, Version.parse(text))
    if not Version.parse(text).is_prerelease:
        release_tools.check_bumpversion_accepts(
            {"parts": {"patch": {"values": []}}}, Version.parse(text)
        )


def test_check_bumpversion_accepts_refuses_a_format_bump_my_version_cannot_write():
    config = {**README_CONFIG, "serialize": ["{major}.{minor}.{patch:s}"]}
    with pytest.raises(ReleaseError, match="bump-my-version cannot write .* Unknown format code"):
        release_tools.check_bumpversion_accepts(config, Version.parse("1.2.0"))


def test_check_bumpversion_accepts_refuses_formats_with_unknown_parts():
    config = {**README_CONFIG, "serialize": ["{major}.{minor}.{build}"]}
    with pytest.raises(ReleaseError, match="No \\[tool.bumpversion\\] serialize format"):
        release_tools.check_bumpversion_accepts(config, Version.parse("1.2.0"))


def test_check_bumpversion_accepts_refuses_a_pattern_without_pre_releases():
    final_only = r"^(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)$"
    release_tools.check_bumpversion_accepts({"parse": final_only}, Version.parse("1.2.0"))
    with pytest.raises(ReleaseError, match="does not match \\[tool.bumpversion\\] parse"):
        release_tools.check_bumpversion_accepts({"parse": final_only}, Version.parse("1.2.0a1"))


# --- Bump Version -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "current, part, requested, expected",
    [
        ("1.1.0", "patch", "", "1.1.1"),
        ("1.1.0", "minor", "", "1.2.0"),
        ("1.1.0", "major", "", "2.0.0"),
        ("1.1.0", "premajor", "", "2.0.0a1"),
        ("1.1.0", "preminor", "", "1.2.0a1"),
        ("1.1.0", "prepatch", "", "1.1.1a1"),
        ("1.1.0", "patch", "1.2.0a1", "1.2.0a1"),
        ("1.2.0a1", "pre_n", "", "1.2.0a2"),
        ("1.2.0a2", "pre_l", "", "1.2.0b1"),
        ("1.2.0b3", "pre_l", "", "1.2.0rc1"),
        ("1.2.0rc2", "pre_l", "", "1.2.0"),
        ("1.2.0a2", "patch", "1.2.0rc1", "1.2.0rc1"),
        ("1.2.0rc1", "pre_n", "", "1.2.0rc2"),
        ("1.2.0rc1", "release", "", "1.2.0"),
        ("1.2.0a2", "release", "", "1.2.0"),
    ],
)
def test_choose_next_version(current, part, requested, expected):
    assert (
        str(release_tools.choose_next_version(Version.parse(current), part, requested, []))
        == expected
    )


@pytest.mark.parametrize(
    "current, part, requested, error",
    [
        # Leaving a pre-release line unreleased.
        ("1.2.0a1", "patch", "", "is a pre-release"),
        ("1.2.0a1", "minor", "", "is a pre-release"),
        ("1.2.0a1", "major", "", "is a pre-release"),
        ("1.2.0a1", "preminor", "", "is a pre-release"),
        # Pre-release parts from a final release (pre_n would give X.Y.Zfinal2).
        ("1.1.0", "pre_n", "", "is not a pre-release"),
        ("1.1.0", "pre_l", "", "is not a pre-release"),
        ("1.1.0", "release", "", "is not a pre-release"),
        ("1.1.0", "micro", "", "Unknown part"),
        # Malformed or non-canonical requested versions.
        ("1.1.0", "patch", "1.2.0-alpha.1", "not X.Y.Z"),
        ("1.1.0", "patch", "1.2.0.a1", "not X.Y.Z"),
        ("1.1.0", "patch", "1.2.0a", "not X.Y.Z"),
        ("1.1.0", "patch", "1.2.0a0", "not X.Y.Z"),
        ("1.1.0", "patch", "1.012.0a1", "not X.Y.Z"),
        # Not newer under PEP 440 ordering.
        ("1.1.0", "patch", "1.1.0rc1", "not newer"),
        ("1.1.0", "patch", "1.1.0", "not newer"),
        ("1.1.0", "patch", "1.0.0", "not newer"),
        ("1.1.0", "patch", "1.1.0a1", "not newer"),
        ("1.2.0a2", "patch", "1.2.0a1", "not newer"),
    ],
)
def test_choose_next_version_refuses(current, part, requested, error):
    with pytest.raises(ReleaseError, match=error):
        release_tools.choose_next_version(Version.parse(current), part, requested, [])


def test_choose_next_version_refuses_an_existing_tag():
    with pytest.raises(ReleaseError, match="Tag v1.1.0 already exists"):
        release_tools.choose_next_version(
            Version.parse("1.0.0"), "patch", "1.1.0", ["v1.0.0", "v1.1.0"]
        )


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


def test_cli_next_version(repo, capsys):
    assert release_tools.main(["next-version", "--part", "minor"]) == 0
    assert outputs(repo) == {"new-version": "1.2.0"}
    assert "1.1.0 -> 1.2.0" in capsys.readouterr().out


def test_cli_next_version_pre_release(repo):
    assert release_tools.main(["next-version", "--part", "prepatch"]) == 0
    assert outputs(repo) == {"new-version": "1.1.1a1"}


def test_cli_next_version_refuses_a_pre_release_bump_my_version_would_not_write(repo, capsys):
    pyproject = repo / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace("serialize = ", "# serialize = "))
    assert release_tools.main(["next-version", "--part", "prepatch"]) == 1
    assert "::error::bump-my-version would write 1.1.1, not 1.1.1a1" in capsys.readouterr().out
    assert outputs(repo) == {}


def test_cli_next_version_refuses_an_existing_tag(repo, capsys):
    assert release_tools.main(["next-version", "--part", "patch", "--version", "1.2.0a1"]) == 1
    assert "::error::Tag v1.2.0a1 already exists." in capsys.readouterr().out
    assert outputs(repo) == {}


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


@pytest.mark.parametrize(
    "pattern",
    [
        r"(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)",
        r"(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)|(?P<x>\d+)\.(?P<y>\d+)\.(?P<z>\d+)a(?P<n>\d+)",
    ],
)
def test_check_bumpversion_accepts_refuses_a_partial_match(pattern):
    with pytest.raises(ReleaseError, match="does not match"):
        release_tools.check_bumpversion_accepts({"parse": pattern}, Version.parse("1.2.0a1"))


def test_check_bumpversion_accepts_a_verbose_pattern():
    verbose = """
      (?P<major>\\d+)\\.(?P<minor>\\d+)\\.(?P<patch>\\d+)   # X.Y.Z
      (?:(?P<pre_l>a|b|rc)(?P<pre_n>\\d+))?               # pre-release
    """
    config = {**README_CONFIG, "parse": verbose}
    release_tools.check_bumpversion_accepts(config, Version.parse("1.2.0a1"))


def test_cli_rank_a_pre_release_without_the_api(repo, monkeypatch):
    def failing_gh_api(*args):
        raise AssertionError(f"gh api called: {args}")

    monkeypatch.setattr(release_tools, "gh_api", failing_gh_api)
    assert release_tools.main(["rank", "v1.2.0a1"]) == 0
    assert outputs(repo) == {"is-highest": "false", "is-line-highest": "false"}


def test_parse_error_from_a_verbose_pattern_is_one_line():
    verbose = """
      (?P<major>\\d+)\\.(?P<minor>\\d+)\\.(?P<patch>\\d+)   # X.Y.Z only
    """
    with pytest.raises(ReleaseError) as error:
        release_tools.check_bumpversion_accepts({"parse": verbose}, Version.parse("1.2.0a1"))
    assert "\n" not in str(error.value)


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
    pyproject = repo / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace('"1.1.0"', f'"{current}"'))
    assert release_tools.main(["next-version", "--part", "patch", "--version", version]) == 0
    assert outputs(repo) == {"new-version": version}
    assert ("::warning::" in capsys.readouterr().out) == warns
