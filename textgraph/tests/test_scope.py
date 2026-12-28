"""``check --staged`` / ``--changed`` / ``--diff`` and ``--recurse-submodules``."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from textgraph.cli import main
from textgraph.scope import DiffSpec, open_scopes, parse_range
from textgraph.snapshot import GitError

SRC = Path(__file__).resolve().parent.parent
IDENTITY = ("-c", "user.email=textgraph@example.com", "-c", "user.name=textgraph")


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *IDENTITY, "-c", "protocol.file.allow=always", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )
    return result.stdout.decode("utf-8").strip()


def commit(root: Path, message: str = "change") -> str:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def check(capsys: pytest.CaptureFixture[str]):
    """Run ``check --json`` and return ({(source, raw): status}, stderr)."""

    def run(root: Path, *args: str) -> tuple[dict[tuple[str, str], str], str]:
        capsys.readouterr()
        code = main(["--path", str(root), "check", "--json", *args])
        captured = capsys.readouterr()
        assert code in (0, 1), captured.err
        findings = json.loads(captured.out)["findings"]
        assert code == int(any(f["status"] != "external" for f in findings))
        return {(f["source"], f["raw"]): f["status"] for f in findings}, captured.err

    return run


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("A", DiffSpec("range", base="A")),
        ("A..", DiffSpec("range", base="A")),
        ("A...", DiffSpec("range", base="A", merge_base=True)),
        ("A..B", DiffSpec("range", base="A", tip="B")),
        ("v1.0...B", DiffSpec("range", base="v1.0", tip="B", merge_base=True)),
    ],
)
def test_parse_range(text: str, expected: DiffSpec) -> None:
    assert parse_range(text) == expected


@pytest.mark.parametrize("text", ["", "..", "...", "...B"])
def test_range_without_a_base_is_an_error(text: str) -> None:
    with pytest.raises(GitError):
        parse_range(text)


def test_deleted_target_breaks_an_untouched_file(git_repo: Path, write, check) -> None:
    write(git_repo, "README.md", "[g](docs/guide.md) [old](./gone.md)\n")
    write(git_repo, "docs/guide.md", "g\n")
    first = commit(git_repo)
    (git_repo / "docs" / "guide.md").unlink()
    expected = {("README.md", "docs/guide.md"): "unresolved"}
    found, err = check(git_repo, "--changed")
    assert found == expected
    assert "1 broken link already there before the change" in err
    # Nothing is staged yet.
    assert check(git_repo, "--staged")[0] == {}
    git(git_repo, "add", "-A")
    assert check(git_repo, "--staged")[0] == expected
    second = commit(git_repo)
    assert check(git_repo, "--changed")[0] == {}
    assert check(git_repo, "--diff", first)[0] == expected
    assert check(git_repo, "--diff", f"{first}..{second}")[0] == expected


def test_equal_links_are_compared_by_count(git_repo: Path, write, check) -> None:
    write(git_repo, "README.md", "[a](./gone.md)\n")
    commit(git_repo)
    write(git_repo, "README.md", "# Title\n\n[a](./gone.md)\n")
    assert check(git_repo, "--changed")[0] == {}
    write(git_repo, "README.md", "[a](./gone.md)\n[b](./gone.md)\n")
    found, err = check(git_repo, "--changed")
    assert found == {("README.md", "./gone.md"): "unresolved"}
    assert "1 broken link already" in err


def test_moved_file_keeps_its_old_breaks_and_shows_new_ones(git_repo: Path, write, check) -> None:
    body = "[old](./gone.md) [up](../README.md)\n" + "text\n" * 20
    write(git_repo, "README.md", "hi\n")
    write(git_repo, "docs/メモ.md", body)
    first = commit(git_repo)
    # Without `git mv`, and one directory deeper: `../README.md` no longer fits.
    write(git_repo, "docs/deep/メモ.md", body + "edited\n")
    (git_repo / "docs" / "メモ.md").unlink()
    expected = {("docs/deep/メモ.md", "../README.md")}
    status = git(git_repo, "status", "--porcelain")
    objects = git(git_repo, "count-objects")
    assert set(check(git_repo, "--changed")[0]) == expected
    # Finding the move must not touch the real index or the object database.
    assert git(git_repo, "status", "--porcelain") == status
    assert git(git_repo, "count-objects") == objects
    git(git_repo, "add", "-A")
    assert set(check(git_repo, "--staged")[0]) == expected
    second = commit(git_repo)
    assert set(check(git_repo, "--diff", f"{first}..{second}")[0]) == expected


def test_changes_list_edits_deletions_and_moves(git_repo: Path, write) -> None:
    write(git_repo, "a.md", "a\n" * 20)
    write(git_repo, "b.md", "b\n")
    write(git_repo, "c.md", "c\n")
    commit(git_repo)
    (git_repo / "a.md").rename(git_repo / "moved.md")
    (git_repo / "b.md").unlink()
    write(git_repo, "c.md", "changed\n")
    write(git_repo, "new.md", "new\n")
    changes = open_scopes(git_repo, DiffSpec("changed"))[0].changes
    assert changes.moved == {"moved.md": "a.md"}
    assert changes.deleted == {"b.md"}
    assert changes.changed == {"c.md", "new.md"}


def test_forgotten_git_add_is_untracked(git_repo: Path, write, check) -> None:
    write(git_repo, ".gitignore", "build/\n")
    write(git_repo, "README.md", "hi\n")
    commit(git_repo)
    write(git_repo, "new.md", "new\n")
    write(git_repo, "intent.md", "new\n")
    write(git_repo, "build/out.md", "generated\n")
    write(git_repo, "README.md", "[n](new.md) [i](intent.md) [b](build/out.md) [x](./no.md)\n")
    git(git_repo, "add", "README.md")
    git(git_repo, "add", "-N", "intent.md")
    assert check(git_repo, "--staged", "--external")[0] == {
        ("README.md", "new.md"): "untracked",
        ("README.md", "intent.md"): "untracked",
        ("README.md", "build/out.md"): "external",
        ("README.md", "./no.md"): "unresolved",
    }
    # On disk everything but the last one is there.
    assert set(check(git_repo, "--changed")[0]) == {("README.md", "./no.md")}


def test_staged_reads_the_index_not_the_disk(git_repo: Path, write, check) -> None:
    write(git_repo, "README.md", "hi\n")
    commit(git_repo)
    write(git_repo, "README.md", "[staged](./a.md)\r\n")
    git(git_repo, "add", "README.md")
    write(git_repo, "README.md", "[disk](./b.md)\n")
    assert set(check(git_repo, "--staged")[0]) == {("README.md", "./a.md")}
    assert set(check(git_repo, "--changed")[0]) == {("README.md", "./b.md")}


def test_config_is_read_from_the_checked_state(git_repo: Path, write, check) -> None:
    write(git_repo, "README.md", "hi\n")
    commit(git_repo)
    write(git_repo, "README.md", "[a](./page.md)\n")
    git(git_repo, "add", "README.md")
    write(git_repo, ".textgraph.toml", 'ignore_targets = ["page.md"]\n')
    assert check(git_repo, "--changed")[0] == {}
    assert set(check(git_repo, "--staged")[0]) == {("README.md", "./page.md")}
    git(git_repo, "add", ".textgraph.toml")
    write(git_repo, ".textgraph.toml", "broken\n")
    assert check(git_repo, "--staged")[0] == {}


def test_before_the_first_commit_everything_is_new(git_repo: Path, write, check) -> None:
    write(git_repo, "README.md", "[a](./gone.md)\n")
    assert set(check(git_repo, "--changed")[0]) == {("README.md", "./gone.md")}
    assert check(git_repo, "--staged")[0] == {}
    git(git_repo, "add", "-A")
    assert set(check(git_repo, "--staged")[0]) == {("README.md", "./gone.md")}


def test_three_dots_start_at_the_common_ancestor(git_repo: Path, write, check) -> None:
    write(git_repo, "README.md", "[g](guide.md)\n")
    write(git_repo, "guide.md", "g\n")
    commit(git_repo)
    git(git_repo, "branch", "-M", "main")
    git(git_repo, "checkout", "-q", "-b", "topic")
    write(git_repo, "topic.md", "[t](./gone.md)\n")
    commit(git_repo)
    git(git_repo, "checkout", "-q", "main")
    # Broken on both sides: seen from main's tip the topic adds nothing.
    write(git_repo, "topic.md", "[t](./gone.md)\n")
    commit(git_repo, "main adds it too")
    git(git_repo, "checkout", "-q", "topic")
    assert check(git_repo, "--diff", "main")[0] == {}
    expected = {("topic.md", "./gone.md")}
    assert set(check(git_repo, "--diff", "main...topic")[0]) == expected
    # An omitted right side is the working tree, untracked files included.
    write(git_repo, "draft.md", "[d](./gone.md)\n")
    assert set(check(git_repo, "--diff", "main...")[0]) == expected | {("draft.md", "./gone.md")}


def test_scripts_combine_with_a_diff(git_repo: Path, write, check) -> None:
    write(git_repo, "tool.py", "# [g](guide.md) [old](./gone.md)\n")
    write(git_repo, "guide.md", "g\n")
    commit(git_repo)
    (git_repo / "guide.md").unlink()
    assert check(git_repo, "--changed")[0] == {}
    assert set(check(git_repo, "--changed", "--scripts")[0]) == {("tool.py", "guide.md")}


def test_paths_may_name_files_that_only_the_commit_has(git_repo: Path, write, check) -> None:
    write(git_repo, "README.md", "hi\n")
    first = commit(git_repo)
    write(git_repo, "docs/a.md", "[x](./gone.md)\n")
    write(git_repo, "b.md", "[x](./gone.md)\n")
    second = commit(git_repo)
    git(git_repo, "rm", "-q", "-r", "docs")
    found, _err = check(git_repo, "--diff", f"{first}..{second}", str(git_repo / "docs"))
    assert set(found) == {("docs/a.md", "./gone.md")}


def test_unknown_ref_and_combined_flags_exit_two(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "hi\n")
    commit(git_repo)
    assert main(["--path", str(git_repo), "check", "--diff", "nope..HEAD"]) == 2
    assert "no such commit: nope" in capsys.readouterr().err
    with pytest.raises(SystemExit) as stopped:
        main(["--path", str(git_repo), "check", "--staged", "--changed"])
    assert stopped.value.code == 2


def test_shallow_clone_without_the_ancestor_says_what_to_do(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "hi\n")
    commit(git_repo)
    git(git_repo, "branch", "-M", "main")
    git(git_repo, "checkout", "-q", "-b", "topic")
    git(git_repo, "commit", "-q", "--allow-empty", "-m", "topic")
    git(git_repo, "checkout", "-q", "main")
    git(git_repo, "commit", "-q", "--allow-empty", "-m", "main")
    clone = git_repo.parent / "clone"
    git(
        git_repo.parent,
        "clone",
        "-q",
        "--depth=1",
        "--no-single-branch",
        git_repo.as_uri(),
        "clone",
    )
    range_ = "origin/main...origin/topic"
    assert main(["--path", str(clone), "check", "--diff", range_]) == 2
    err = capsys.readouterr().err
    assert "no common ancestor" in err
    assert "fetch-depth: 0" in err


@pytest.mark.parametrize("how", ["only", "all"])
def test_hook_sees_the_temporary_index(git_repo: Path, write, how: str) -> None:
    # `git commit -- <path>` and `git commit -a` give the hook another index.
    write(git_repo, "a.md", "hi\n")
    write(git_repo, "b.md", "hi\n")
    commit(git_repo)
    hook = git_repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(
        "#!/bin/sh\n"
        f'PYTHONPATH="{SRC.as_posix()}" "{Path(sys.executable).as_posix()}"'
        " -m textgraph check --staged >hook.out 2>&1\nexit 0\n",
        encoding="utf-8",
        newline="\n",
    )
    hook.chmod(0o755)
    write(git_repo, "a.md", "[a](./gone-a.md)\n")
    write(git_repo, "b.md", "[b](./gone-b.md)\n")
    if how == "only":
        git(git_repo, "add", "b.md")
        git(git_repo, "commit", "-q", "-m", "x", "--", "a.md")
    else:
        git(git_repo, "commit", "-q", "-a", "-m", "x")
    out = (git_repo / "hook.out").read_text(encoding="utf-8")
    assert "a.md:1: ./gone-a.md" in out
    assert ("b.md:1: ./gone-b.md" in out) == (how == "all")


@pytest.fixture
def family(git_repo: Path, write) -> Path:
    """A parent whose README links into ``sub``, and ``sub`` linking back out."""
    origin = git_repo.parent / "origin"
    origin.mkdir()
    git(origin, "init", "-q")
    write(origin, ".gitignore", "gen/\n")
    write(origin, "guide.md", "g\n")
    write(origin, "up.md", "[p](../parent.md) [self](../sub/guide.md) [old](../never.md)\n")
    commit(origin)
    write(git_repo, "parent.md", "p\n")
    write(git_repo, "README.md", "[g](sub/guide.md) [gen](sub/gen/x.md)\n")
    git(git_repo, "submodule", "--quiet", "add", str(origin), "sub")
    commit(git_repo)
    return git_repo


def test_pointer_update_shows_links_the_submodule_broke(family: Path, write, check) -> None:
    sub = family / "sub"
    before = git(family, "rev-parse", "HEAD")
    git(sub, "mv", "guide.md", "manual.md")
    broken = {("README.md", "sub/guide.md"): "unresolved"}
    assert check(family, "--changed")[0] == broken
    commit(sub)
    # The parent's next commit does not have the new pointer yet.
    assert check(family, "--staged")[0] == {}
    write(family, "README.md", "[g](sub/manual.md)\n")
    git(family, "add", "README.md")
    assert check(family, "--staged")[0] == {("README.md", "sub/manual.md"): "stale-pointer"}
    git(family, "add", "sub")
    assert check(family, "--staged")[0] == {}
    git(family, "checkout", before, "--", "README.md")
    assert check(family, "--staged")[0] == broken
    after = commit(family)
    assert check(family, "--diff", f"{before}..{after}")[0] == broken


def test_submodule_that_is_not_here_is_external(family: Path, write, check) -> None:
    write(family, "new.md", "[a](sub/any.md)\n")
    git(family, "add", "new.md")
    git(family, "submodule", "--quiet", "deinit", "-f", "sub")
    assert check(family, "--staged")[0] == {}
    assert check(family, "--changed", "--recurse-submodules")[0] == {}
    found, _err = check(family, "--external")
    assert found[("new.md", "sub/any.md")] == "external"


def test_recurse_checks_submodules_against_the_same_state(family: Path, check) -> None:
    before = git(family, "rev-parse", "HEAD")
    assert check(family, "--recurse-submodules")[0] == {("sub/up.md", "../never.md"): "unresolved"}
    git(family, "rm", "-q", "parent.md")
    broken = {("sub/up.md", "../parent.md"): "unresolved"}
    for flag in ("--changed", "--staged"):
        found, err = check(family, flag, "--recurse-submodules")
        assert found == broken
        assert "1 broken link already there" in err
        # A break the parent made is not the submodule's own change.
        assert check(family / "sub", flag)[0] == {}
    after = commit(family)
    assert check(family, "--diff", f"{before}..{after}", "--recurse-submodules")[0] == broken
    # Alone, a commit of the submodule does not say what its parent looked like.
    assert check(family / "sub", "--diff", "HEAD..HEAD", "--external")[0] == {
        ("up.md", raw): "external" for raw in ("../parent.md", "../sub/guide.md", "../never.md")
    }


def test_recurse_sees_the_submodules_own_staged_files(family: Path, write, check) -> None:
    sub = family / "sub"
    write(sub, "extra.md", "e\n")
    write(sub, "up.md", "[self](../sub/extra.md) [g](./gone.md)\n")
    git(sub, "add", "-A")
    found, _err = check(family, "--staged", "--recurse-submodules")
    assert found == {("sub/up.md", "./gone.md"): "unresolved"}


def test_recurse_limits_paths_across_repositories(family: Path, write, check) -> None:
    write(family, "a.md", "[x](./gone.md)\n")
    write(family, "sub/docs/b.md", "[x](./gone.md)\n")
    a, b = ("a.md", "./gone.md"), ("sub/docs/b.md", "./gone.md")
    old = ("sub/up.md", "../never.md")

    def found(path: str) -> set[tuple[str, str]]:
        return set(check(family, "--recurse-submodules", str(family / path))[0])

    assert found("a.md") == {a}
    assert found("sub/docs") == {b}
    assert found("sub") == {b, old}
    assert found(".") == {a, b, old}


@pytest.fixture
def reasons(capsys: pytest.CaptureFixture[str]):
    """Run ``check --staged --recurse-submodules --external`` from ``root``.

    Returns {(source, raw): (status, confidence)}. Only the index is read, so a
    link is followed through the repositories instead of being found on disk.
    """

    def run(root: Path) -> dict[tuple[str, str], tuple[str, str]]:
        capsys.readouterr()
        main(
            ["--path", str(root), "check", "--staged", "--recurse-submodules", "--external"]
            + ["--json"]
        )
        findings = json.loads(capsys.readouterr().out)["findings"]
        return {(f["source"], f["raw"]): (f["status"], f["confidence"]) for f in findings}

    return run


@pytest.fixture
def nested(family: Path, write) -> Path:
    """``family`` with one more submodule, ``sub/inner``."""
    origin = family.parent / "inner-origin"
    origin.mkdir()
    git(origin, "init", "-q")
    write(origin, "page.md", "i\n")
    commit(origin)
    git(family / "sub", "submodule", "--quiet", "add", str(origin), "inner")
    commit(family / "sub")
    commit(family)
    return family


def test_link_from_a_folder_of_a_submodule_reaches_the_parent(family: Path, write, reasons) -> None:
    write(family, "sub/docs/deep.md", "[p](../../parent.md) [gone](../../gone.md)\n")
    git(family / "sub", "add", "-A")
    found = reasons(family)
    assert found["sub/docs/deep.md", "../../parent.md"] == ("external", "other-repository")
    assert found["sub/docs/deep.md", "../../gone.md"] == ("unresolved", "unresolved")


def test_link_from_a_nested_submodule_reaches_the_outermost_repository(
    nested: Path, write, reasons
) -> None:
    write(nested, "sub/inner/up.md", "[p](../../parent.md) [new](../../new.md)\n")
    git(nested / "sub" / "inner", "add", "-A")
    write(nested, "new.md", "not added\n")
    found = reasons(nested)
    assert found["sub/inner/up.md", "../../parent.md"] == ("external", "other-repository")
    assert found["sub/inner/up.md", "../../new.md"] == ("untracked", "untracked")


def test_link_from_a_nested_submodule_out_of_every_repository(nested: Path, write, reasons) -> None:
    write(nested.parent, "outside.md", "o\n")
    write(nested, "sub/inner/up.md", "[o](../../../outside.md) [n](../../../nowhere.md)\n")
    git(nested / "sub" / "inner", "add", "-A")
    found = reasons(nested)
    # Nothing contains the outermost repository, so a missing file is no proof.
    assert found["sub/inner/up.md", "../../../outside.md"] == ("external", "on-disk")
    assert found["sub/inner/up.md", "../../../nowhere.md"] == ("external", "outside-root")


def test_extensionless_link_into_a_submodule(family: Path, write, reasons) -> None:
    # Only the full name, with ".md", matches the submodule's ignore rule.
    write(family, "sub/.gitignore", "gen/\nmade.md\n")
    write(family, "new.md", "[g](sub/guide) [g](sub/guide/) [m](sub/made) [m](sub/made/)\n")
    git(family, "add", "new.md")
    found = reasons(family)
    assert {raw: result for (source, raw), result in found.items() if source == "new.md"} == {
        "sub/guide": ("external", "other-repository"),
        "sub/guide/": ("external", "other-repository"),
        "sub/made": ("external", "ignored"),
        "sub/made/": ("external", "ignored"),
    }
