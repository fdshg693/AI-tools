"""Top-level `skill-tools --fb` saves one file per feedback item."""

from __future__ import annotations

import io
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from skill_tools.cli import main
from skill_tools.feedback.records import split_frontmatter

FIXED_NOW = datetime(2026, 9, 13, 12, 34, 56, tzinfo=timezone.utc)


class _FrozenDateTime:
    @classmethod
    def now(cls, tz=None):
        return FIXED_NOW


def _freeze_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("skill_tools.feedback.datetime", _FrozenDateTime)


def _prepare(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_repo, write_config
) -> tuple[Path, Path, Path]:
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    fb_dir = tmp_path / "fb"
    monkeypatch.setenv("SKILL_TOOLS_FB_DIR", str(fb_dir))
    _freeze_now(monkeypatch)
    return source, config, fb_dir


def _body(path: Path) -> str:
    """The body below the frontmatter; it must be saved exactly as given."""

    frontmatter, body = split_frontmatter(path.read_text(encoding="utf-8"), path)
    assert frontmatter is not None
    return body


def _saved(fb_dir: Path) -> Path:
    files = list(fb_dir.rglob("*-fb.md"))
    assert len(files) == 1
    return files[0]


def test_skill_name_saves_body_after_frontmatter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, make_repo, write_config
) -> None:
    _source, config, fb_dir = _prepare(tmp_path, monkeypatch, make_repo, write_config)
    body = "  leading\nstill here\n"

    code = main(
        ["feedback", "add", "--config", str(config), "alpha", "--text", body],
        cwd=tmp_path,
    )

    assert code == 0
    saved = Path(capsys.readouterr().out.strip())
    assert saved == (fb_dir / "skills" / "alpha" / "20260913-123456-fb.md").resolve()
    assert _body(saved) == body


def test_tool_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, make_repo, write_config
) -> None:
    source, config, fb_dir = _prepare(tmp_path, monkeypatch, make_repo, write_config)

    assert (
        main(
            ["feedback", "add", "--config", str(config), "tools/alpha-tool", "--text", "tool body"],
            cwd=tmp_path,
        )
        == 0
    )
    tool_path = Path(capsys.readouterr().out.strip())
    assert tool_path.parent == fb_dir / "tools" / "alpha-tool"
    assert _body(tool_path) == "tool body"
    assert source.is_dir()


def test_fb_kind_selects_one_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, make_repo, write_config
) -> None:
    source, config, fb_dir = _prepare(tmp_path, monkeypatch, make_repo, write_config)
    _add_tool_named_alpha(source)

    code = main(
        [
            "feedback",
            "add",
            "--config",
            str(config),
            "plugins/one/skills/alpha/SKILL.md",
            "--kind",
            "skill",
            "--text",
            "by id",
        ],
        cwd=tmp_path,
    )

    assert code == 0
    saved = Path(capsys.readouterr().out.strip())
    assert saved.parent == fb_dir / "skills" / "alpha"
    assert _body(saved) == "by id"


def test_ambiguous_skill_and_tool_does_not_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, make_repo, write_config
) -> None:
    source, config, fb_dir = _prepare(tmp_path, monkeypatch, make_repo, write_config)
    _add_tool_named_alpha(source)

    code = main(
        ["feedback", "add", "--config", str(config), "alpha", "--text", "nope"],
        cwd=tmp_path,
    )

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "skill: plugins/one/skills/alpha/SKILL.md" in captured.err
    assert "tool: alpha" in captured.err
    assert "--kind" in captured.err
    assert not fb_dir.exists()


def test_unknown_name_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, make_repo, write_config
) -> None:
    _source, config, fb_dir = _prepare(tmp_path, monkeypatch, make_repo, write_config)

    code = main(
        ["feedback", "add", "--config", str(config), "missing-name", "--text", "nope"],
        cwd=tmp_path,
    )

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert (
        "Check names with `skill-tools skills list`, `skill-tools tools list`, "
        "`skill-tools hooks list --all`, or `skill-tools templates list`."
    ) in captured.err
    assert not fb_dir.exists()


def test_stdin_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, make_repo, write_config
) -> None:
    _source, config, fb_dir = _prepare(tmp_path, monkeypatch, make_repo, write_config)
    stdin = io.StringIO("from stdin\n")
    monkeypatch.setattr(stdin, "isatty", lambda: False)
    monkeypatch.setattr(sys, "stdin", stdin)

    code = main(["feedback", "add", "--config", str(config), "alpha"], cwd=tmp_path)

    assert code == 0
    saved = Path(capsys.readouterr().out.strip())
    assert _body(saved) == "from stdin\n"
    assert saved.parent == fb_dir / "skills" / "alpha"


def test_empty_body_exits_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, make_repo, write_config
) -> None:
    _source, config, fb_dir = _prepare(tmp_path, monkeypatch, make_repo, write_config)

    assert (
        main(["feedback", "add", "--config", str(config), "alpha", "--text", ""], cwd=tmp_path) == 1
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "empty" in captured.err
    assert not fb_dir.exists()

    stdin = io.StringIO("")
    monkeypatch.setattr(stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys, "stdin", stdin)
    assert main(["feedback", "add", "--config", str(config), "alpha"], cwd=tmp_path) == 1
    assert not fb_dir.exists()


def test_same_second_collision_adds_suffix_without_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, make_repo, write_config
) -> None:
    _source, config, fb_dir = _prepare(tmp_path, monkeypatch, make_repo, write_config)

    assert (
        main(["feedback", "add", "--config", str(config), "alpha", "--text", "one"], cwd=tmp_path)
        == 0
    )
    first = Path(capsys.readouterr().out.strip())
    assert (
        main(["feedback", "add", "--config", str(config), "alpha", "--text", "two"], cwd=tmp_path)
        == 0
    )
    second = Path(capsys.readouterr().out.strip())

    assert first.name == "20260913-123456-fb.md"
    assert second.name == "20260913-123456-2-fb.md"
    assert _body(first) == "one"
    assert _body(second) == "two"


def test_fb_root_priority_is_env_then_config_then_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    _freeze_now(monkeypatch)
    default_root = tmp_path / "default-fb"
    monkeypatch.setattr("skill_tools.config.defaults.default_fb_path", lambda: default_root)

    config = tmp_path / "cfg.yaml"
    write_config(config, source, tmp_path / "index.json")
    config.write_text(
        config.read_text(encoding="utf-8") + "fb:\n  path: relative-fb\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("SKILL_TOOLS_FB_DIR", str(tmp_path / "from-env"))
    assert (
        main(["feedback", "add", "--config", str(config), "alpha", "--text", "env"], cwd=tmp_path)
        == 0
    )
    env_saved = Path(capsys.readouterr().out.strip())
    assert env_saved.parent == tmp_path / "from-env" / "skills" / "alpha"

    monkeypatch.delenv("SKILL_TOOLS_FB_DIR")
    assert (
        main(
            ["feedback", "add", "--config", str(config), "alpha", "--text", "configured"],
            cwd=tmp_path,
        )
        == 0
    )
    configured = Path(capsys.readouterr().out.strip())
    assert configured.parent == (tmp_path / "relative-fb" / "skills" / "alpha").resolve()

    bare = tmp_path / "bare.yaml"
    write_config(bare, source, tmp_path / "index.json")
    assert (
        main(["feedback", "add", "--config", str(bare), "alpha", "--text", "default"], cwd=tmp_path)
        == 0
    )
    default_saved = Path(capsys.readouterr().out.strip())
    assert default_saved.parent == default_root / "skills" / "alpha"


def test_unsafe_resolved_name_is_not_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, make_repo, write_config
) -> None:
    source, config, fb_dir = _prepare(tmp_path, monkeypatch, make_repo, write_config)
    escape = source / "plugins" / "one" / "skills" / "escape"
    escape.mkdir(parents=True)
    (escape / "SKILL.md").write_text(
        "---\nname: ../escape\ndescription: unsafe name\n---\n\n# escape\n",
        encoding="utf-8",
    )

    code = main(
        ["feedback", "add", "--config", str(config), "../escape", "--text", "nope"],
        cwd=tmp_path,
    )

    assert code == 2
    assert capsys.readouterr().out == ""
    assert not fb_dir.exists()
    assert not (tmp_path / "escape").exists()


def test_broken_hooks_file_still_saves_skill_feedback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, make_repo, write_config
) -> None:
    source, config, fb_dir = _prepare(tmp_path, monkeypatch, make_repo, write_config)
    (source / "registry" / "repo-hooks.yaml").write_text("catalog: [\n", encoding="utf-8")

    code = main(
        ["feedback", "add", "--config", str(config), "alpha", "--text", "still saved"],
        cwd=tmp_path,
    )

    assert code == 0
    saved = Path(capsys.readouterr().out.strip())
    assert saved.parent == fb_dir / "skills" / "alpha"
    assert _body(saved) == "still saved"


@pytest.mark.parametrize("extra", [[], ["--kind", "hook"]])
@pytest.mark.parametrize("hook_id", ["nested_rules", "repo_only"])
def test_hook_target_including_non_distributable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    make_repo,
    make_hook_repo,
    write_config,
    hook_id: str,
    extra: list[str],
) -> None:
    source, config, fb_dir = _prepare(tmp_path, monkeypatch, make_repo, write_config)
    make_hook_repo(source)

    code = main(
        ["feedback", "add", "--config", str(config), hook_id, *extra, "--text", "hook body"],
        cwd=tmp_path,
    )

    assert code == 0
    saved = Path(capsys.readouterr().out.strip())
    assert saved == (fb_dir / "hooks" / hook_id / "20260913-123456-fb.md").resolve()
    assert _body(saved) == "hook body"


def test_hook_sharing_a_tool_name_needs_kind(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    make_repo,
    make_hook_repo,
    write_config,
) -> None:
    source, config, fb_dir = _prepare(tmp_path, monkeypatch, make_repo, write_config)
    make_hook_repo(source)
    _add_tool(source, "nested_rules")
    command = ["feedback", "add", "--config", str(config), "nested_rules", "--text", "body"]

    assert main(command, cwd=tmp_path) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "tool: nested_rules" in captured.err
    assert "hook: nested_rules" in captured.err
    assert not fb_dir.exists()

    assert main([*command, "--kind", "hook"], cwd=tmp_path) == 0
    saved = Path(capsys.readouterr().out.strip())
    assert saved.parent == fb_dir / "hooks" / "nested_rules"
    frontmatter, _ = split_frontmatter(saved.read_text(encoding="utf-8"), saved)
    assert frontmatter is not None
    assert frontmatter["version"] is None  # not the version of the tool with the same name
    assert frontmatter["installed_version"] is None


def test_broken_hook_catalog_only_stops_kind_hook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, make_repo, write_config
) -> None:
    source, config, fb_dir = _prepare(tmp_path, monkeypatch, make_repo, write_config)
    (source / "registry" / "repo-hooks.yaml").write_text("catalog: [\n", encoding="utf-8")
    command = ["feedback", "add", "--config", str(config)]

    assert main([*command, "nested_rules", "--kind", "hook", "--text", "x"], cwd=tmp_path) == 2
    assert "repo-hooks.yaml" in capsys.readouterr().err
    assert not fb_dir.exists()

    assert main([*command, "alpha", "--text", "still saved"], cwd=tmp_path) == 0
    saved = Path(capsys.readouterr().out.strip())
    assert saved.parent == fb_dir / "skills" / "alpha"


def _add_tool_named_alpha(source: Path) -> None:
    _add_tool(source, "alpha")


def _add_tool(source: Path, name: str) -> None:
    tool_dir = source / "tools" / name
    tool_dir.mkdir(parents=True)
    (tool_dir / "pyproject.toml").write_text(
        f'[project]\nname = "{name}"\nversion = "0.1.0"\n',
        encoding="utf-8",
    )
    catalog = source / "registry" / "repo-tools.yaml"
    catalog.write_text(
        catalog.read_text(encoding="utf-8")
        + f'  {name}:\n    path: tools/{name}\n    install: "echo {name}"\n',
        encoding="utf-8",
    )


def test_unfetched_submodule_stops_add_and_leaves_versions_blank_in_list(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    make_repo,
    make_hook_repo,
    write_config,
    fake_github,
) -> None:
    source, config, fb_dir = _prepare(tmp_path, monkeypatch, make_repo, write_config)
    make_hook_repo(source)
    github = fake_github.add_directory(source, ["plugins", "hooks", "tools"])

    def run(*argv: str) -> tuple[int, str, str]:
        code = main(["feedback", *argv, "--config", str(config), *github], cwd=tmp_path)
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    # A hook of the same name may exist, so the skill is not taken for the only match.
    fake_github.limited_trees.add("o/hooks")
    code, _, err = run("add", "alpha", "--text", "body")
    assert code == 3
    assert "could not read submodule hooks" in err
    assert not fb_dir.exists()

    assert run("add", "alpha", "--kind", "skill", "--text", "body")[0] == 0
    assert run("add", "alpha-tool", "--kind", "tool", "--text", "body")[0] == 0
    fake_github.limited_trees |= {"o/plugins", "o/tools"}
    code, out, err = run("list", "--json")
    assert code == 0
    assert [record["current_version"] for record in json.loads(out)] == [None, None]
    assert err.count("current versions are left blank") == 1
