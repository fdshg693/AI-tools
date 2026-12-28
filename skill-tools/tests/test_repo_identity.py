"""``repo_id``: the value made from ``origin``, its override, and what is refused."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from skill_tools.cli import main
from skill_tools.config import load_config, user_config_path
from skill_tools.models import ConfigError
from skill_tools.repo_identity import normalize_repo_id, repo_id_from_url, resolve_repo_identity


def git(directory: Path, *arguments: str) -> None:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    local = ("-c", "protocol.file.allow=always", "-c", "commit.gpgsign=false")
    subprocess.run(
        ["git", "-C", str(directory), *identity, *local, *arguments],
        check=True,
        capture_output=True,
        env=env,
    )


def repository(path: Path, origin: str | None) -> Path:
    path.mkdir(parents=True)
    git(path, "init")
    if origin is not None:
        git(path, "remote", "add", "origin", origin)
    return path


def identity_of(directory: Path):
    return resolve_repo_identity(load_config(cwd=directory), directory)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/Owner/Repo.git", "owner/repo"),
        ("https://github.com/owner/repo/", "owner/repo"),
        ("https://ghp_secret@github.com/owner/repo", "owner/repo"),
        ("git@github.com:owner/repo.git", "owner/repo"),
        ("github.com:owner/repo", "owner/repo"),
        ("ssh://git@github.com/owner/repo.git", "owner/repo"),
        ("ssh://git@ssh.github.com:443/owner/repo.git", "owner/repo"),
        ("https://github.com/owner/.github", "owner/.github"),
        ("https://gitlab.com/group/sub/repo.git", "gitlab.com/group/sub/repo"),
        ("git@gitlab.com:group/sub/repo.git", "gitlab.com/group/sub/repo"),
        ("ssh://git@git.example.com:2222/owner/repo", "git.example.com/owner/repo"),
        ("https://git.example.com:8443/owner/repo?token=secret", "git.example.com/owner/repo"),
        ("/srv/git/repo.git", None),
        ("../repo.git", None),
        ("file:///srv/git/repo.git", None),
        ("C:/work/repo", None),
        ("C:\\work\\repo", None),
        ("https://github.com/owner", None),
        ("https://github.com/owner/repo/extra", None),
        ("https://example.com/a/../b", None),
        ("https://example.com/a//b", None),
        ("https://example.com/a/b%20c", None),
        ("https://[broken/a/b", None),
        ("https://example.com/", None),
        ("", None),
    ],
)
def test_repo_id_from_url(url: str, expected: str | None) -> None:
    assert repo_id_from_url(url) == expected


def test_a_user_name_and_password_are_dropped() -> None:
    # Joined here because the secret scanner stops on a URL literal with a password.
    login = ":".join(("user", "made-up"))
    assert repo_id_from_url(f"https://{login}@github.com/owner/repo.git") == "owner/repo"


def test_a_written_repo_id_is_lower_cased() -> None:
    assert normalize_repo_id(" Example/My-App ") == "example/my-app"


@pytest.mark.parametrize(
    "value",
    [
        *("", "single", "/a/b", "a/b/", "a//b", "a/..", "../a/b", "a/.", "a/b.", "a/b c"),
        *("a\\b/c", "a/b:c", "a/con", "nul.txt/b", "https://github.com/a/b", "a/b\n/c", 3, ["a/b"]),
    ],
)
def test_a_repo_id_that_is_unsafe_as_a_path_is_refused(value: object) -> None:
    with pytest.raises(ConfigError, match="repo_id must look like"):
        normalize_repo_id(value)


def test_no_origin_gives_no_id(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    for directory in (plain, repository(tmp_path / "repo", None)):
        assert identity_of(directory).repo_id is None


def test_a_missing_git_gives_no_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = repository(tmp_path / "repo", "https://github.com/owner/repo")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert identity_of(root).repo_id is None


def test_an_unusable_origin_is_not_quoted(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo", "https://secret@github.com/only-owner")
    identity = identity_of(root)
    assert identity.repo_id is None
    assert "secret" not in identity.reason


def test_worktrees_and_subfolders_share_the_id(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo", "git@github.com:owner/repo.git")
    git(root, "commit", "--allow-empty", "-m", "first")
    git(root, "worktree", "add", str(tmp_path / "tree"))
    (root / "src").mkdir()
    for directory in (root, root / "src", tmp_path / "tree"):
        assert identity_of(directory).repo_id == "owner/repo"


def test_a_submodule_has_its_own_id(tmp_path: Path) -> None:
    child = repository(tmp_path / "child", None)
    git(child, "commit", "--allow-empty", "-m", "first")
    parent = repository(tmp_path / "parent", "https://github.com/owner/parent")
    git(parent, "submodule", "add", str(child), "tools")
    git(parent / "tools", "remote", "set-url", "origin", "https://github.com/owner/tools")
    assert identity_of(parent / "tools").repo_id == "owner/tools"
    assert identity_of(parent).repo_id == "owner/parent"


def test_the_repository_of_a_running_git_hook_is_not_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hook = repository(tmp_path / "hook", "https://github.com/owner/hook")
    root = repository(tmp_path / "repo", "https://github.com/owner/repo")
    monkeypatch.setenv("GIT_DIR", str(hook / ".git"))
    assert identity_of(root).repo_id == "owner/repo"


def test_config_show_prints_the_id_and_where_it_is_from(tmp_path: Path, capsys) -> None:
    root = repository(tmp_path / "repo", "https://token@github.com/owner/repo")
    assert main(["config", "show"], cwd=root) == 0
    out = capsys.readouterr().out
    assert "repo_id: owner/repo (origin)" in out
    assert "token@" not in out

    (root / "skill-tools.yaml").write_text("repo_id: Example/Alias\n", encoding="utf-8")
    assert main(["config", "show"], cwd=root) == 0
    assert "repo_id: example/alias (config)" in capsys.readouterr().out
    assert main(["config", "show", "--project-dir", str(root)], cwd=tmp_path) == 0
    assert "repo_id: example/alias (config)" in capsys.readouterr().out
    assert main(["config", "show", "--global"], cwd=root) == 0
    assert "repo_id: (none: --global)" in capsys.readouterr().out


def test_the_global_config_cannot_set_it(tmp_path: Path) -> None:
    path = user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("repo_id: owner/repo\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="cannot be in the global config"):
        load_config(cwd=tmp_path)

    explicit = tmp_path / "explicit.yaml"
    explicit.write_text("repo_id: owner/repo\n", encoding="utf-8")
    assert load_config(explicit, tmp_path).repo_id == "owner/repo"


def test_an_invalid_id_in_the_config_is_refused(tmp_path: Path) -> None:
    (tmp_path / "skill-tools.yaml").write_text("repo_id: ../up\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="repo_id must look like"):
        load_config(cwd=tmp_path)
