"""Feedback frontmatter (versions, title), `fb list`, and `fb resolve`."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from skill_tools.cli import _redact_feedback_text, _redacted_stdout, build_parser, main
from skill_tools.feedback import versions
from skill_tools.feedback.records import split_frontmatter
from skill_tools.install.manifest import MANIFEST_RELATIVE_PATH

FIXED_NOW = datetime(2026, 9, 13, 12, 34, 56, tzinfo=timezone.utc)


class _FrozenDateTime:
    @classmethod
    def now(cls, tz=None):
        return FIXED_NOW


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_repo, write_config):
    source = make_repo(tmp_path / "source")
    alpha = source / "plugins" / "one" / "skills" / "alpha" / "SKILL.md"
    alpha.write_text(
        "---\nname: alpha\ndescription: alpha skill\nmeta:\n  version: 1.2.0\n---\n\n# alpha\n",
        encoding="utf-8",
    )
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    fb_dir = tmp_path / "fb"
    monkeypatch.setenv("SKILL_TOOLS_FB_DIR", str(fb_dir))
    monkeypatch.setattr("skill_tools.feedback.datetime", _FrozenDateTime)
    project = tmp_path / "project"
    project.mkdir()
    return {"source": source, "config": config, "fb": fb_dir, "project": project}


def _frontmatter(path: Path) -> tuple[dict, str]:
    data, body = split_frontmatter(path.read_text(encoding="utf-8"), path)
    assert data is not None
    return data, body


def _save(env, capsys, *args: str) -> Path:
    code = main(["feedback", "add", "--config", str(env["config"]), *args], cwd=env["project"])
    assert code == 0
    return Path(capsys.readouterr().out.strip())


def _write_manifest(state_dir: Path, entries: list[dict]) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "manifest.json").write_text(
        json.dumps({"schemaVersion": 4, "entries": entries, "hooks": []}), encoding="utf-8"
    )


def _entry(version: str | None) -> dict:
    entry = {
        "canonicalId": "plugins/one/skills/alpha/SKILL.md",
        "bundleName": "alpha",
        "target": "claude-code",
        "destination": ".claude/skills",
        "installPath": ".claude/skills/alpha",
        "source": {"type": "local", "path": "src"},
        "files": {"SKILL.md": "0" * 64},
    }
    if version is not None:
        entry["version"] = version
    return entry


# --- saving -----------------------------------------------------------------


def test_skill_feedback_records_source_and_installed_versions(env, capsys) -> None:
    _write_manifest(env["project"] / MANIFEST_RELATIVE_PATH.parent, [_entry("1.1.0")])

    saved = _save(env, capsys, "alpha", "--text", "\n## Broken sort\nmore\n")

    data, body = _frontmatter(saved)
    assert body == "\n## Broken sort\nmore\n"
    assert data["status"] == "open"
    assert data["kind"] == "skill"
    assert data["target"] == "plugins/one/skills/alpha/SKILL.md"
    assert data["version"] == "1.2.0"
    assert data["installed_version"] == "1.1.0"
    assert data["cli_version"] == versions.cli_version()
    assert data["created"] == "2026-09-13T12:34:56Z"
    assert data["title"] == "Broken sort"
    assert len(data["id"]) == 36


def test_installed_version_falls_back_to_global_and_joins_duplicates(
    env, capsys, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    global_state = tmp_path / "global-state"
    monkeypatch.setattr("skill_tools.install.scope.global_state_dir", lambda: global_state)
    second = _entry("1.0.0")
    second["target"] = "cursor"
    second["destination"] = ".cursor/skills"
    second["installPath"] = ".cursor/skills/alpha"
    _write_manifest(
        global_state,
        [
            _entry("0.9.0"),
            second,
            dict(
                second,
                target="kilo",
                destination=".kilo/skills",
                installPath=".kilo/skills/alpha",
            ),
        ],
    )

    saved = _save(env, capsys, "alpha", "--text", "body", "--title", "  Custom  ")

    data, _body = _frontmatter(saved)
    assert data["installed_version"] == "0.9.0, 1.0.0"
    assert data["title"] == "Custom"


def test_unmanaged_skill_and_broken_manifest_give_null(env, capsys) -> None:
    state = env["project"] / MANIFEST_RELATIVE_PATH.parent
    state.mkdir(parents=True)
    (state / "manifest.json").write_text("{broken", encoding="utf-8")

    saved = _save(env, capsys, "alpha", "--text", "body")

    data, _body = _frontmatter(saved)
    assert data["installed_version"] is None
    assert data["version"] == "1.2.0"


def test_tool_feedback_runs_the_script_version(
    env, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    pyproject = env["source"] / "tools" / "alpha-tool" / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "alpha-tool"\nversion = "0.3.0"\n'
        '[project.scripts]\nalpha = "alpha:main"\n',
        encoding="utf-8",
    )
    called: list[str] = []

    def fake(command: str, *, timeout: float = 5.0) -> str | None:
        called.append(command)
        return "0.2.9"

    monkeypatch.setattr(versions, "command_version", fake)

    saved = _save(env, capsys, "alpha-tool", "--text", "tool body")

    data, _body = _frontmatter(saved)
    assert called == ["alpha"]
    assert data["kind"] == "tool"
    assert data["version"] == "0.3.0"
    assert data["installed_version"] == "0.2.9"


def test_command_version_parses_output_and_survives_failures(tmp_path: Path) -> None:
    script = tmp_path / "fake-tool"
    script.write_text(f"#!{sys.executable}\nprint('fake-tool 1.4.2')\n", encoding="utf-8")
    script.chmod(0o755)
    broken = tmp_path / "broken-tool"
    broken.write_text(f"#!{sys.executable}\nraise SystemExit(3)\n", encoding="utf-8")
    broken.chmod(0o755)
    path = os.environ.get("PATH", "")
    os.environ["PATH"] = f"{tmp_path}{os.pathsep}{path}"
    try:
        if os.name == "nt":
            pytest.skip("shebang scripts do not run on Windows")
        assert versions.command_version("fake-tool") == "1.4.2"
        assert versions.command_version("broken-tool") is None
        assert versions.command_version("no-such-command-xyz") is None
    finally:
        os.environ["PATH"] = path


def test_hook_feedback_lists_without_versions_and_resolves(env, capsys, make_hook_repo) -> None:
    make_hook_repo(env["source"])
    config = ["--config", str(env["config"])]

    saved = _save(env, capsys, "nested_rules", "--text", "hook")

    data, _body = _frontmatter(saved)
    assert data["kind"] == "hook"
    assert data["target"] == "nested_rules"
    assert data["version"] is None
    assert data["installed_version"] is None

    listing = ["feedback", "list", "--kind", "hook", "--json", *config]
    assert main(listing, cwd=env["project"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [row["path"] for row in rows] == [str(saved)]
    assert rows[0]["kind"] == "hook"
    assert rows[0]["current_version"] is None

    resolve = ["feedback", "resolve", str(saved), "--as", "fixed", "--fixed-in", "8f47707"]
    assert main([*resolve, *config], cwd=env["project"]) == 0
    data, _body = _frontmatter(saved)
    assert data["status"] == "resolved"
    assert data["fixed_in"] == "8f47707"
    capsys.readouterr()
    assert main(listing, cwd=env["project"]) == 0
    assert json.loads(capsys.readouterr().out) == []


# --- fb list ----------------------------------------------------------------


def _legacy(fb_dir: Path, name: str, body: str, kind_dir: str = "skills") -> Path:
    path = fb_dir / kind_dir / "alpha" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def test_list_shows_open_newest_first_with_current_version(env, capsys) -> None:
    new = _save(env, capsys, "alpha", "--text", "new one")
    old = _legacy(env["fb"], "20250101-000000-fb.md", "---\nnot ours: 1\n---\nold one\n")

    assert (
        main(["feedback", "list", "--config", str(env["config"]), "--json"], cwd=env["project"])
        == 0
    )
    rows = json.loads(capsys.readouterr().out)

    assert [row["path"] for row in rows] == [str(new), str(old)]
    assert rows[0]["version"] == "1.2.0"
    assert rows[0]["current_version"] == "1.2.0"
    assert rows[1]["legacy"] is True
    assert rows[1]["created"] == "2025-01-01T00:00:00Z"
    assert rows[1]["title"] == "not ours: 1"
    assert rows[1]["current_version"] == "1.2.0"
    assert rows[1]["version"] is None


def test_list_marks_changed_versions_and_filters(env, capsys) -> None:
    saved = _save(env, capsys, "alpha", "--text", "body")
    skill = env["source"] / "plugins" / "one" / "skills" / "alpha" / "SKILL.md"
    skill.write_text(skill.read_text(encoding="utf-8").replace("1.2.0", "1.3.0"), encoding="utf-8")
    _legacy(env["fb"], "20250101-000000-fb.md", "old", kind_dir="tools")

    assert (
        main(
            ["feedback", "list", "alpha", "--kind", "skill", "--config", str(env["config"])],
            cwd=env["project"],
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "1.3.0 *" in out
    assert str(saved) in out
    assert "tools" not in out.split("\n", 1)[1]

    assert (
        main(
            ["feedback", "list", "--since", "2026-09-14", "--config", str(env["config"])],
            cwd=env["project"],
        )
        == 0
    )
    assert capsys.readouterr().out.strip() == "(no feedback)"
    assert (
        main(
            ["feedback", "list", "--since", "bad", "--config", str(env["config"])],
            cwd=env["project"],
        )
        == 2
    )


def test_list_warns_on_broken_frontmatter_and_keeps_going(env, capsys) -> None:
    _legacy(env["fb"], "20250101-000000-fb.md", "---\nid: [unclosed\n---\nbody\n")

    assert (
        main(["feedback", "list", "--json", "--config", str(env["config"])], cwd=env["project"])
        == 0
    )
    captured = capsys.readouterr()
    assert "broken feedback frontmatter" in captured.err
    assert json.loads(captured.out)[0]["legacy"] is True


def test_list_without_a_readable_source_leaves_current_blank(
    env, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    _save(env, capsys, "alpha", "--text", "body")

    def broken(_config):
        from skill_tools.models import SourceError

        raise SourceError("offline")

    monkeypatch.setattr("skill_tools.cli.feedback_cmd.create_source", broken)
    assert (
        main(["feedback", "list", "--json", "--config", str(env["config"])], cwd=env["project"])
        == 0
    )
    captured = capsys.readouterr()
    assert "offline" in captured.err
    assert json.loads(captured.out)[0]["current_version"] is None


# --- fb resolve -------------------------------------------------------------


def test_resolve_writes_status_and_keeps_body(env, capsys) -> None:
    saved = _save(env, capsys, "alpha", "--text", "keep\nme\n")

    code = main(
        [
            "feedback",
            "resolve",
            str(saved),
            "--as",
            "fixed",
            "--fixed-in",
            "1.3.0",
            "--note",
            "sorted",
            "--config",
            str(env["config"]),
        ],
        cwd=env["project"],
    )

    assert code == 0
    data, body = _frontmatter(saved)
    assert body == "keep\nme\n"
    assert data["status"] == "resolved"
    assert data["resolution"] == "fixed"
    assert data["fixed_in"] == "1.3.0"
    assert data["note"] == "sorted"
    assert data["resolved_at"].endswith("Z")
    capsys.readouterr()
    assert (
        main(["feedback", "list", "--json", "--config", str(env["config"])], cwd=env["project"])
        == 0
    )
    assert json.loads(capsys.readouterr().out) == []
    assert (
        main(
            ["feedback", "list", "--all", "--json", "--config", str(env["config"])],
            cwd=env["project"],
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)[0]["resolution"] == "fixed"


def test_resolve_legacy_adds_frontmatter(env, capsys) -> None:
    body = "---\nnot ours\n---\nold body\n"
    path = _legacy(env["fb"], "20250101-000000-2-fb.md", body)

    code = main(
        ["feedback", "resolve", str(path), "--as", "wontfix", "--config", str(env["config"])],
        cwd=env["project"],
    )

    assert code == 0
    data, saved_body = _frontmatter(path)
    assert saved_body == body
    assert data["version"] is None
    assert data["kind"] == "skill"
    assert data["target"] == "alpha"
    assert data["created"] == "2025-01-01T00:00:00Z"
    assert data["resolution"] == "wontfix"
    assert data["fixed_in"] is None


def test_resolve_refuses_bad_input(env, capsys, tmp_path: Path) -> None:
    saved = _save(env, capsys, "alpha", "--text", "body")
    before = saved.read_bytes()
    config = ["--config", str(env["config"])]

    assert (
        main(["feedback", "resolve", str(saved), "--as", "fixed", *config], cwd=env["project"]) == 2
    )
    outside = tmp_path / "20250101-000000-fb.md"
    outside.write_text("x", encoding="utf-8")
    assert (
        main(["feedback", "resolve", str(outside), "--as", "invalid", *config], cwd=env["project"])
        == 2
    )
    if os.name != "nt":
        link = saved.with_name("20250101-000000-fb.md")
        link.symlink_to(saved)
        assert (
            main(["feedback", "resolve", str(link), "--as", "invalid", *config], cwd=env["project"])
            == 2
        )
    assert saved.read_bytes() == before


# --- parser plumbing --------------------------------------------------------


def test_top_level_fb_flag_is_gone(tmp_path, capsys) -> None:
    assert main(["--fb", "alpha", "--text", "x"], cwd=tmp_path) == 2
    assert "--fb" not in capsys.readouterr().out
    assert "feedback" in build_parser().format_help()


def test_run_log_redaction() -> None:
    assert _redact_feedback_text(
        ["feedback", "add", "a", "--title", "t", "--text", "b", "--kind=skill"]
    ) == [
        "feedback",
        "add",
        "a",
        "--title",
        "[feedback text redacted]",
        "--text",
        "[feedback text redacted]",
        "--kind=skill",
    ]
    assert _redact_feedback_text(["feedback", "resolve", "p", "--note=n", "--as", "fixed"]) == [
        "feedback",
        "resolve",
        "p",
        "--note=[feedback text redacted]",
        "--as",
        "fixed",
    ]
    assert _redact_feedback_text(["index", "search", "--title", "kept"]) == [
        "index",
        "search",
        "--title",
        "kept",
    ]
    assert (
        _redacted_stdout(["feedback", "list"], "title here\n")
        == "[feedback list output redacted]\n"
    )
    assert _redacted_stdout(["feedback", "resolve"], "/p\n") == "/p\n"
    assert _redacted_stdout(["index", "search"], "snippet\n") == "[search output redacted]\n"
    assert _redacted_stdout(["index", "build"], "built\n") == "built\n"


def test_frontmatter_round_trips_through_yaml(env, capsys) -> None:
    saved = _save(env, capsys, "alpha", "--text", "x", "--title", "1.0")
    text = saved.read_text(encoding="utf-8")
    block = text.split("---\n")[1]
    assert yaml.safe_load(block)["title"] == "1.0"


# --- templates --------------------------------------------------------------


def test_template_feedback_records_and_compares_versions(
    template_project, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = template_project
    root = project.tmp_path / "fb"
    monkeypatch.setenv("SKILL_TOOLS_FB_DIR", str(root))
    assert project.templates("install", "plans")[0] == 0
    project.release("plans", "1.1.0")
    assert project.templates("install", "plans", "--to", "other")[0] == 0

    code, out, _ = project.run("feedback", "add", "plans", "--text", "unclear")
    assert code == 0
    saved = Path(out.strip())
    assert saved.parent == (root / "templates" / "plans").resolve()
    data, _ = _frontmatter(saved)
    assert (data["kind"], data["target"], data["version"]) == ("template", "plans", "1.1.0")
    assert set(data["installed_version"].split(", ")) == {"1.0.0", "1.1.0"}

    project.release("plans", "1.2.0")
    _, out, _ = project.run("feedback", "list", "--kind", "template", "--json")
    (row,) = json.loads(out)
    assert (row["version"], row["current_version"]) == ("1.1.0", "1.2.0")
    argv = ["feedback", "resolve", str(saved), "--as", "fixed", "--fixed-in", "1.2.0"]
    assert project.run(*argv)[0] == 0
    assert _frontmatter(saved)[0]["fixed_in"] == "1.2.0"


def test_feedback_on_a_template_that_is_not_installed(template_project, monkeypatch) -> None:
    project = template_project
    monkeypatch.setenv("SKILL_TOOLS_FB_DIR", str(project.tmp_path / "fb"))
    argv = ["feedback", "add", "threads", "--kind", "template", "--text", "x"]
    code, out, _ = project.run(*argv)
    assert code == 0
    data, _ = _frontmatter(Path(out.strip()))
    assert (data["version"], data["installed_version"]) == ("1.0.0", None)
    assert project.run("feedback", "add", "nothing", "--kind", "template", "--text", "x")[0] == 2


# --- the repository feedback was written in ---------------------------------


def _repository(path: Path, origin: str) -> Path:
    path.mkdir()
    for arguments in (["init"], ["remote", "add", "origin", origin]):
        subprocess.run(["git", "-C", str(path), *arguments], check=True, capture_output=True)
    return path


@pytest.fixture
def two_repositories(env, tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch):
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)
    one = _repository(tmp_path / "one", "https://token@github.com/Owner/One.git")
    two = _repository(tmp_path / "two", "git@github.com:owner/two.git")
    config = ["--config", str(env["config"])]
    for cwd in (one, two, env["project"]):
        text = f"from {cwd.name}"
        assert main(["feedback", "add", "alpha", *config, "--text", text], cwd=cwd) == 0
    capsys.readouterr()

    def titles(cwd: Path, *args: str) -> tuple[set[str], str]:
        assert main(["feedback", "list", *config, "--json", *args], cwd=cwd) == 0
        out, err = capsys.readouterr()
        return {item["title"] for item in json.loads(out)}, err

    return one, two, titles


def test_feedback_records_the_repository_it_was_written_in(env, two_repositories) -> None:
    files = sorted(env["fb"].rglob("*-fb.md"))
    assert {_frontmatter(path)[0]["from"] for path in files} == {"owner/one", "owner/two", None}
    assert all("token" not in path.read_text(encoding="utf-8") for path in files)


def test_from_keeps_the_feedback_of_one_repository(env, two_repositories) -> None:
    one, two, titles = two_repositories
    everything, err = titles(one)
    assert everything == {"from one", "from two", "from project"}
    assert "without a recorded repository" not in err
    for cwd, value, expected in (
        (one, ".", {"from one"}),
        (two, ".", {"from two"}),
        (one, "Owner/Two", {"from two"}),
        (one, "owner/none", set()),
    ):
        found, err = titles(cwd, "--from", value)
        assert found == expected
        assert "note: 1 more without a recorded repository" in err
    # What the other filters leave out is not counted.
    assert titles(one, "--from", ".", "--kind", "tool") == (set(), err.partition("note:")[0])


@pytest.mark.parametrize(
    ("value", "message"), [(".", "no git remote named origin"), ("../up", "repo_id must look like")]
)
def test_from_without_a_usable_repository_lists_nothing(env, capsys, value, message) -> None:
    _save(env, capsys, "alpha", "--text", "body")
    argv = ["feedback", "list", "--config", str(env["config"]), "--from", value]
    assert main(argv, cwd=env["project"]) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert message in err


def test_the_table_shows_the_repository_and_the_fixing_version(
    env, two_repositories, capsys
) -> None:
    one, _two, _titles = two_repositories
    config = ["--config", str(env["config"])]
    path = next(p for p in env["fb"].rglob("*-fb.md") if "owner/one" in p.read_text("utf-8"))
    resolve = ["feedback", "resolve", str(path), *config, "--as", "fixed", "--fixed-in", "1.3.0"]
    assert main(resolve, cwd=one) == 0
    capsys.readouterr()
    assert main(["feedback", "list", *config, "--from", ".", "--all"], cwd=one) == 0
    header, row = capsys.readouterr().out.splitlines()
    assert header.split()[-3:] == ["from", "title", "path"]
    assert "resolved:fixed (1.3.0)  owner/one  from one" in row
