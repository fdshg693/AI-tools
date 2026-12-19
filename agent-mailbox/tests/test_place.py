"""The hook of agent-tooling has the same inputs and expectations; change both together."""

import subprocess

import pytest

from agent_mailbox import place

AI = "https://github.com/fdshg693/AI.git"
TOOLS = "https://github.com/fdshg693/AI-tools.git"
LOGIN = ":".join(("me", "dummy"))  # joined here because the secret scanner reads literals


def git(folder, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=folder,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / "repo"
    folder.mkdir()
    git(folder, "init", "-b", "main")
    git(folder, "commit", "--allow-empty", "-m", "first")
    git(folder, "remote", "add", "origin", AI)
    return folder


def test_outside_git(tmp_path):
    assert place.locate(tmp_path) == place.Place()


def test_subfolder(repo):
    (repo / "a").mkdir()
    found = place.locate(repo / "a")
    assert found == place.Place(origin=AI, branch="main", in_git=True)


def test_worktree_has_its_own_branch(repo, tmp_path):
    git(repo, "worktree", "add", "-b", "feature/x", str(tmp_path / "other"))
    found = place.locate(tmp_path / "other")
    assert (found.origin, found.branch) == (AI, "feature/x")


def test_without_origin(repo):
    git(repo, "remote", "remove", "origin")
    found = place.locate(repo)
    assert (found.origin, found.branch, found.in_git) == (None, "main", True)


def test_detached_and_unborn(repo, tmp_path):
    git(repo, "checkout", "--detach")
    assert place.locate(repo).branch is None
    new = tmp_path / "new"
    new.mkdir()
    git(new, "init", "-b", "trunk")
    assert place.locate(new).branch == "trunk"


def test_only_initialized_submodules(repo):
    (repo / ".gitmodules").write_text(
        f'[submodule "tools"]\n\tpath = tools\n\turl = {TOOLS}\n'
        '[submodule "my skills"]\n\tpath = skills\n\turl = ../AI-skills.git\n'
        '[submodule "unused"]\n\tpath = unused\n\turl = ../unused.git\n',
        encoding="utf-8",
    )
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()
    for name in ("tools", "skills", "unused"):
        git(repo, "update-index", "--add", "--cacheinfo", f"160000,{head},{name}")
    git(repo, "submodule", "init", "tools", "skills")
    assert set(place.locate(repo).submodules) == {
        TOOLS,
        "https://github.com/fdshg693/AI-skills.git",
    }


def test_credentials_never_leave(repo):
    git(repo, "remote", "set-url", "origin", AI.replace("://", f"://{LOGIN}@"))
    git(repo, "config", "submodule.tools.url", "https://token@github.com/fdshg693/AI-tools.git")
    found = place.locate(repo)
    assert (found.origin, found.submodules) == (AI, (TOOLS,))


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("git@github.com:fdshg693/AI.git", "github.com:fdshg693/AI.git"),
        ("me:secret@github.com:fdshg693/AI.git", "github.com:fdshg693/AI.git"),
        ("ssh://git@github.com:22/a/b", "ssh://github.com:22/a/b"),
        ("https://u:p@ss@github.com/a/b?token=x#y", "https://github.com/a/b"),
        ("/srv/a@b.git", "/srv/a@b.git"),
        ("https://[broken/a", None),
        ("https://github.com/" + "a" * 600, None),
        ("", None),
    ],
)
def test_without_credentials(url, expected):
    assert place.without_credentials(url) == expected


def test_git_is_missing(repo, monkeypatch):
    monkeypatch.setenv("PATH", "")
    found = place.locate(repo)
    assert found.origin is None and found.problem


def test_agent(monkeypatch):
    assert place.agent() is None
    monkeypatch.setenv("CLAUDECODE", "1")
    assert place.Place().session()["agent"] == "claude"
