import pytest

from app.memory import projects


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("git@github.com:SSShogunn/continuum.git", "github.com/ssshogunn/continuum"),
        ("https://github.com/SSShogunn/continuum", "github.com/ssshogunn/continuum"),
        ("https://user:tok@github.com/SSShogunn/continuum.git/", "github.com/ssshogunn/continuum"),
        ("ssh://git@gitlab.example.com:2222/team/app.git", "gitlab.example.com/team/app"),
        ("", ""),
        ("not a remote", ""),
    ],
)
def test_normalize_remote(raw, expected):
    assert projects.normalize_remote(raw) == expected


def test_normalize_path_handles_windows_and_trailing_slashes():
    assert projects.normalize_path("D:\\VSCode\\Webshop\\") == "d:/vscode/webshop"
    assert projects.normalize_path("/home/aman/Projects/continuum/") == "/home/aman/Projects/continuum"


def test_slugify():
    assert projects.slugify("My Repo_v2") == "my-repo-v2"
    assert projects.slugify("---") == ""


@pytest.mark.parametrize("raw,expected", [("global", ""), ("GLOBAL", ""), ("", ""), (None, ""), ("default", ""),
                                          ("-", ""), ("Continuum", "continuum"), ("my repo", "my-repo")])
def test_project_slug_accepts_global_aliases(raw, expected):
    assert projects.project_slug(raw) == expected


def test_repo_named_global_still_gets_its_own_project():
    assert projects.slugify("global") == "global"
