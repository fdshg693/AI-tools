from __future__ import annotations

import os
from pathlib import Path

import pytest

from skill_tools.config import (
    apply_cli_overrides,
    default_index_path,
    global_state_dir,
    initialize_user_config,
    load_config,
    store_dir,
    user_config_path,
)
from skill_tools.models import ConfigError, SourceError


def test_config_priority_and_relative_index_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cwd_config = tmp_path / "skill-tools.yaml"
    cwd_config.write_text(
        "source:\n  type: local\n  path: ./source\nindex:\n  path: cache/index.json\n",
        encoding="utf-8",
    )
    config = load_config(cwd=tmp_path)
    assert config.source.type == "local"
    assert config.source.path == (tmp_path / "source").resolve()
    assert config.index.path == (tmp_path / "cache/index.json").resolve()

    explicit = tmp_path / "explicit.yaml"
    explicit.write_text(
        "source:\n  type: github\n  owner: somebody\n  repository: skills\n  ref: v1\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("SKILL_TOOLS_CONFIG", str(explicit))
    assert load_config(cwd=tmp_path).source.owner == "somebody"


@pytest.mark.parametrize(
    "text",
    [
        "source:\n  type: local\n  path: ''\n",
        "index:\n  other: value\n",
        "skills:\n  id:\n    destination: ../outside\n",
    ],
)
def test_invalid_config_is_rejected(tmp_path: Path, text: str) -> None:
    path = tmp_path / "skill-tools.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(config_path=path)


def test_targets_and_target_specific_skill_destinations(tmp_path: Path) -> None:
    path = tmp_path / "skill-tools.yaml"
    path.write_text(
        "targets:\n  claude:\n    destination: .claude/skills\n"
        "  agents:\n    destination: .agents/skills\n"
        "skills:\n  example/SKILL.md:\n    destination: legacy\n"
        "    destinations:\n      agents: custom-agents\n",
        encoding="utf-8",
    )

    config = load_config(config_path=path)

    assert config.targets == {
        "claude": ".claude/skills",
        "agents": ".agents/skills",
    }
    assert config.destination_for("example/SKILL.md") == "legacy"
    assert config.destination_for("example/SKILL.md", "claude") == ".claude/skills"
    assert config.destination_for("example/SKILL.md", "agents") == "custom-agents"


@pytest.mark.parametrize(
    "text",
    [
        "targets:\n  bad/name:\n    destination: skills\n",
        "targets:\n  bad:\n    destination: ../outside\n",
        "skills:\n  id:\n    destination: safe\n    destinations:\n      bad: ../outside\n",
    ],
)
def test_invalid_targets_are_rejected(tmp_path: Path, text: str) -> None:
    path = tmp_path / "skill-tools.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(config_path=path)


def test_global_destination_precedence(tmp_path: Path) -> None:
    path = tmp_path / "skill-tools.yaml"
    path.write_text(
        "targets:\n  claude:\n    destination: .claude/skills\n"
        "  antigravity:\n    destination: .agents/skills\n"
        "    global_destination: .gemini/config/skills\n"
        "skills:\n  example/SKILL.md:\n    destination: legacy\n"
        "    destinations:\n      claude: custom-claude\n",
        encoding="utf-8",
    )
    config = load_config(config_path=path)

    # Per-skill overrides are project-only.
    assert config.global_destination_for() == ".claude/skills"
    assert config.global_destination_for("claude") == ".claude/skills"
    assert config.global_destination_for("antigravity") == ".gemini/config/skills"
    assert config.destination_for("example/SKILL.md", "antigravity") == ".agents/skills"

    path.write_text("global_destination: .agents/skills\n", encoding="utf-8")
    assert load_config(config_path=path).global_destination_for() == ".agents/skills"


@pytest.mark.parametrize(
    "text",
    [
        "global_destination: ../outside\n",
        "global_destination: C:/abs\n",
        "targets:\n  a:\n    global_destination: .x\n",
        "targets:\n  a:\n    destination: .x\n    global_destination: ../outside\n",
        "targets:\n  a:\n    destination: .x\n    other: .y\n",
    ],
)
def test_invalid_global_destinations_are_rejected(tmp_path: Path, text: str) -> None:
    path = tmp_path / "skill-tools.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(config_path=path)


def test_global_state_dir_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SKILL_TOOLS_HOME", str(tmp_path / "st"))
    assert global_state_dir() == (tmp_path / "st" / "global").resolve()
    monkeypatch.delenv("SKILL_TOOLS_HOME")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    expected = (
        tmp_path / "local" / "skill-tools" / "global"
        if os.name == "nt"
        else tmp_path / "state" / "skill-tools" / "global"
    )
    assert global_state_dir() == expected.resolve()
    # Never the cache directory: clearing a cache must not orphan global installs.
    assert not global_state_dir().is_relative_to((tmp_path / "cache").resolve())


def test_store_dir_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SKILL_TOOLS_HOME", str(tmp_path / "st"))
    assert store_dir() == (tmp_path / "st" / "store").resolve()
    assert store_dir().parent == global_state_dir().parent
    monkeypatch.delenv("SKILL_TOOLS_HOME")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    expected = (
        tmp_path / "local" / "skill-tools" / "store"
        if os.name == "nt"
        else tmp_path / "state" / "skill-tools" / "store"
    )
    assert store_dir() == expected.resolve()
    # Never the cache directory: clearing a cache must not break every project's links.
    assert not store_dir().is_relative_to((tmp_path / "cache").resolve())


def _isolate_config_layers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SKILL_TOOLS_HOME", str(tmp_path / "st"))
    monkeypatch.delenv("SKILL_TOOLS_CONFIG", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))


def test_store_path_defaults_and_resolves_relative_to_the_config_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_config_layers(tmp_path, monkeypatch)
    assert load_config(cwd=tmp_path / "work").store.path == (tmp_path / "st" / "store").resolve()

    path = tmp_path / "conf" / "skill-tools.yaml"
    path.parent.mkdir()
    path.write_text("store:\n  path: shared/store\n", encoding="utf-8")
    expected = (tmp_path / "conf" / "shared" / "store").resolve()
    assert load_config(config_path=path).store.path == expected

    absolute = tmp_path / "abs-store"
    path.write_text(f"store:\n  path: {absolute.as_posix()}\n", encoding="utf-8")
    assert load_config(config_path=path).store.path == absolute.resolve()


def test_project_store_path_is_relative_to_its_own_layer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_config_layers(tmp_path, monkeypatch)
    global_path = user_config_path()
    global_path.parent.mkdir(parents=True)
    global_path.write_text("store:\n  path: global-store\n", encoding="utf-8")
    assert (
        load_config(cwd=tmp_path / "work").store.path
        == (global_path.parent / "global-store").resolve()
    )

    project = tmp_path / "project"
    project.mkdir()
    (project / "skill-tools.yaml").write_text("store:\n  path: .store\n", encoding="utf-8")
    assert load_config(cwd=project).store.path == (project / ".store").resolve()


def test_store_rejects_unknown_keys_and_invalid_paths(tmp_path: Path) -> None:
    unknown = tmp_path / "unknown.yaml"
    unknown.write_text("store:\n  other: value\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="store contains unknown keys"):
        load_config(config_path=unknown)

    for text in ("store:\n  path: ''\n", "store:\n  path: 1\n", "store: []\n"):
        path = tmp_path / "invalid.yaml"
        path.write_text(text, encoding="utf-8")
        with pytest.raises(ConfigError, match="store"):
            load_config(config_path=path)


def test_default_cache_paths_are_platform_specific(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SKILL_TOOLS_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\test\AppData\Local")
    assert default_index_path().as_posix().endswith("skill-tools/skill-index.json")
    assert user_config_path().as_posix().endswith("skill-tools/skill-tools.yaml")


def test_cli_overrides_replace_source_and_index(tmp_path: Path) -> None:
    config = load_config(cwd=tmp_path)
    local_root = tmp_path / "clone"
    local_root.mkdir()
    updated = apply_cli_overrides(
        config,
        source_type="local",
        repo=local_root,
        index_path=Path("idx.json"),
        cwd=tmp_path,
    )
    assert updated.source.type == "local"
    assert updated.source.path == local_root.resolve()
    assert updated.index.path == (tmp_path / "idx.json").resolve()
    with pytest.raises(SourceError, match="--repo is required"):
        apply_cli_overrides(config, source_type="local")


def test_global_and_cwd_configs_are_merged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    global_source = tmp_path / "global-source"
    cwd_source = tmp_path / "cwd-source"
    global_path = user_config_path()
    global_path.parent.mkdir(parents=True)
    global_path.write_text(
        f"source:\n  type: local\n  path: {global_source.as_posix()}\n"
        "skills:\n  shared/SKILL.md:\n    destination: global-destination\n",
        encoding="utf-8",
    )
    cwd = tmp_path / "project"
    cwd.mkdir()
    (cwd / "skill-tools.yaml").write_text(
        f"source:\n  path: {cwd_source.as_posix()}\n"
        "skills:\n  local/SKILL.md:\n    destination: cwd-destination\n",
        encoding="utf-8",
    )

    config = load_config(cwd=cwd)

    assert config.source.path == cwd_source.resolve()
    assert config.destinations == {
        "shared/SKILL.md": "global-destination",
        "local/SKILL.md": "cwd-destination",
    }
    assert config.global_config_path == global_path
    assert config.cwd_config_path == cwd / "skill-tools.yaml"
    assert config.global_config_exists


def test_missing_global_config_is_reported_by_config_show(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    from skill_tools.cli import main

    assert main(["config", "show"], cwd=tmp_path) == 0
    captured = capsys.readouterr()
    assert "missing; using embedded defaults" in captured.out
    assert "package.pyproject:" in captured.out
    assert "global config is missing" in captured.err


def test_initialize_user_config_writes_explicit_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))

    path, created = initialize_user_config()

    assert created
    text = path.read_text(encoding="utf-8")
    assert "owner: fdshg693" in text
    assert "repository: ai" in text
    assert "ref: main" in text
    assert "path:" in text
    assert "fb:" in text
    assert "install_mode: copy" in text
    assert "store:" in text
    assert initialize_user_config() == (path, False)


def test_install_mode_defaults_to_copy_and_rejects_unknown_values(tmp_path: Path) -> None:
    path = tmp_path / "skill-tools.yaml"
    path.write_text("install_mode: link\n", encoding="utf-8")
    assert load_config(config_path=path).install_mode == "link"
    path.write_text("index:\n  path: x.json\n", encoding="utf-8")
    assert load_config(config_path=path).install_mode == "copy"
    for value in ("symlink", "1", "[]"):
        path.write_text(f"install_mode: {value}\n", encoding="utf-8")
        with pytest.raises(ConfigError, match="install_mode"):
            load_config(config_path=path)


def test_fb_path_is_resolved_relative_to_the_config_file(tmp_path: Path) -> None:
    path = tmp_path / "skill-tools.yaml"
    path.write_text("fb:\n  path: nested/fb\n", encoding="utf-8")

    config = load_config(config_path=path)

    assert config.fb.path == (tmp_path / "nested" / "fb").resolve()


def test_default_fb_path_uses_the_checkout_when_pyproject_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SKILL_TOOLS_FB_DIR", raising=False)
    checkout = tmp_path / "checkout"
    monkeypatch.setattr("skill_tools.config.paths.project_root", lambda: checkout)
    monkeypatch.setattr(
        "skill_tools.config.paths.pyproject_path", lambda: checkout / "pyproject.toml"
    )

    config = load_config(cwd=tmp_path / "work")

    assert config.fb.path == checkout / "fb"


def test_default_fb_path_uses_the_cache_without_a_shipped_pyproject(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SKILL_TOOLS_FB_DIR", raising=False)
    monkeypatch.setenv("SKILL_TOOLS_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("skill_tools.config.paths.pyproject_path", lambda: None)

    config = load_config(cwd=tmp_path / "work")

    assert config.fb.path == (tmp_path / "home" / "fb").resolve()


def test_fb_rejects_unknown_keys_and_invalid_paths(tmp_path: Path) -> None:
    unknown = tmp_path / "unknown.yaml"
    unknown.write_text("fb:\n  other: value\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="fb contains unknown keys"):
        load_config(config_path=unknown)

    for text in ("fb:\n  path: ''\n", "fb:\n  path: 1\n", "fb: []\n"):
        path = tmp_path / "invalid.yaml"
        path.write_text(text, encoding="utf-8")
        with pytest.raises(ConfigError, match="fb"):
            load_config(config_path=path)


def test_hooks_section_sets_default_agents_destinations_and_settings_file(tmp_path: Path) -> None:
    path = tmp_path / "explicit.yaml"
    path.write_text(
        "hooks:\n"
        "  default_agents: [claude, codex]\n"
        "  agents:\n"
        "    claude:\n"
        "      settings_file: local\n"
        "    codex:\n"
        "      destination: tools/codex-hooks\n",
        encoding="utf-8",
    )

    hooks = load_config(config_path=path).hooks

    assert hooks.default_agents == ("claude", "codex")
    assert hooks.claude_settings_file == "local"
    assert hooks.destinations == {"codex": "tools/codex-hooks"}
    assert hooks.install == {}


def test_hooks_install_lists_desired_hook_ids_per_agent(tmp_path: Path) -> None:
    path = tmp_path / "explicit.yaml"
    path.write_text(
        "hooks:\n  install:\n    claude: [a, b, a]\n    codex:\n",
        encoding="utf-8",
    )

    assert load_config(config_path=path).hooks.install == {"claude": ("a", "b"), "codex": ()}


@pytest.mark.parametrize(
    "text",
    [
        "hooks:\n  default_agents: [cline]\n",
        "hooks:\n  default_agents: claude\n",
        "hooks:\n  extra: 1\n",
        "hooks:\n  install: [a]\n",
        "hooks:\n  install:\n    cline: [a]\n",
        "hooks:\n  install:\n    claude: a\n",
        "hooks:\n  agents:\n    cline: {}\n",
        "hooks:\n  agents:\n    codex:\n      settings_file: local\n",
        "hooks:\n  agents:\n    claude:\n      settings_file: user\n",
        "hooks:\n  agents:\n    claude:\n      destination: ../outside\n",
        "hooks:\n  agents:\n    claude:\n      destination: .skill-tools/hooks\n",
    ],
)
def test_invalid_hooks_section_is_rejected(tmp_path: Path, text: str) -> None:
    path = tmp_path / "explicit.yaml"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(ConfigError):
        load_config(config_path=path)


def _load_claude_hooks(tmp_path: Path, settings: str):
    path = tmp_path / "explicit.yaml"
    path.write_text(f"hooks:\n  agents:\n    claude: {settings}\n", encoding="utf-8")
    return load_config(config_path=path).hooks


@pytest.mark.parametrize("key", ["destination", "global_destination"])
@pytest.mark.parametrize("value", [".skill-tools", ".Skill-Tools/x", "./.skill-tools/x"])
def test_hooks_destination_under_metadata_is_rejected(tmp_path: Path, key: str, value: str) -> None:
    with pytest.raises(ConfigError) as caught:
        _load_claude_hooks(tmp_path, f"{{{key}: '{value}'}}")

    assert str(caught.value) == f"explicit.yaml.hooks.agents.claude.{key} overlaps metadata"


@pytest.mark.parametrize("value", ["a/.skill-tools", ".skill-tools-x"])
def test_hooks_destination_only_checks_the_first_part(tmp_path: Path, value: str) -> None:
    hooks = _load_claude_hooks(
        tmp_path, f"{{destination: '{value}', global_destination: '{value}'}}"
    )

    assert hooks.destinations == {"claude": value}
    assert hooks.global_destinations == {"claude": value}


@pytest.mark.parametrize("key", ["destination", "global_destination"])
def test_hooks_destination_is_checked_before_separators_are_replaced(
    tmp_path: Path, key: str
) -> None:
    settings = f"{{{key}: '.skill-tools\\x'}}"

    # A backslash separates parts only on Windows, so only there is this metadata.
    if os.name == "nt":
        with pytest.raises(ConfigError, match="overlaps metadata"):
            _load_claude_hooks(tmp_path, settings)
    else:
        hooks = _load_claude_hooks(tmp_path, settings)
        stored = hooks.destinations if key == "destination" else hooks.global_destinations
        assert stored == {"claude": ".skill-tools/x"}


@pytest.mark.parametrize("key", ["destination", "global_destination"])
def test_hooks_destination_without_parts_overlaps_metadata(tmp_path: Path, key: str) -> None:
    with pytest.raises(ConfigError) as caught:
        _load_claude_hooks(tmp_path, f"{{{key}: '.'}}")
    assert f"hooks.agents.claude.{key} overlaps metadata" in str(caught.value)


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        (
            "{destination: .skill-tools, global_destination: .skill-tools, settings_file: user}",
            "explicit.yaml.hooks.agents.claude.destination overlaps metadata",
        ),
        (
            "{global_destination: .skill-tools, settings_file: user}",
            "explicit.yaml.hooks.agents.claude.global_destination overlaps metadata",
        ),
        (
            "{destination: .skill-tools, extra: 1}",
            "explicit.yaml.hooks.agents.claude may only contain: "
            "destination, global_destination, settings_file",
        ),
    ],
)
def test_hooks_agent_checks_run_in_order(tmp_path: Path, settings: str, message: str) -> None:
    with pytest.raises(ConfigError) as caught:
        _load_claude_hooks(tmp_path, settings)

    assert str(caught.value) == message
