"""`config show` / `config init`."""

from __future__ import annotations

from pathlib import Path

import pytest

from skill_tools.cli import main
from skill_tools.config import user_config_path
from skill_tools.source import LocalSource


SELF_SKILL_DEFAULT = "tools/_plugin/my-tools/skills/skill-tools-cli/SKILL.md"


def test_embedded_default_self_skill_is_the_companion_skill() -> None:
    from skill_tools.config.defaults import _embedded_default_data

    assert _embedded_default_data()["self_skill"] == SELF_SKILL_DEFAULT


def test_config_show_does_not_print_api_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    make_repo,
    write_config,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "super-secret-key")
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    assert main(["config", "show", "--config", str(config)], cwd=tmp_path) == 0
    captured = capsys.readouterr()
    assert "super-secret-key" not in captured.out
    assert "super-secret-key" not in captured.err
    assert "index: missing" in captured.out
    assert "source.fingerprint" not in captured.out


def test_config_show_does_not_compute_fingerprint_and_prints_package_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    make_repo,
    write_config,
) -> None:
    def fail_fingerprint(self):
        raise AssertionError("config show must not hash the source tree")

    monkeypatch.setattr(LocalSource, "fingerprint", property(fail_fingerprint))
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")

    assert main(["config", "show", "--config", str(config)], cwd=tmp_path) == 0

    out = capsys.readouterr().out
    assert f"source.path: {source.resolve()}" in out
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    readme = pyproject.parent / "README.md"
    assert f"package.pyproject: {pyproject}" in out
    assert f"package.readme: {readme}" in out


def test_config_show_prints_stored_fingerprint_for_a_matching_index(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    make_repo,
    write_config,
    embedder,
) -> None:
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    assert main(["index", "build", "--config", str(config)], cwd=tmp_path, embedder=embedder) == 0
    capsys.readouterr()

    def fail_fingerprint(self):
        raise AssertionError("config show must not hash the source tree")

    monkeypatch.setattr(LocalSource, "fingerprint", property(fail_fingerprint))
    assert main(["config", "show", "--config", str(config)], cwd=tmp_path) == 0
    assert "source.fingerprint:" in capsys.readouterr().out


def test_config_show_without_a_shipped_pyproject_still_succeeds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    make_repo,
    write_config,
) -> None:
    monkeypatch.setattr("skill_tools.cli.config_cmd.pyproject_path", lambda: None)
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")

    assert main(["config", "show", "--config", str(config)], cwd=tmp_path) == 0

    out = capsys.readouterr().out
    assert "package.pyproject: (not shipped with this install)" in out
    assert "package.dir:" in out
    assert "package.readme" not in out


def test_config_init_creates_global_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))

    assert main(["config", "init"], cwd=tmp_path) == 0

    captured = capsys.readouterr()
    assert "Created global config:" in captured.out
    written = user_config_path().read_text(encoding="utf-8")
    assert "owner: fdshg693" in written
    assert f"self_skill: {SELF_SKILL_DEFAULT}" in written


def test_config_show_prints_fb_path_and_env_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("SKILL_TOOLS_FB_DIR", str(tmp_path / "from-env"))

    assert main(["config", "show"], cwd=tmp_path) == 0

    out = capsys.readouterr().out
    assert "fb.path:" in out
    assert "SKILL_TOOLS_FB_DIR" in out
    assert str((tmp_path / "from-env").resolve()) in out


def test_config_show_prints_the_resolved_self_skill(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "skill-tools.yaml", source, tmp_path / "index.json")
    assert main(["config", "show", "--config", str(config)], cwd=tmp_path) == 0
    assert f"self_skill: {SELF_SKILL_DEFAULT}" in capsys.readouterr().out
