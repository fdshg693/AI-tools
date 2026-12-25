from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from textgraph.check import (
    Finding,
    RenameDestinations,
    _exists_on_disk,
    git_rename_destinations,
)
from textgraph.cli import main
from textgraph.fix import apply_findings, preview_hunks, replace_raw_in_line


def git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", *args],
        cwd=root,
        check=check,
        capture_output=True,
    )


def git_commit(root: Path, message: str, *, add_all: bool = True) -> None:
    if add_all:
        git(root, "add", "-A")
    git(
        root,
        "-c",
        "user.email=textgraph@example.com",
        "-c",
        "user.name=textgraph",
        "commit",
        "-m",
        message,
    )


def move_text(root: Path, src: str, dest: str) -> None:
    source = root.joinpath(*src.split("/"))
    target = root.joinpath(*dest.split("/"))
    target.parent.mkdir(parents=True, exist_ok=True)
    source.replace(target)


def test_check_reports_unresolved_and_ignores_urls(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(
        git_repo,
        "README.md",
        "See [web](https://example.com/gone.md) and [local](./missing.md).\n",
    )
    write(git_repo, "ok.md", "leaf\n")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 1
    out = capsys.readouterr().out
    assert "missing.md" in out
    assert "unresolved" in out
    assert "https://example.com" not in out


def test_check_clean_repo_exits_zero(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "See [ok](./ok.md).\n")
    write(git_repo, "ok.md", "leaf\n")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 0
    assert capsys.readouterr().out.strip() == "0 broken links"


def test_check_suggests_unique_basename_after_move(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "See [unique](unique-name.md).\n")
    write(git_repo, "notes/unique-name.md", "unique\n")
    move_text(git_repo, "notes/unique-name.md", "other/unique-name.md")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 1
    out = capsys.readouterr().out
    assert "unique-name.md" in out
    assert "other/unique-name.md" in out
    assert "unique-basename" in out
    assert "suggested" in out


def test_check_ambiguous_same_basename_is_not_rewritten(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "See [skill](SKILL.md).\n")
    write(git_repo, "pkg/a/SKILL.md", "a\n")
    write(git_repo, "pkg/b/SKILL.md", "b\n")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 1
    out = capsys.readouterr().out
    assert "ambiguous" in out
    assert "pkg/a/SKILL.md" in out
    assert "pkg/b/SKILL.md" in out
    capsys.readouterr()
    original = (git_repo / "README.md").read_text(encoding="utf-8")
    assert main(["--path", str(git_repo), "fix", "--apply"]) == 1
    assert (git_repo / "README.md").read_text(encoding="utf-8") == original
    err_out = capsys.readouterr().out
    assert "would apply" not in err_out
    assert "applied" not in err_out
    assert "skipped" in err_out


def test_fix_dry_run_does_not_write_unique_suffix(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "See [the guide](deep/file.md).\n")
    write(git_repo, "old/deep/file.md", "moved\n")
    write(git_repo, "other/file.md", "other\n")
    move_text(git_repo, "old/deep/file.md", "new/deep/file.md")
    original = (git_repo / "README.md").read_text(encoding="utf-8")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "fix"]) == 1
    out = capsys.readouterr().out
    assert "would apply" in out
    assert "new/deep/file.md" in out
    assert "See [the guide]" in out
    assert (git_repo / "README.md").read_text(encoding="utf-8") == original


def test_fix_apply_rewrites_unique_suffix_and_keeps_link_text(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "See [the guide](deep/file.md).\n")
    write(git_repo, "old/deep/file.md", "moved\n")
    write(git_repo, "other/file.md", "other\n")
    move_text(git_repo, "old/deep/file.md", "new/deep/file.md")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "fix", "--apply"]) == 0
    out = capsys.readouterr().out
    assert "applied" in out
    text = (git_repo / "README.md").read_text(encoding="utf-8")
    assert text == "See [the guide](new/deep/file.md).\n"
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 0


def test_fix_does_not_apply_unique_basename(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "See [unique](unique-name.md).\n")
    write(git_repo, "notes/unique-name.md", "unique\n")
    move_text(git_repo, "notes/unique-name.md", "other/unique-name.md")
    original = (git_repo / "README.md").read_text(encoding="utf-8")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "fix", "--apply"]) == 1
    assert (git_repo / "README.md").read_text(encoding="utf-8") == original
    out = capsys.readouterr().out
    assert "skipped" in out
    assert "unique-basename" in out
    assert "applied" not in out


def test_fix_apply_git_rename_when_basename_is_ambiguous(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "See [a](pkg/a/SKILL.md).\n")
    write(git_repo, "pkg/a/SKILL.md", "a\n")
    write(git_repo, "pkg/b/SKILL.md", "b\n")
    git_commit(git_repo, "initial")
    (git_repo / "pkg" / "c").mkdir()
    git(git_repo, "mv", "pkg/a/SKILL.md", "pkg/c/SKILL.md")
    git_commit(git_repo, "rename skill", add_all=False)
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 1
    check_out = capsys.readouterr().out
    assert "git-rename" in check_out
    assert "pkg/c/SKILL.md" in check_out
    assert main(["--path", str(git_repo), "fix", "--apply"]) == 0
    text = (git_repo / "README.md").read_text(encoding="utf-8")
    assert text == "See [a](pkg/c/SKILL.md).\n"


def test_fix_does_not_apply_basename_only_git_rename(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    # B1: a rename of a different same-name file must not rewrite the link.
    # The destination shares the "docs" directory name, so I4 keeps it as a hint.
    write(git_repo, "README.md", "See [x](docs/index.md).\n")
    write(git_repo, "pkg/index.md", "pkg\n")
    write(git_repo, "keep/index.md", "keep\n")
    git_commit(git_repo, "initial")
    (git_repo / "docs" / "moved").mkdir(parents=True)
    git(git_repo, "mv", "pkg/index.md", "docs/moved/index.md")
    git_commit(git_repo, "rename unrelated index", add_all=False)
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 1
    check_out = capsys.readouterr().out
    assert "git-rename-basename" in check_out
    assert "docs/moved/index.md" in check_out
    assert "suggested" in check_out
    assert main(["--path", str(git_repo), "fix", "--apply"]) == 1
    out = capsys.readouterr().out
    assert "applied" not in out
    assert "skipped" in out
    text = (git_repo / "README.md").read_text(encoding="utf-8")
    assert text == "See [x](docs/index.md).\n"


def test_check_drops_basename_rename_without_shared_directory(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    # I4: a same-name rename in an unrelated directory is not a candidate.
    write(git_repo, "README.md", "See [x](docs/index.md).\n")
    write(git_repo, "pkg/index.md", "pkg\n")
    write(git_repo, "keep/index.md", "keep\n")
    git_commit(git_repo, "initial")
    (git_repo / "moved").mkdir()
    git(git_repo, "mv", "pkg/index.md", "moved/index.md")
    git_commit(git_repo, "rename unrelated index", add_all=False)
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 1
    out = capsys.readouterr().out
    assert "unresolved" in out
    assert "moved/index.md" not in out
    assert "keep/index.md" not in out


def test_check_narrows_ambiguous_candidates_by_directory_name(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    # I4: only candidates sharing a directory name with the link are listed.
    write(
        git_repo,
        "docs/README.md",
        "See [a](../tools/x/SKILL.md) and [b](../plugins/y/SKILL.md).\n",
    )
    write(git_repo, "plugins/a/SKILL.md", "a\n")
    write(git_repo, "plugins/b/SKILL.md", "b\n")
    write(git_repo, "other/c/SKILL.md", "c\n")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 1
    lines = capsys.readouterr().out.splitlines()
    tools_line = next(line for line in lines if "../tools/x/SKILL.md" in line)
    plugins_line = next(line for line in lines if "../plugins/y/SKILL.md" in line)
    assert "unresolved" in tools_line
    assert "a/SKILL.md" not in tools_line
    assert "ambiguous" in plugins_line
    assert "plugins/a/SKILL.md" in plugins_line
    assert "plugins/b/SKILL.md" in plugins_line
    assert "other/c/SKILL.md" not in plugins_line


def test_check_reports_link_that_only_resolves_by_suffix(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    # B4: moving a file one level deeper breaks its "../" link, but the
    # resolver still finds the target by suffix. check must report it.
    write(git_repo, "tools/plugin/README.md", "See [doc](../_plugin/guide.md).\n")
    write(git_repo, "tools/_plugin/guide.md", "guide\n")
    write(git_repo, "tools/_plugin/other/guide.md", "other\n")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 0
    move_text(git_repo, "tools/plugin/README.md", "tools/plugin/deep/README.md")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 1
    out = capsys.readouterr().out
    assert "suggested" in out
    assert "unique-suffix" in out
    assert "tools/_plugin/guide.md" in out
    assert main(["--path", str(git_repo), "fix", "--apply"]) == 0
    capsys.readouterr()
    text = (git_repo / "tools/plugin/deep/README.md").read_text(encoding="utf-8")
    assert text == "See [doc](../../_plugin/guide.md).\n"
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 0


def test_check_does_not_report_wiki_basename_resolution(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "See [[guide.md]].\n")
    write(git_repo, "notes/guide.md", "guide\n")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 0


def test_check_reports_markdown_basename_resolution(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "See [g](guide.md).\n")
    write(git_repo, "notes/guide.md", "guide\n")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 1
    out = capsys.readouterr().out
    assert "unique-basename" in out
    assert "notes/guide.md" in out


def test_check_accepts_directory_link_without_index_file(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    # B2: a directory with tracked files is a valid target without README.md.
    write(git_repo, "pkg/README.md", "See [skills](skills/) and [root](../).\n")
    write(git_repo, "pkg/skills/a/SKILL.md", "a\n")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 0


@pytest.mark.parametrize(
    "original",
    [
        b"# Title\r\n\r\nSee [a](./deep/file.md).\r\nTail line\r\n",
        b"# Title\n\r\nSee [a](./deep/file.md).\r\nTail\nlast-no-newline",
    ],
    ids=["crlf", "mixed"],
)
def test_fix_apply_keeps_line_endings(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str], original: bytes
) -> None:
    # B3: only the rewritten path changes; every other byte stays as-is.
    intro = git_repo / "docs" / "intro.md"
    intro.parent.mkdir(parents=True)
    intro.write_bytes(original)
    write(git_repo, "docs/old/deep/file.md", "moved\n")
    write(git_repo, "docs/other/file.md", "other\n")
    move_text(git_repo, "docs/old/deep/file.md", "docs/new/deep/file.md")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "fix"]) == 1
    assert "./new/deep/file.md" in capsys.readouterr().out
    assert intro.read_bytes() == original
    assert main(["--path", str(git_repo), "fix", "--apply"]) == 0
    expected = original.replace(b"./deep/file.md", b"./new/deep/file.md")
    assert intro.read_bytes() == expected


def test_fix_preserves_at_prefix(git_repo: Path, write, capsys: pytest.CaptureFixture[str]) -> None:
    write(git_repo, "docs/intro.md", "See @./deep/file.md\n")
    write(git_repo, "docs/old/deep/file.md", "moved\n")
    write(git_repo, "docs/other/file.md", "other\n")
    move_text(git_repo, "docs/old/deep/file.md", "docs/new/deep/file.md")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "fix", "--apply"]) == 0
    text = (git_repo / "docs" / "intro.md").read_text(encoding="utf-8")
    assert text == "See @./new/deep/file.md\n"


def test_git_rename_skipped_without_git(tmp_path: Path) -> None:
    assert (
        git_rename_destinations(
            tmp_path,
            basename="file.md",
            old_path="old/file.md",
            current_files={"new/file.md"},
        )
        == RenameDestinations()
    )


def test_check_ignores_script_links_without_scripts_flag(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "ok\n")
    write(git_repo, "tool.py", "# See [gone](./missing.md) and @./also-gone.md\n")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 0
    assert capsys.readouterr().out.strip() == "0 broken links"


def test_check_scripts_reports_markdown_and_at_links(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "ok\n")
    write(git_repo, "tool.py", "# See [gone](./missing.md)\n# also @./also-gone.md\n")
    write(git_repo, "justfile", "# [guide](./no-guide.md)\n")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check", "--scripts"]) == 1
    out = capsys.readouterr().out
    assert "tool.py" in out
    assert "missing.md" in out
    assert "also-gone.md" in out
    assert "justfile" in out
    assert "no-guide.md" in out


def test_check_scripts_does_not_require_comment_syntax(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "ok\n")
    write(git_repo, "tool.py", 'X = "[gone](./missing.md)"\n')
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check", "--scripts"]) == 1
    assert "missing.md" in capsys.readouterr().out


def test_check_scripts_clean_script_exits_zero(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "See [ok](./ok.md).\n")
    write(git_repo, "ok.md", "leaf\n")
    write(git_repo, "tool.py", "# See [ok](./ok.md) and @./README.md\n")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check", "--scripts"]) == 0
    assert capsys.readouterr().out.strip() == "0 broken links"


def test_fix_scripts_apply_git_rename(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "ok\n")
    write(git_repo, "tool.py", "# See [a](pkg/a/note.md) and @./pkg/a/note.md\n")
    write(git_repo, "pkg/a/note.md", "a\n")
    write(git_repo, "pkg/b/note.md", "b\n")
    git_commit(git_repo, "initial")
    (git_repo / "pkg" / "c").mkdir()
    git(git_repo, "mv", "pkg/a/note.md", "pkg/c/note.md")
    git_commit(git_repo, "rename note", add_all=False)
    original = (git_repo / "tool.py").read_text(encoding="utf-8")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "fix"]) == 0
    assert (git_repo / "tool.py").read_text(encoding="utf-8") == original
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check", "--scripts"]) == 1
    check_out = capsys.readouterr().out
    assert "git-rename" in check_out
    assert "pkg/c/note.md" in check_out
    assert main(["--path", str(git_repo), "fix", "--scripts", "--apply"]) == 0
    out = capsys.readouterr().out
    assert "applied" in out
    text = (git_repo / "tool.py").read_text(encoding="utf-8")
    assert text == "# See [a](pkg/c/note.md) and @./pkg/c/note.md\n"
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check", "--scripts"]) == 0


def _external_repo(git_repo: Path, write) -> None:
    """Links that cannot be checked but exist on disk, plus one real break."""
    # A nested repository stands in for a submodule.
    sub = git_repo / "sub"
    sub.mkdir()
    git(sub, "init")
    write(sub, "doc.md", "nested\n")
    # A file next to the repository (an umbrella file seen from a submodule).
    write(git_repo.parent, "outside.md", "outside\n")
    # A gitignored generated file.
    write(git_repo, ".gitignore", "build/\n")
    write(git_repo, "build/out.md", "generated\n")
    write(
        git_repo,
        "docs/guide.md",
        "[sub](../sub/doc.md) [up](../../outside.md) [gen](../build/out.md)"
        " [dir](../sub) [gone](./missing.md)\n",
    )


def test_check_hides_links_that_exist_on_disk(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    _external_repo(git_repo, write)
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 1
    captured = capsys.readouterr()
    assert "missing.md" in captured.out
    for raw in ("sub/doc.md", "outside.md", "build/out.md", "../sub "):
        assert raw not in captured.out
    # ``../sub`` is the nested repository's own path, which git lists, so it
    # resolves exactly and is not counted as external.
    assert "3 links not checked" in captured.err
    assert "--external" in captured.err


def test_check_external_flag_lists_without_failing(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    _external_repo(git_repo, write)
    (git_repo / "docs" / "guide.md").write_text(
        "[sub](../sub/doc.md) [up](../../outside.md)\n", encoding="utf-8"
    )
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == "0 broken links"
    assert "2 links not checked" in captured.err
    assert main(["--path", str(git_repo), "check", "--external"]) == 0
    captured = capsys.readouterr()
    assert "../sub/doc.md" in captured.out
    assert "../../outside.md" in captured.out
    assert "external" in captured.out
    assert "on-disk" in captured.out
    assert captured.err == ""


def test_fix_never_rewrites_external_links(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    # Same basename tracked elsewhere: without the on-disk check this would
    # be suggested as a unique-basename / suffix candidate.
    write(git_repo, "other/sub/doc.md", "tracked twin\n")
    _external_repo(git_repo, write)
    (git_repo / "docs" / "guide.md").write_text("[sub](../sub/doc.md)\n", encoding="utf-8")
    original = (git_repo / "docs" / "guide.md").read_text(encoding="utf-8")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "fix", "--apply"]) == 0
    assert (git_repo / "docs" / "guide.md").read_text(encoding="utf-8") == original
    assert main(["--path", str(git_repo), "fix", "--apply", "--external"]) == 0
    out = capsys.readouterr().out
    assert "applied" not in out
    assert "external" in out
    assert (git_repo / "docs" / "guide.md").read_text(encoding="utf-8") == original


def test_check_scripts_treats_on_disk_links_as_external(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "ok\n")
    write(git_repo.parent, "outside.md", "outside\n")
    write(git_repo, "tool.py", "# See [up](../outside.md) and [gone](./missing.md)\n")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check", "--scripts"]) == 1
    captured = capsys.readouterr()
    assert "missing.md" in captured.out
    assert "outside.md" not in captured.out
    assert "1 links not checked" in captured.err


def _count_git_calls(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Record every rename query (``git log`` / ``git diff``) made by textgraph."""
    calls: list[list[str]] = []
    original = subprocess.run

    def recording_run(args, *rest, **kwargs):
        if isinstance(args, list) and args[:1] == ["git"] and ({"log", "diff"} & set(args)):
            calls.append(list(args))
        return original(args, *rest, **kwargs)

    monkeypatch.setattr(subprocess, "run", recording_run)
    return calls


def test_check_uses_staged_git_mv(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    # I8: right after `git mv` (not committed yet) the rename is already known.
    write(git_repo, "README.md", "See [a](pkg/a/SKILL.md).\n")
    write(git_repo, "pkg/a/SKILL.md", "a\n")
    write(git_repo, "pkg/b/SKILL.md", "b\n")
    git_commit(git_repo, "initial")
    (git_repo / "pkg" / "c").mkdir()
    git(git_repo, "mv", "pkg/a/SKILL.md", "pkg/c/SKILL.md")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 1
    out = capsys.readouterr().out
    assert "git-rename" in out
    assert "git-rename-basename" not in out
    assert "pkg/c/SKILL.md" in out
    assert main(["--path", str(git_repo), "fix", "--apply"]) == 0
    text = (git_repo / "README.md").read_text(encoding="utf-8")
    assert text == "See [a](pkg/c/SKILL.md).\n"


def test_check_follows_rename_chain(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "See [a](pkg/a/SKILL.md).\n")
    write(git_repo, "pkg/a/SKILL.md", "a\n")
    write(git_repo, "pkg/other/SKILL.md", "other\n")
    git_commit(git_repo, "initial")
    (git_repo / "pkg" / "b").mkdir()
    git(git_repo, "mv", "pkg/a/SKILL.md", "pkg/b/SKILL.md")
    git_commit(git_repo, "a to b", add_all=False)
    (git_repo / "pkg" / "c").mkdir()
    git(git_repo, "mv", "pkg/b/SKILL.md", "pkg/c/SKILL.md")
    git_commit(git_repo, "b to c", add_all=False)
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 1
    out = capsys.readouterr().out
    assert "git-rename" in out
    assert "pkg/c/SKILL.md" in out
    assert "pkg/b/SKILL.md" not in out
    assert main(["--path", str(git_repo), "fix", "--apply"]) == 0
    text = (git_repo / "README.md").read_text(encoding="utf-8")
    assert text == "See [a](pkg/c/SKILL.md).\n"


def test_rename_chain_ignores_older_rename_of_reused_path(git_repo: Path, write) -> None:
    # x/doc.md moved to y/doc.md long ago; later old/doc.md moved to x/doc.md
    # and then x/doc.md to z/doc.md. The old x→y rename is not part of the
    # chain from old/doc.md.
    write(git_repo, "x/doc.md", "first\n")
    write(git_repo, "old/doc.md", "second\n")
    git_commit(git_repo, "initial")
    (git_repo / "y").mkdir()
    git(git_repo, "mv", "x/doc.md", "y/doc.md")
    git_commit(git_repo, "x to y", add_all=False)
    git(git_repo, "mv", "old/doc.md", "x/doc.md")
    git_commit(git_repo, "old to x", add_all=False)
    (git_repo / "z").mkdir()
    git(git_repo, "mv", "x/doc.md", "z/doc.md")
    git_commit(git_repo, "x to z", add_all=False)
    found = git_rename_destinations(
        git_repo,
        basename="doc.md",
        old_path="old/doc.md",
        current_files={"y/doc.md", "z/doc.md"},
    )
    assert found == RenameDestinations(exact=("z/doc.md",))


def test_check_does_not_call_git_without_broken_links(
    git_repo: Path, write, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "See [g](docs/guide.md).\n")
    write(git_repo, "docs/guide.md", "guide\n")
    git_commit(git_repo, "initial")
    calls = _count_git_calls(monkeypatch)
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 0
    assert calls == []


def test_check_reads_rename_history_once(
    git_repo: Path, write, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write(
        git_repo,
        "README.md",
        "[a](pkg/a/one.md) [b](pkg/a/two.md) [c](pkg/a/three.md) [d](gone/four.md)\n",
    )
    for name in ("one", "two", "three"):
        write(git_repo, f"pkg/a/{name}.md", f"{name}\n")
    git_commit(git_repo, "initial")
    git(git_repo, "mv", "pkg/a", "pkg/moved")
    git_commit(git_repo, "move a", add_all=False)
    calls = _count_git_calls(monkeypatch)
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 1
    assert len([call for call in calls if "log" in call]) == 1
    assert len([call for call in calls if "diff" in call]) == 1


def test_check_git_rename_with_non_ascii_path(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "See [m](docs/a/メモ.md).\n")
    write(git_repo, "docs/a/メモ.md", "memo\n")
    write(git_repo, "docs/b/メモ.md", "other\n")
    git_commit(git_repo, "initial")
    (git_repo / "docs" / "c").mkdir()
    git(git_repo, "mv", "docs/a/メモ.md", "docs/c/メモ.md")
    git_commit(git_repo, "rename memo", add_all=False)
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 1
    out = capsys.readouterr().out
    assert "git-rename" in out
    assert "docs/c/メモ.md" in out


def test_excluded_files_are_not_link_sources(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, ".textgraph.toml", 'exclude = ["output/**"]\n')
    write(git_repo, "README.md", "See [page](output/page.md).\n")
    write(git_repo, "output/page.md", "[gone](/site/absolute/path.md)\n")
    capsys.readouterr()
    # The link to the excluded file still resolves, and the excluded file's
    # own broken link is not reported.
    assert main(["--path", str(git_repo), "check"]) == 0
    assert capsys.readouterr().out.strip() == "0 broken links"


def test_check_scripts_skips_template_fragments(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "ok\n")
    write(
        git_repo,
        "tool.py",
        'A = f"[x]({name}.md)"\n'
        'B = "[x]($HOME/a.md)"\n'
        'C = "[x](docs/*.md)"\n'
        'D = "[x](./real-missing.md)"\n',
    )
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check", "--scripts"]) == 1
    out = capsys.readouterr().out
    assert "real-missing.md" in out
    assert "{name}" not in out
    assert "$HOME" not in out
    assert "*.md" not in out


def test_document_template_links_are_still_reported(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "[x]({var}.md)\n")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 1
    assert "{var}.md" in capsys.readouterr().out


def test_check_scripts_skips_backslash_and_bare_word_raws(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "ok\n")
    write(
        git_repo,
        "tool.py",
        'A = r"\\[x\\](\\d+)"\n'
        "B = FORMATTERS[fmt](results)\n"
        'C = "[x](docs\\\\old.md)"\n'
        'D = "[x](missing-name.md)"\n',
    )
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check", "--scripts"]) == 1
    out = capsys.readouterr().out
    assert "missing-name.md" in out
    assert "\\d+" not in out
    assert "results" not in out
    assert "old.md" not in out


def test_document_backslash_and_bare_word_links_are_still_reported(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "[x](NOTES) and [y](docs\\gone.md)\n")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 1
    out = capsys.readouterr().out
    assert "NOTES" in out
    assert "docs\\gone.md" in out


def test_scripts_exclude_only_limits_the_script_scan(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, ".textgraph.toml", 'scripts_exclude = ["**/tests/**"]\n')
    write(git_repo, "README.md", "ok\n")
    write(git_repo, "pkg/tests/test_a.py", "# [fixture](./missing-fixture.md)\n")
    write(git_repo, "pkg/tests/notes.md", "[gone](./missing-note.md)\n")
    write(git_repo, "pkg/tool.py", "# [gone](./missing-tool.md)\n")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check", "--scripts"]) == 1
    out = capsys.readouterr().out
    assert "missing-fixture.md" not in out
    assert "missing-tool.md" in out
    # Documents under tests/ are still checked.
    assert "missing-note.md" in out


def test_check_json_shape(git_repo: Path, write, capsys: pytest.CaptureFixture[str]) -> None:
    # I5: findings carry every column of the table plus kind and replacement.
    write(git_repo, "README.md", "See [a](docs/old/guide.md) and [b](./missing.md).\n")
    write(git_repo, "docs/new/guide.md", "g\n")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["external"] == 0
    assert [f["raw"] for f in data["findings"]] == ["./missing.md", "docs/old/guide.md"]
    second, first = data["findings"]
    assert set(first) == {
        "source",
        "line",
        "raw",
        "kind",
        "status",
        "confidence",
        "suggested",
        "replacement",
    }
    assert first["source"] == "README.md"
    assert first["line"] == 1
    assert first["kind"] == "markdown"
    assert first["status"] == "suggested"
    assert first["suggested"] == ["docs/new/guide.md"]
    assert first["replacement"] == "docs/new/guide.md"
    assert second["status"] == "unresolved"
    assert second["suggested"] == []
    assert second["replacement"] is None


def test_check_json_counts_external_and_lists_it_with_flag(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    _external_repo(git_repo, write)
    capsys.readouterr()
    main(["--path", str(git_repo), "check", "--json"])
    hidden = json.loads(capsys.readouterr().out)
    assert hidden["external"] >= 1
    assert all(f["status"] != "external" for f in hidden["findings"])
    main(["--path", str(git_repo), "check", "--json", "--external"])
    shown = json.loads(capsys.readouterr().out)
    assert shown["external"] == hidden["external"]
    assert sum(f["status"] == "external" for f in shown["findings"]) == shown["external"]


@pytest.mark.parametrize(
    ("existing", "raw", "source", "expected"),
    [
        # Source-relative, then root-relative.
        ("docs/a.md", "a.md", "docs/x.md", True),
        ("a.md", "a.md", "docs/x.md", True),
        ("a.md", "a.md", "x.md", True),
        ("other/a.md", "a.md", "docs/x.md", False),
        # A leading "/" is root-relative only.
        ("a.md", "/a.md", "docs/x.md", True),
        ("docs/a.md", "/a.md", "docs/x.md", False),
        # ".md" is appended to the last non-empty part without an extension.
        ("docs/g.md", "g", "docs/x.md", True),
        ("g.md", "g#part", "docs/x.md", True),
        ("foo.md", "foo/", "x.md", True),
        ("a/b.md", "a//b", "x.md", True),
        (".cfg.md", ".cfg", "x.md", True),
        ("a.txt.md", "a.txt", "x.md", False),
        # ".." may leave the root.
        ("../outside.md", "../outside.md", "x.md", True),
        ("../outside.md", "../outside", "x.md", True),
        # ".." is normalized away even through a directory that is absent.
        ("a.md", "absent/../a.md", "x.md", True),
    ],
)
def test_exists_on_disk(
    tmp_path: Path, write, existing: str, raw: str, source: str, expected: bool
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    write(root, existing, "x\n")
    assert _exists_on_disk(root, raw, source) is expected


@pytest.mark.parametrize("raw", ["", "#anchor", "/", "//"])
def test_exists_on_disk_is_false_for_empty_path(tmp_path: Path, raw: str) -> None:
    assert _exists_on_disk(tmp_path, raw, "docs/x.md") is False


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("g", ["docs/g", "docs/g.md", "g", "g.md"]),
        ("/g", ["g", "g.md"]),
        ("foo/", ["docs/foo", "docs/foo.md", "foo", "foo.md"]),
        ("g.txt", ["docs/g.txt", "g.txt"]),
        ("", []),
    ],
)
def test_exists_on_disk_probe_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw: str, expected: list[str]
) -> None:
    probed: list[str] = []

    def missing(path: str) -> bool:
        probed.append(Path(path).relative_to(tmp_path).as_posix())
        return False

    monkeypatch.setattr(os.path, "exists", missing)
    result = _exists_on_disk(tmp_path, raw, "docs/x.md")
    monkeypatch.undo()
    assert result is False
    assert probed == expected


@pytest.mark.parametrize("error", [OSError, ValueError])
def test_exists_on_disk_tries_next_candidate_after_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    probed: list[str] = []

    def failing_first(path: str) -> bool:
        probed.append(path)
        if len(probed) == 1:
            raise error("boom")
        return True

    monkeypatch.setattr(os.path, "exists", failing_first)
    result = _exists_on_disk(tmp_path, "g", "docs/x.md")
    monkeypatch.undo()
    assert result is True
    assert len(probed) == 2


@pytest.mark.parametrize(
    ("kind", "line", "expected"),
    [
        # markdown / image: "](raw", then "](<raw>", then the bare raw.
        ("markdown", "p.md [a](p.md)", "p.md [a](n.md)"),
        ("markdown", "[a](<p.md>) [b](p.md)", "[a](<p.md>) [b](n.md)"),
        ("markdown", "p.md [a](<p.md>)", "p.md [a](<n.md>)"),
        ("markdown", "see p.md and p.md", "see n.md and p.md"),
        ("markdown", "[a](p.md) [b](p.md)", "[a](n.md) [b](p.md)"),
        ("image", "p.md ![a](p.md)", "p.md ![a](n.md)"),
        ("image", "![a](<p.md>) ![b](p.md)", "![a](<p.md>) ![b](n.md)"),
        ("image", "p.md ![a](<p.md>)", "p.md ![a](<n.md>)"),
        # wiki: "[[raw", then the bare raw.
        ("wiki", "p.md [[p.md]]", "p.md [[n.md]]"),
        ("wiki", "see p.md and p.md", "see n.md and p.md"),
        # at: "@raw", then the bare raw.
        ("at", "p.md @p.md", "p.md @n.md"),
        ("at", "see p.md and p.md", "see n.md and p.md"),
        # ref: "]: raw", "]:raw", "]: <raw>", then the bare raw.
        ("ref", "p.md [a]: p.md", "p.md [a]: n.md"),
        ("ref", "[a]:p.md [b]: p.md", "[a]:p.md [b]: n.md"),
        ("ref", "p.md [a]:p.md", "p.md [a]:n.md"),
        ("ref", "[a]: <p.md> [b]:p.md", "[a]: <p.md> [b]:n.md"),
        ("ref", "p.md [a]: <p.md>", "p.md [a]: <n.md>"),
        # "]:<raw>" without a space is not tried on its own.
        ("ref", "p.md [a]:<p.md>", "n.md [a]:<p.md>"),
        ("ref", "see p.md and p.md", "see n.md and p.md"),
        # Any other kind only replaces the bare raw.
        ("other", "p.md [a](p.md) @p.md", "n.md [a](p.md) @p.md"),
    ],
)
def test_replace_raw_in_line_needle_priority(kind: str, line: str, expected: str) -> None:
    assert replace_raw_in_line(line, "p.md", "n.md", kind) == expected


@pytest.mark.parametrize("ending", ["\r\n", "\n", "\r", ""])
def test_replace_raw_in_line_keeps_ending(ending: str) -> None:
    line = f"[a](p.md){ending}"
    assert replace_raw_in_line(line, "p.md", "n.md", "markdown") == f"[a](n.md){ending}"


@pytest.mark.parametrize("kind", ["markdown", "image", "wiki", "at", "ref", "other"])
@pytest.mark.parametrize("line", ["", "\n", "nothing here\r\n"])
def test_replace_raw_in_line_returns_none_without_match(kind: str, line: str) -> None:
    assert replace_raw_in_line(line, "p.md", "n.md", kind) is None


def test_unmatched_finding_is_skipped_by_preview_and_failed_by_apply(tmp_path: Path, write) -> None:
    write(tmp_path, "a.md", "nothing here\n[b](p.md)\n")
    missed, found = (
        Finding(
            source="a.md",
            raw="p.md",
            kind="markdown",
            line=line,
            status="suggested",
            confidence="unique-suffix",
            suggested=("n.md",),
            replacement="n.md",
        )
        for line in (1, 2)
    )
    assert preview_hunks(tmp_path, [missed, found]) == ["--- a.md:2\n- [b](p.md)\n+ [b](n.md)"]
    assert apply_findings(tmp_path, [missed, found]) == [missed]
    assert (tmp_path / "a.md").read_text(encoding="utf-8") == "nothing here\n[b](n.md)\n"


def _link_finding(
    source: str,
    line: int,
    raw: str = "p.md",
    replacement: str | None = "n.md",
) -> Finding:
    return Finding(
        source=source,
        raw=raw,
        kind="markdown",
        line=line,
        status="suggested",
        confidence="unique-suffix",
        suggested=(),
        replacement=replacement,
    )


def test_apply_findings_empty_input_returns_empty_list(tmp_path: Path) -> None:
    assert apply_findings(tmp_path, []) == []


def test_apply_findings_line_boundaries_and_failed_order(tmp_path: Path, write) -> None:
    write(tmp_path, "b.md", "[a](p.md)\n[b](p.md)\n")
    write(tmp_path, "docs/a.md", "[a](p.md)\n[b](p.md)")
    b_past_end = _link_finding("b.md", 3)
    b_first = _link_finding("b.md", 1)
    a_zero = _link_finding("docs/a.md", 0)
    a_none = _link_finding("docs/a.md", 1, replacement=None)
    a_last = _link_finding("docs/a.md", 2)
    a_negative = _link_finding("docs/a.md", -1)
    a_unmatched = _link_finding("docs/a.md", 1, raw="absent.md")

    failed = apply_findings(
        tmp_path, [a_zero, b_past_end, b_first, a_none, a_last, a_negative, a_unmatched]
    )

    # Sources are processed in ascending order ("b.md" < "docs/a.md").
    assert failed == [b_past_end, a_zero, a_none, a_negative, a_unmatched]
    assert (tmp_path / "docs" / "a.md").read_bytes() == b"[a](p.md)\n[b](n.md)"
    assert (tmp_path / "b.md").read_bytes() == b"[a](n.md)\n[b](p.md)\n"


def test_apply_findings_chains_same_line_in_input_order(tmp_path: Path) -> None:
    path = tmp_path / "a.md"
    path.write_bytes("見出し\r\n[x](p.md) [y](q.md)\r\ntail\rmore\n".encode())
    too_early = _link_finding("a.md", 2, raw="n.md", replacement="m.md")
    first = _link_finding("a.md", 2)
    second = _link_finding("a.md", 2, raw="n.md", replacement="z.md")
    third = _link_finding("a.md", 2, raw="q.md", replacement="r.md")

    assert apply_findings(tmp_path, [too_early, first, second, third]) == [too_early]
    assert path.read_bytes() == "見出し\r\n[x](z.md) [y](r.md)\r\ntail\rmore\n".encode()


@pytest.mark.parametrize(
    ("raw", "rewritten"),
    [("p.md", True), ("absent.md", False)],
    ids=["same-content-is-written", "all-failed-is-not-written"],
)
def test_apply_findings_writes_only_after_a_match(
    tmp_path: Path, write, raw: str, rewritten: bool
) -> None:
    write(tmp_path, "a.md", "[a](p.md)\n")
    path = tmp_path / "a.md"
    os.utime(path, (1_000_000, 1_000_000))

    apply_findings(tmp_path, [_link_finding("a.md", 1, raw=raw, replacement=raw)])

    assert (path.stat().st_mtime != 1_000_000) is rewritten
    assert path.read_bytes() == b"[a](p.md)\n"


def test_apply_findings_read_error_stops_at_that_source(tmp_path: Path, write) -> None:
    write(tmp_path, "a.md", "[a](p.md)\n")
    write(tmp_path, "c.md", "[c](p.md)\n")
    findings = [_link_finding(name, 1) for name in ("c.md", "b.md", "a.md")]

    with pytest.raises(OSError) as info:
        apply_findings(tmp_path, findings)

    assert type(info.value) is OSError
    assert isinstance(info.value.__cause__, FileNotFoundError)
    assert str(info.value) == f"failed to read b.md: {info.value.__cause__}"
    assert (tmp_path / "a.md").read_bytes() == b"[a](n.md)\n"
    assert (tmp_path / "c.md").read_bytes() == b"[c](p.md)\n"


def test_apply_findings_write_error_stops_at_that_source(tmp_path: Path, write) -> None:
    for name in ("a.md", "b.md", "c.md"):
        write(tmp_path, name, "[a](p.md)\n")
    findings = [_link_finding(name, 1) for name in ("c.md", "b.md", "a.md")]
    locked = tmp_path / "b.md"
    locked.chmod(0o444)
    try:
        with pytest.raises(OSError) as info:
            apply_findings(tmp_path, findings)
    finally:
        locked.chmod(0o644)

    assert type(info.value) is OSError
    assert isinstance(info.value.__cause__, PermissionError)
    assert str(info.value) == f"failed to write b.md: {info.value.__cause__}"
    assert (tmp_path / "a.md").read_bytes() == b"[a](n.md)\n"
    assert locked.read_bytes() == b"[a](p.md)\n"
    assert (tmp_path / "c.md").read_bytes() == b"[a](p.md)\n"


def test_apply_findings_does_not_wrap_decode_error(tmp_path: Path) -> None:
    path = tmp_path / "a.md"
    path.write_bytes(b"\xff [a](p.md)\n")

    with pytest.raises(UnicodeDecodeError):
        apply_findings(tmp_path, [_link_finding("a.md", 1)])

    assert path.read_bytes() == b"\xff [a](p.md)\n"


def test_check_clean_repo_json_is_empty(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "See [ok](./ok.md).\n")
    write(git_repo, "ok.md", "leaf\n")
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"findings": [], "external": 0}


def _check_json(root: Path, capsys: pytest.CaptureFixture[str], *extra: str) -> dict:
    capsys.readouterr()
    main(["--path", str(root), "check", "--json", "--external", *extra])
    return json.loads(capsys.readouterr().out)


def test_check_leaves_no_files_behind(git_repo: Path, write) -> None:
    write(git_repo, "README.md", "See [gone](./missing.md).\n")
    assert main(["--path", str(git_repo), "check"]) == 1
    assert sorted(path.name for path in git_repo.iterdir()) == [".git", "README.md"]


def test_deleted_tracked_file_is_neither_source_nor_target(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    # A plain `rm` leaves the path in `git ls-files --cached`.
    write(git_repo, "README.md", "See [guide](docs/guide.md).\n")
    write(git_repo, "docs/guide.md", "[x](./missing.md)\n")
    git_commit(git_repo, "initial")
    (git_repo / "docs" / "guide.md").unlink()
    findings = _check_json(git_repo, capsys)["findings"]
    assert [(f["source"], f["raw"]) for f in findings] == [("README.md", "docs/guide.md")]


def test_conflicted_file_is_read_once(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    # An unmerged path has several index entries.
    write(git_repo, "a.md", "base\n")
    git_commit(git_repo, "base")
    git(git_repo, "checkout", "-q", "-b", "other")
    write(git_repo, "a.md", "[x](./missing.md) other\n")
    git_commit(git_repo, "other")
    git(git_repo, "checkout", "-q", "-")
    write(git_repo, "a.md", "ours\n")
    git_commit(git_repo, "ours")
    git(
        git_repo,
        "-c",
        "user.email=t@example.com",
        "-c",
        "user.name=t",
        "merge",
        "other",
        check=False,
    )
    assert b"UU a.md" in git(git_repo, "status", "--porcelain").stdout
    assert len(_check_json(git_repo, capsys)["findings"]) == 1


def test_gitignored_target_is_external_without_being_on_disk(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    # A fresh clone has none of the generated files.
    write(git_repo, ".gitignore", "temp/\n*.gen.md\n")
    write(
        git_repo,
        "docs/guide.md",
        "[dir](../temp) [in](../temp/a/b.md) [root](temp/c.md) [gen](api.gen.md) [m](:メモ.gen.md)"
        " [gone](./missing.md)\n",
    )
    findings = _check_json(git_repo, capsys)["findings"]
    status = {f["raw"]: (f["status"], f["confidence"]) for f in findings}
    assert status.pop("./missing.md") == ("unresolved", "unresolved")
    assert len(status) == 5
    assert set(status.values()) == {("external", "ignored")}


@pytest.mark.parametrize(
    "rules",
    [b"temp/\r\n\r\nother/\r\n", b"*\n!*/\n!*.md\n", b"*.md\n!missing.md\n"],
    ids=["crlf-blank-line", "allowlist", "negated"],
)
def test_gitignore_rules_do_not_hide_a_broken_link(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str], rules: bytes
) -> None:
    (git_repo / ".gitignore").write_bytes(rules)
    write(git_repo, "docs/guide.md", "[gone](./missing.md)\n")
    git(git_repo, "add", "-f", "docs/guide.md")
    findings = _check_json(git_repo, capsys)["findings"]
    assert [f["status"] for f in findings] == ["unresolved"]


def test_path_git_refuses_does_not_hide_other_ignored_links(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    # `git check-ignore` fails as a whole for a path inside a submodule.
    sub = git_repo / "sub"
    sub.mkdir()
    git(sub, "init")
    write(sub, "doc.md", "nested\n")
    git_commit(sub, "nested")
    write(git_repo, ".gitignore", "temp/\n")
    write(git_repo, "README.md", "[a](temp/a.md) [s](sub/gone.md) [b](temp/b.md)\n")
    git_commit(git_repo, "add sub as a gitlink")
    findings = _check_json(git_repo, capsys)["findings"]
    assert {f["raw"]: f["status"] for f in findings} == {
        "temp/a.md": "external",
        "sub/gone.md": "unresolved",
        "temp/b.md": "external",
    }


def test_link_out_of_a_standalone_repository_is_external(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "docs/a.md", "[up](../../parent/x.md)\n")
    findings = _check_json(git_repo, capsys)["findings"]
    assert [(f["status"], f["confidence"]) for f in findings] == [("external", "outside-root")]


def test_link_out_of_a_submodule_is_checked_against_the_parent(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    origin = git_repo.parent / "origin"
    origin.mkdir()
    git(origin, "init")
    write(origin, "a.md", "[there](../here.md) [gone](../missing.md)\n")
    git_commit(origin, "initial")
    write(git_repo, "here.md", "here\n")
    git(git_repo, "-c", "protocol.file.allow=always", "submodule", "add", str(origin), "sub")
    findings = _check_json(git_repo / "sub", capsys)["findings"]
    assert {f["raw"]: f["status"] for f in findings} == {
        "../here.md": "external",
        "../missing.md": "unresolved",
    }


def test_check_prints_one_clickable_line_per_link(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, ".gitignore", "temp/\n")
    write(
        git_repo,
        "docs/a.md",
        "intro\n[x](./missing.md)\n[y](old/guide.md)\n[z](SKILL.md)\n[t](../temp/t.md)\n",
    )
    write(git_repo, "new/old/guide.md", "g\n")
    write(git_repo, "p/SKILL.md", "p\n")
    write(git_repo, "q/SKILL.md", "q\n")
    assert main(["--path", str(git_repo), "check", "--external"]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "docs/a.md:2: ./missing.md -> unresolved",
        "docs/a.md:3: old/guide.md -> suggested (unique-basename): new/old/guide.md",
        "docs/a.md:4: SKILL.md -> ambiguous: p/SKILL.md, q/SKILL.md",
        "docs/a.md:5: ../temp/t.md -> external (ignored)",
        "3 broken links",
    ]


def test_check_paths_limit_sources_but_not_targets(
    git_repo: Path,
    write,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write(git_repo, "README.md", "[a](./gone-root.md)\n")
    write(git_repo, "docs/a.md", "[ok](../README.md) [a](./gone-a.md)\n")
    write(git_repo, "docs/b.md", "[b](./gone-b.md)\n")
    write(git_repo, "docs-extra/c.md", "[c](./gone-c.md)\n")

    def broken(*args: str) -> list[str]:
        capsys.readouterr()
        main(["check", "--json", *args])
        return [f["raw"] for f in json.loads(capsys.readouterr().out)["findings"]]

    monkeypatch.chdir(git_repo)
    assert broken("docs") == ["./gone-a.md", "./gone-b.md"]
    assert broken("docs/a.md", "README.md") == ["./gone-root.md", "./gone-a.md"]
    assert len(broken(".")) == 4
    # Arguments are relative to the current directory, not to the root.
    monkeypatch.chdir(git_repo / "docs")
    assert broken("a.md") == ["./gone-a.md"]
    assert broken("../docs-extra") == ["./gone-c.md"]
    assert broken(str(git_repo / "docs" / "b.md")) == ["./gone-b.md"]


def test_check_rejects_paths_it_cannot_check(
    git_repo: Path, write, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "ok\n")
    write(git_repo, "tool.py", "# [x](./gone.md)\n")
    monkeypatch.chdir(git_repo)
    assert main(["check", "typo.md"]) == 2
    assert "no such file or directory: typo.md" in capsys.readouterr().err
    assert main(["check", ".."]) == 2
    assert "outside the repository" in capsys.readouterr().err
    # A file that is not a link source is not silently "fine".
    assert main(["check", "tool.py"]) == 0
    assert "nothing to check in tool.py" in capsys.readouterr().err
    assert main(["check", "tool.py", "--scripts"]) == 1
    assert "nothing to check" not in capsys.readouterr().err


def test_ignore_targets_skips_only_the_matching_links(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, ".textgraph.toml", 'ignore_targets = ["YYYY-MM-DD.md", "page-name"]\n')
    write(
        git_repo,
        "template.md",
        "[log](./YYYY-MM-DD.md#today) [[page-name]] [gone](./missing.md)\n",
    )
    write(git_repo, "tool.py", "# [log](./YYYY-MM-DD.md)\n")
    data = _check_json(git_repo, capsys, "--scripts")
    assert [f["raw"] for f in data["findings"]] == ["./missing.md"]
    assert data["external"] == 0
