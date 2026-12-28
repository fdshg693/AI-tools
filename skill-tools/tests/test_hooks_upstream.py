"""`hooks upstream`: map installed hook edits onto the source modules, rebuild, and verify."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path, PurePosixPath

import pytest

from skill_tools.cli import main
from skill_tools.hooks.sourcemap import FileMap, Segment
from skill_tools.hooks.upstream import SourceEdit, combine_edits, lines, map_change
from skill_tools.models import InstallError

BUILD_SCRIPT = r'''
"""Fixture builder: generated = marker + a.py + separator + b.py, with a sourcemap."""
import json, sys
from pathlib import Path

root = Path(__file__).parent
out = root / "hooks" / "generated"
a = (root / "src" / "a.py").read_text(encoding="utf-8").splitlines(keepends=True)
b = (root / "src" / "b.py").read_text(encoding="utf-8").splitlines(keepends=True)
# Like a formatter: trailing whitespace is stripped from every line.
a = [line.rstrip() + "\n" for line in a]
b = [line.rstrip() + "\n" for line in b]
text = "# built\n" + "".join(a) + "# --\n" + "".join(b)
segments = [
    {"start": 1, "end": 1, "kind": "build", "source": "build.py"},
    {"start": 2, "end": 1 + len(a), "kind": "inlined", "source": "src/a.py",
     "sourceStart": 1, "sourceEnd": len(a)},
    {"start": 2 + len(a), "end": 2 + len(a), "kind": "build", "source": "build.py"},
    {"start": 3 + len(a), "end": 2 + len(a) + len(b), "kind": "adapter", "source": "src/b.py",
     "sourceStart": 1, "sourceEnd": len(b)},
]
outputs = {"claude/nested_rules.py": text, "kilo/nested_rules.py": text}
sourcemap = {
    "schemaVersion": 1,
    "generatedBy": "build.py",
    "build": BUILD,
    "check": CHECK,
    "files": [{"path": path, "segments": segments} for path in outputs],
}
outputs["sourcemap.json"] = json.dumps(sourcemap, indent=1) + "\n"
if "--check" in sys.argv:
    stale = [p for p, t in outputs.items() if (out / p).read_text(encoding="utf-8") != t]
    sys.exit(1 if stale else 0)
for path, content in outputs.items():
    (out / path).write_text(content, encoding="utf-8")
'''

A_PY = "def alpha():\n    return 1\n\n\ndef helper():\n    return 'a'\n"
B_PY = "def main():\n    print(alpha())\n"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


@pytest.fixture
def env(tmp_path: Path, make_repo, make_hook_repo, write_config):
    source = make_hook_repo(make_repo(tmp_path / "source"))
    (source / "src").mkdir()
    (source / "src" / "a.py").write_text(A_PY, encoding="utf-8")
    (source / "src" / "b.py").write_text(B_PY, encoding="utf-8")
    python = json.dumps(sys.executable)
    script = BUILD_SCRIPT.replace("BUILD", json.dumps(f"{python} build.py")).replace(
        "CHECK", json.dumps(f"{python} build.py --check")
    )
    (source / "build.py").write_text(script, encoding="utf-8")
    subprocess.run([sys.executable, "build.py"], cwd=source, check=True)
    _git(source, "init", "-q")
    _git(source, "add", "-A")
    _git(source, "commit", "-qm", "init")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    assert _run(project, config, "install", "--agent", "claude,kilo", "nested_rules") == 0
    return source, project, config


def _run(project: Path, config: Path, *argv: str) -> int:
    return main(["hooks", *argv[:1], "--config", str(config), *argv[1:]], cwd=project)


def _manifest(project: Path) -> dict:
    return json.loads((project / ".skill-tools" / "manifest.json").read_text(encoding="utf-8"))


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _generated(source: Path, agent: str = "claude") -> str:
    return (source / "hooks" / "generated" / agent / "nested_rules.py").read_text(encoding="utf-8")


def test_writes_back_to_the_module_and_rebuilds(env, capsys) -> None:
    source, project, config = env
    installed = project / ".claude" / "hooks" / "nested_rules.py"
    _edit(installed, "return 'a'", "return 'b'")
    _edit(installed, "print(alpha())", "print(alpha(), helper())")
    capsys.readouterr()

    assert _run(project, config, "upstream") == 0

    captured = capsys.readouterr()
    assert "write\tnested_rules\tclaude\t.claude/hooks/nested_rules.py" in captured.out
    assert "edit\tsrc/a.py: line 6" in captured.out
    assert "edit\tsrc/b.py: line 2" in captured.out
    assert "match the installed ones" in captured.err
    assert "hooks update" in captured.err
    assert (source / "src" / "a.py").read_text(encoding="utf-8").endswith("return 'b'\n")
    assert "print(alpha(), helper())" in (source / "src" / "b.py").read_text(encoding="utf-8")
    assert _generated(source) == installed.read_text(encoding="utf-8")
    assert _generated(source, "kilo") == installed.read_text(encoding="utf-8")
    entry = next(e for e in _manifest(project)["hooks"] if e["agent"] == "claude")
    import hashlib

    assert entry["files"]["nested_rules.py"] == hashlib.sha256(installed.read_bytes()).hexdigest()
    # The other agent's copy is now behind the source and updates without drift.
    assert _run(project, config, "update") == 0
    assert "update\tnested_rules\tkilo" in capsys.readouterr().out
    assert (project / ".kilo" / "plugin" / "nested_rules.py").read_bytes() == installed.read_bytes()


def test_inserted_lines_go_into_the_module(env, capsys) -> None:
    source, project, config = env
    installed = project / ".claude" / "hooks" / "nested_rules.py"
    _edit(installed, "    return 1\n", "    value = 1\n    return value\n")

    assert _run(project, config, "upstream") == 0

    assert "value = 1\n    return value\n" in (source / "src" / "a.py").read_text(encoding="utf-8")
    assert _generated(source) == installed.read_text(encoding="utf-8")


def test_dry_run_writes_nothing(env, capsys) -> None:
    source, project, config = env
    _edit(project / ".claude" / "hooks" / "nested_rules.py", "return 1", "return 2")
    before = _manifest(project)

    assert _run(project, config, "upstream", "--dry-run") == 0

    out = capsys.readouterr().out
    assert "would write\tnested_rules\tclaude" in out
    assert "would edit\tsrc/a.py: line 2" in out
    assert (source / "src" / "a.py").read_text(encoding="utf-8") == A_PY
    assert _manifest(project) == before


def test_builder_lines_cannot_be_written_back(env, capsys) -> None:
    source, project, config = env
    _edit(project / ".claude" / "hooks" / "nested_rules.py", "# built\n", "# changed\n")

    assert _run(project, config, "upstream") == 4

    err = capsys.readouterr().err
    assert "unmapped: nested_rules (claude): nested_rules.py: generated line 1" in err
    assert "--patch" in err
    assert _git(source, "status", "--porcelain") == ""


def test_rebuild_mismatch_restores_the_sources(env, capsys) -> None:
    source, project, config = env
    # The builder strips trailing whitespace, so this edit cannot survive a rebuild.
    _edit(project / ".claude" / "hooks" / "nested_rules.py", "return 1\n", "return 1   \n")

    assert _run(project, config, "upstream") == 4

    err = capsys.readouterr().err
    assert "does not match the installed one" in err
    assert "restored" in err
    assert _git(source, "status", "--porcelain") == ""


def test_conflict_when_the_source_was_rebuilt_since_install(env, capsys) -> None:
    source, project, config = env
    _edit(source / "src" / "b.py", "print(alpha())", "print(alpha() + 1)")
    subprocess.run([sys.executable, "build.py"], cwd=source, check=True)
    _git(source, "commit", "-qam", "change")
    _edit(project / ".claude" / "hooks" / "nested_rules.py", "return 'a'", "return 'z'")

    assert _run(project, config, "upstream") == 4

    assert "conflict: nested_rules (claude): nested_rules.py" in capsys.readouterr().err
    assert "return 'a'" in (source / "src" / "a.py").read_text(encoding="utf-8")

    assert _run(project, config, "upstream", "--force") == 0
    text = (source / "src" / "a.py").read_text(encoding="utf-8")
    assert "return 'z'" in text
    # --force carries the installed file as a whole: the newer source change is undone.
    assert "print(alpha())" in (source / "src" / "b.py").read_text(encoding="utf-8")


def test_uncommitted_generated_files_stop_the_rebuild(env, capsys) -> None:
    source, project, config = env
    (source / "hooks" / "generated" / "claude" / "repo_only.py").write_text(
        "# someone else's work\n", encoding="utf-8"
    )
    _edit(project / ".claude" / "hooks" / "nested_rules.py", "return 1", "return 2")

    assert _run(project, config, "upstream") == 4

    assert "uncommitted changes" in capsys.readouterr().err
    assert (source / "src" / "a.py").read_text(encoding="utf-8") == A_PY


def test_edited_registration_is_skipped_with_a_note(env, capsys) -> None:
    _, project, config = env
    settings = project / ".claude" / "settings.json"
    data = json.loads(settings.read_text(encoding="utf-8"))
    data["hooks"]["CwdChanged"][0]["hooks"][0]["timeout"] = 99
    settings.write_text(json.dumps(data), encoding="utf-8")

    assert _run(project, config, "upstream") == 0

    captured = capsys.readouterr()
    assert "registration edited: .claude/settings.json CwdChanged" in captured.err
    assert "hook.yaml" in captured.err
    assert "(no changed hook files)" in captured.out


def _registration_skip(event: str) -> str:
    return (
        "skip: nested_rules (claude): registration edited: "
        f".claude/settings.json {event}; registrations are not written "
        "back: change scenarios/nested_rules/hook.yaml in the source instead"
    )


def _skip_lines(err: str) -> list[str]:
    return [line for line in err.splitlines() if line.startswith("skip:")]


def test_untouched_registrations_print_no_note(env, capsys) -> None:
    _, project, config = env
    capsys.readouterr()

    assert _run(project, config, "upstream") == 0

    captured = capsys.readouterr()
    assert _skip_lines(captured.err) == []
    assert "(no changed hook files)" in captured.out


@pytest.mark.parametrize(
    "content",
    [
        None,  # the file was deleted
        b"",
        b"{ // JSONC\n}",
        b"[]",
        b"\xff\xfe\x00",
        b'{"hooks": []}',
        b'{"hooks": {"PreToolUse": {}, "CwdChanged": {}}}',
        # An integer too long to convert: a plain ValueError from the JSON parser.
        b'{"n": ' + b"1" * 5000 + b"}",
    ],
)
def test_unusable_registration_file_is_noted_per_registration(env, capsys, content) -> None:
    _, project, config = env
    settings = project / ".claude" / "settings.json"
    if content is None:
        settings.unlink()
    else:
        settings.write_bytes(content)
    capsys.readouterr()

    assert _run(project, config, "upstream") == 0

    captured = capsys.readouterr()
    assert _skip_lines(captured.err) == [
        _registration_skip("PreToolUse"),
        _registration_skip("CwdChanged"),
    ]
    assert "(no changed hook files)" in captured.out
    if content is None:
        assert not settings.exists()
    else:
        assert settings.read_bytes() == content


def test_unreadable_registration_file_is_noted(env, capsys, monkeypatch) -> None:
    _, project, config = env
    read_bytes = Path.read_bytes

    def deny_settings(path: Path) -> bytes:
        if path.name == "settings.json":
            raise PermissionError("denied")
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", deny_settings)
    capsys.readouterr()

    assert _run(project, config, "upstream") == 0

    assert _skip_lines(capsys.readouterr().err) == [
        _registration_skip("PreToolUse"),
        _registration_skip("CwdChanged"),
    ]


def test_each_registration_record_is_checked_against_the_file_anew(env, capsys) -> None:
    _, project, config = env
    manifest_file = project / ".skill-tools" / "manifest.json"
    data = _manifest(project)
    entry = next(e for e in data["hooks"] if e["agent"] == "claude")
    # Two records, one entry in the file: both are found, since nothing is consumed.
    entry["registrations"].append(dict(entry["registrations"][0]))
    manifest_file.write_text(json.dumps(data), encoding="utf-8")
    capsys.readouterr()

    assert _run(project, config, "upstream") == 0

    assert _skip_lines(capsys.readouterr().err) == []


def test_already_equal_file_is_only_recorded(env, capsys) -> None:
    source, project, config = env
    _edit(source / "src" / "a.py", "return 1", "return 3")
    subprocess.run([sys.executable, "build.py"], cwd=source, check=True)
    installed = project / ".claude" / "hooks" / "nested_rules.py"
    installed.write_text(_generated(source), encoding="utf-8")

    assert _run(project, config, "upstream", "nested_rules", "--agent", "claude") == 0

    assert "same\tnested_rules\tclaude" in capsys.readouterr().out
    entry = next(e for e in _manifest(project)["hooks"] if e["agent"] == "claude")
    import hashlib

    assert entry["files"]["nested_rules.py"] == hashlib.sha256(installed.read_bytes()).hexdigest()


def test_patch_maps_paths_to_the_modules(env, capsys) -> None:
    source, project, config = env
    installed = project / ".claude" / "hooks" / "nested_rules.py"
    _edit(installed, "return 'a'", "return 'b'")
    _edit(installed, "# --\n", "# separator\n")
    capsys.readouterr()

    assert _run(project, config, "upstream", "--patch") == 0

    captured = capsys.readouterr()
    patch = captured.out
    assert "diff --git a/src/a.py b/src/a.py" in patch
    assert "+    return 'b'" in patch
    assert "# skill-tools: not mapped to a source file" in patch
    assert "diff --git a/hooks/generated/claude/nested_rules.py" in patch
    assert "unmapped: nested_rules (claude)" in captured.err
    assert (source / "src" / "a.py").read_text(encoding="utf-8") == A_PY
    patch_file = project / "hook.patch"
    # Bytes, not text: text mode would turn the patch's own CRLF into CR CR LF on Windows.
    patch_file.write_bytes(patch.encode("utf-8"))
    _git(source, "apply", "--check", str(patch_file))

    saved = project / "saved.patch"
    assert _run(project, config, "upstream", "--patch", str(saved)) == 0
    assert saved.read_bytes() == patch_file.read_bytes()
    _git(source, "apply", "--check", str(saved))


def test_patch_refuses_force(env, capsys) -> None:
    _, project, config = env

    assert _run(project, config, "upstream", "--force", "--patch") == 2


def test_github_source_needs_patch(env, tmp_path, capsys) -> None:
    _, project, config = env
    config.write_text(
        "source:\n  type: github\n  owner: o\n  repository: r\n  ref: main\n"
        f"index:\n  path: {(tmp_path / 'i.json').as_posix()}\n",
        encoding="utf-8",
    )

    assert _run(project, config, "upstream") == 3
    assert "--patch" in capsys.readouterr().err


# -- mapping units ------------------------------------------------------------


def _file_map() -> FileMap:
    return FileMap(
        PurePosixPath("g.py"),
        (
            Segment(1, 1, "build", PurePosixPath("build.py")),
            Segment(2, 4, "inlined", PurePosixPath("m.py"), 11, 13),
        ),
    )


def test_map_change_finds_drifted_lines() -> None:
    generated = lines("# b\nx = 1\ny = 2\nz = 3\n")
    installed = lines("# b\nx = 1\ny = 20\nz = 3\n")
    # Two extra lines at the top of the module since the build: found nearby.
    module = lines("\n" * 12 + "x = 1\ny = 2\nz = 3\n")

    change = map_change(generated, installed, _file_map(), lambda path: module)

    assert change.unmapped == []
    assert change.edits == [SourceEdit(PurePosixPath("m.py"), 13, ("y = 2\n",), ("y = 20\n",))]


def test_map_change_insert_after_builder_line_uses_the_next_segment() -> None:
    generated = lines("# b\nx = 1\ny = 2\nz = 3\n")
    installed = lines("# b\nnew\nx = 1\ny = 2\nz = 3\n")
    module = lines("\n" * 10 + "x = 1\ny = 2\nz = 3\n")

    change = map_change(generated, installed, _file_map(), lambda path: module)

    assert change.edits == [SourceEdit(PurePosixPath("m.py"), 10, (), ("new\n",))]


def test_combine_edits_dedupes_and_rejects_conflicts() -> None:
    first = SourceEdit(PurePosixPath("m.py"), 3, ("a\n",), ("b\n",))
    assert combine_edits([first, first]) == {PurePosixPath("m.py"): [first]}
    other = SourceEdit(PurePosixPath("m.py"), 3, ("a\n",), ("c\n",))
    with pytest.raises(InstallError):
        combine_edits([first, other])
