"""`--all-projects` on skills update / skills sync / hooks update / hooks sync."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

import skill_tools.cli as cli
from skill_tools.cli import main
from skill_tools.config import user_config_path
from skill_tools.install.state import manifest_path
from skill_tools.projects.fleet import SourceCache

ALPHA_ID = "plugins/one/skills/alpha/SKILL.md"
BETA_ID = "plugins/two/beta/SKILL.md"
ALPHA_SKILL = Path("plugins/one/skills/alpha/SKILL.md")


@pytest.fixture
def env(tmp_path: Path, make_repo, make_hook_repo, hook_catalog, write_config):
    source = make_hook_repo(make_repo(tmp_path / "source"), hook_catalog)
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    with config.open("a", encoding="utf-8") as stream:
        stream.write(f"store:\n  path: {(tmp_path / 'store').resolve().as_posix()}\n")
    roots = []
    for name in ("a-project", "b-project"):
        root = tmp_path / name
        root.mkdir()
        roots.append(root.resolve())
    return source, config, roots


def _cli(config: Path, cwd: Path, *argv: str) -> int:
    return main([*argv, "--config", str(config)], cwd=cwd)


def _own_config(config: Path, *roots: Path, extra: str = "") -> None:
    """--all-projects reads each project's own skill-tools.yaml."""

    for root in roots:
        shutil.copyfile(config, root / "skill-tools.yaml")
        if extra:
            with (root / "skill-tools.yaml").open("a", encoding="utf-8") as stream:
                stream.write(extra)


def _versions(root: Path) -> dict[str, str | None]:
    entries = json.loads(manifest_path(root).read_text("utf-8"))["entries"]
    return {entry["canonicalId"]: entry.get("version") for entry in entries}


def _bump_alpha(source: Path, version: str) -> None:
    (source / ALPHA_SKILL).write_text(
        f"---\nname: alpha\ndescription: Description for alpha\nmeta:\n  version: {version}\n"
        "---\n\n# changed\n",
        encoding="utf-8",
    )


@pytest.fixture
def counted_sources(monkeypatch):
    """Count how many sources the fleet walk builds."""

    built: list[object] = []

    class Counting(SourceCache):
        def __init__(self) -> None:
            def factory(config):
                source = cli.skills_common.create_source(config)
                built.append(source)
                return source

            super().__init__(factory)

    monkeypatch.setattr(cli.scoped, "SourceCache", Counting)
    return built


def test_update_skills_walks_every_project_with_one_source(
    env, tmp_path, counted_sources, capsys
) -> None:
    source, config, roots = env
    for root in roots:
        assert _cli(config, root, "skills", "install", "alpha") == 0
    _own_config(config, *roots)
    _bump_alpha(source, "2.0.0")
    capsys.readouterr()

    assert main(["skills", "update", "--all-projects"], cwd=tmp_path) == 0

    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    headings = [line for line in lines if line.startswith("== ")]
    assert headings == [f"== {roots[0]} ==", f"== {roots[1]} =="]
    assert captured.out.count("update\tplugins/one/skills/alpha/SKILL.md") == 2
    assert "summary: 2 succeeded, 0 failed, 0 skipped" in captured.err
    assert len(counted_sources) == 1
    assert [_versions(root)[ALPHA_ID] for root in roots] == ["2.0.0", "2.0.0"]


def test_linked_projects_refresh_the_store_entry_once(env, tmp_path, capsys) -> None:
    source, config, roots = env
    for root in roots:
        assert _cli(config, root, "skills", "install", "--mode", "link", "alpha") == 0
    _own_config(config, *roots)
    _bump_alpha(source, "2.0.0")
    capsys.readouterr()

    assert main(["skills", "update", "--all-projects"], cwd=tmp_path) == 0

    out = capsys.readouterr().out
    # The first project refreshes the shared store entry; the second already sees it.
    assert out.count("update\tplugins/one/skills/alpha/SKILL.md") == 1
    assert out.count("unchanged\tplugins/one/skills/alpha/SKILL.md") == 1
    assert [_versions(root)[ALPHA_ID] for root in roots] == ["2.0.0", "2.0.0"]


def test_dry_run_changes_nothing(env, tmp_path, capsys) -> None:
    source, config, roots = env
    for root in roots:
        assert _cli(config, root, "skills", "install", "alpha") == 0
    _own_config(config, *roots)
    _bump_alpha(source, "2.0.0")
    before = [manifest_path(root).read_bytes() for root in roots]

    assert main(["skills", "update", "--all-projects", "--dry-run"], cwd=tmp_path) == 0
    assert capsys.readouterr().out.count("would update") == 2
    assert [manifest_path(root).read_bytes() for root in roots] == before


def test_a_failing_project_does_not_stop_the_rest(env, tmp_path, capsys) -> None:
    source, config, roots = env
    gone = tmp_path / "c-gone"
    gone.mkdir()
    for root in (*roots, gone):
        assert _cli(config, root, "skills", "install", "alpha") == 0
    _own_config(config, *roots)
    shutil.rmtree(gone)
    # The first project's copy drifted: update stops there (exit 4) without --force.
    (roots[0] / ".claude" / "skills" / "alpha" / "SKILL.md").write_text("edited\n", "utf-8")
    _bump_alpha(source, "2.0.0")
    capsys.readouterr()

    code = main(["skills", "update", "--all-projects"], cwd=tmp_path)

    captured = capsys.readouterr()
    assert code == 4
    assert f"error: {roots[0]}:" in captured.err
    assert "(skipped: the directory is gone" in captured.out
    assert "summary: 1 succeeded, 1 failed, 1 skipped" in captured.err
    assert _versions(roots[1])[ALPHA_ID] == "2.0.0"


def test_exit_code_is_the_largest_failing_code(env, tmp_path, capsys) -> None:
    _, config, roots = env
    for root in roots:
        assert _cli(config, root, "skills", "install", "alpha") == 0
    _own_config(config, roots[0])
    # The second project's config points at a source that does not exist (exit 3);
    # the first one's copy drifted (exit 4).
    (roots[1] / "skill-tools.yaml").write_text(
        f"source:\n  type: local\n  path: {(tmp_path / 'nowhere').as_posix()}\n", "utf-8"
    )
    (roots[0] / ".claude" / "skills" / "alpha" / "SKILL.md").write_text("edited\n", "utf-8")

    capsys.readouterr()
    code = main(["skills", "update", "--all-projects"], cwd=tmp_path)
    assert code == 4
    assert "summary: 0 succeeded, 2 failed, 0 skipped" in capsys.readouterr().err


def test_selectors_only_target_scopes_that_manage_them(env, tmp_path, capsys) -> None:
    source, config, roots = env
    assert _cli(config, roots[0], "skills", "install", "alpha") == 0
    assert _cli(config, roots[1], "skills", "install", "beta") == 0
    _own_config(config, *roots)
    _bump_alpha(source, "2.0.0")
    capsys.readouterr()

    assert main(["skills", "update", "--all-projects", "alpha"], cwd=tmp_path) == 0
    captured = capsys.readouterr()
    assert "(skipped: manages none of alpha)" in captured.out
    assert "summary: 1 succeeded, 0 failed, 1 skipped" in captured.err

    assert main(["skills", "update", "--all-projects", "alpha", "nothing"], cwd=tmp_path) == 4
    assert "no scope manages 'nothing'" in capsys.readouterr().err


def test_sync_skills_skips_scopes_without_install_skills(env, tmp_path, capsys) -> None:
    _, config, roots = env
    for root in roots:
        assert _cli(config, root, "skills", "install", "alpha") == 0
    _own_config(config, roots[0], extra="install_skills: [alpha, beta]\n")
    _own_config(config, roots[1])
    capsys.readouterr()

    assert main(["skills", "sync", "--all-projects"], cwd=tmp_path) == 0
    captured = capsys.readouterr()
    assert "(skipped: install_skills is empty" in captured.out
    assert "summary: 1 succeeded, 0 failed, 1 skipped" in captured.err
    assert set(_versions(roots[0])) == {ALPHA_ID, BETA_ID}
    assert set(_versions(roots[1])) == {ALPHA_ID}


def test_hooks_sync_and_update_walk_every_project(env, tmp_path, capsys) -> None:
    _, config, roots = env
    for root in roots:
        assert _cli(config, root, "skills", "install", "alpha") == 0
    _own_config(config, *roots, extra="hooks:\n  install:\n    claude: [nested_rules]\n")
    capsys.readouterr()

    assert main(["hooks", "sync", "--all-projects"], cwd=tmp_path) == 0
    assert capsys.readouterr().out.count("install\tnested_rules\tclaude") == 2
    for root in roots:
        assert (root / ".claude" / "hooks" / "nested_rules.py").is_file()

    assert main(["hooks", "update", "--all-projects", "--dry-run"], cwd=tmp_path) == 0
    assert "summary: 2 succeeded, 0 failed, 0 skipped" in capsys.readouterr().err

    assert main(["hooks", "update", "--all-projects", "repo_only"], cwd=tmp_path) == 4


def test_global_scope_comes_last(env, tmp_path, isolated_home, capsys) -> None:
    _, config, roots = env
    assert _cli(config, roots[0], "skills", "install", "alpha") == 0
    assert _cli(config, roots[0], "skills", "install", "--global", "beta") == 0
    _own_config(config, roots[0])
    global_config = user_config_path()
    global_config.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(config, global_config)
    capsys.readouterr()

    assert main(["skills", "update", "--all-projects"], cwd=tmp_path) == 0
    headings = [line for line in capsys.readouterr().out.splitlines() if line.startswith("== ")]
    assert headings == [f"== {roots[0]} ==", "== ~ (global) =="]


def test_option_conflicts_and_force_warning(env, tmp_path, capsys) -> None:
    _, config, roots = env
    assert main(["skills", "update", "--all-projects", "--global"], cwd=tmp_path) == 2
    capsys.readouterr()
    assert main(["skills", "sync", "--all-projects", "--config", str(config)], cwd=tmp_path) == 2
    assert "--config cannot be used with --all-projects" in capsys.readouterr().err
    assert main(["skills", "sync", "--all-projects", "--locked"], cwd=tmp_path) == 2
    assert "--locked cannot be used with --all-projects" in capsys.readouterr().err

    assert _cli(config, roots[0], "skills", "install", "alpha") == 0
    _own_config(config, roots[0])
    capsys.readouterr()
    assert main(["skills", "update", "--all-projects", "--force", "--dry-run"], cwd=tmp_path) == 0
    assert "--force applies to every scope" in capsys.readouterr().err


def test_empty_ledger(tmp_path, capsys) -> None:
    assert main(["skills", "update", "--all-projects"], cwd=tmp_path) == 0
    assert "(no recorded projects" in capsys.readouterr().out


def test_sync_skills_does_not_recover_scopes_it_skips(env, tmp_path, capsys, monkeypatch) -> None:
    _, config, roots = env
    for root in roots:
        assert _cli(config, root, "skills", "install", "alpha") == 0
    _own_config(config, roots[0], extra="install_skills: [alpha]\n")
    _own_config(config, roots[1])
    recovered: list[Path] = []
    original = cli.skills_sync.recover_transaction

    def spy(root, **kwargs):
        recovered.append(Path(root).resolve())
        return original(root, **kwargs)

    monkeypatch.setattr(cli.skills_sync, "recover_transaction", spy)
    capsys.readouterr()

    assert main(["skills", "sync", "--all-projects"], cwd=tmp_path) == 0
    assert "(skipped: install_skills is empty" in capsys.readouterr().out
    assert roots[0] in recovered
    assert roots[1] not in recovered
