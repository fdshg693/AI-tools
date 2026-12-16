"""Link installs through the CLI: `--mode link`, `installed-skills`, `store ...`, config show."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from skill_tools.catalog import discover_bundles
from skill_tools.cli import main
from skill_tools.config import load_config
from skill_tools.fs_links import (
    is_link_like,
    remove_link,
)
from skill_tools.install.installer import execute_install
from skill_tools.install.plan import build_plan
from skill_tools.install.state import load_project_manifest
from skill_tools.install.store import Store
from skill_tools.install.store_links import install_links
from skill_tools.source import LocalSource


@pytest.fixture
def env(tmp_path: Path, make_repo, write_config):
    source_root = make_repo(tmp_path / "source")
    store_root = (tmp_path / "store").resolve()
    config_file = write_config(
        tmp_path / "skill-tools.yaml", source_root, tmp_path / "cache" / "skill-index.json"
    )
    with config_file.open("a", encoding="utf-8") as stream:
        stream.write(f"store:\n  path: {store_root.as_posix()}\n")
    config = load_config(config_file)
    source = LocalSource(source_root)
    project = tmp_path / "project"
    project.mkdir()
    return {
        "source": source,
        "bundles": {bundle.name: bundle for bundle in discover_bundles(source)},
        "config": config,
        "config_file": config_file,
        "store": Store(store_root),
        "project": project.resolve(),
        "tmp": tmp_path,
    }


def _link(env, project: Path, *names: str, overwrite: bool = False):
    bundles = tuple(env["bundles"][name] for name in names)
    plan = build_plan(project, bundles, env["config"], overwrite)
    return install_links(env["store"], env["source"], plan, project, overwrite=overwrite)


def _entries(project: Path) -> list[dict]:
    return load_project_manifest(project)["entries"]


def _skill(project: Path, name: str = "alpha") -> Path:
    return project / ".claude" / "skills" / name


def _update(env, project: Path, *args: str) -> int:
    return main(["update-skills", "--config", str(env["config_file"]), *args], cwd=project)


def _edit_source(env, text: str) -> None:
    skill = env["source"].root / "plugins" / "one" / "skills" / "alpha" / "references"
    (skill / "guide.md").write_text(text, encoding="utf-8")


def _cli(env, project: Path, *argv: str) -> int:
    command, *rest = argv
    if command == "store":
        sub, *rest = rest
        return main(["store", sub, "--config", str(env["config_file"]), *rest], cwd=project)
    if command in {"installed-skills", "remove-skills"}:  # no --config: manifest only
        return main([command, *rest], cwd=project)
    return main([command, "--config", str(env["config_file"]), *rest], cwd=project)


def test_install_mode_link_from_the_flag_and_the_config(env, capsys) -> None:
    project = env["project"]
    assert _cli(env, project, "install-skills", "--mode", "link", "--dry-run", "alpha") == 0
    out = capsys.readouterr().out
    assert "would install\tplugins/" not in out or "(link -> " in out
    assert f"(link -> {env['store'].root}" in out
    assert not os.path.lexists(_skill(project))

    assert _cli(env, project, "install-skills", "--mode", "link", "alpha") == 0
    assert is_link_like(_skill(project))

    # install_mode: link in the config applies when --mode is omitted.
    with env["config_file"].open("a", encoding="utf-8") as stream:
        stream.write("install_mode: link\n")
    assert _cli(env, project, "install-skills", "beta") == 0
    assert is_link_like(_skill(project, "beta"))
    # --mode copy still wins over the config.
    assert _cli(env, project, "install-skills", "--mode", "copy", "--overwrite", "beta") == 0
    assert not is_link_like(_skill(project, "beta"))


def test_mode_link_with_global_is_refused_but_the_config_falls_back(
    env, isolated_home, capsys
) -> None:
    project = env["project"]
    assert _cli(env, project, "install-skills", "--global", "--mode", "link", "alpha") == 2
    assert "--global" in capsys.readouterr().err
    with env["config_file"].open("a", encoding="utf-8") as stream:
        stream.write("install_mode: link\n")
    assert _cli(env, project, "install-skills", "--global", "--dry-run", "alpha") == 0
    captured = capsys.readouterr()
    assert "copying" in captured.err
    assert "(link -> " not in captured.out


def test_installed_skills_shows_the_mode(env, capsys) -> None:
    project = env["project"]
    _link(env, project, "alpha")
    execute_install(
        env["source"], build_plan(project, (env["bundles"]["beta"],), env["config"], False), project
    )
    capsys.readouterr()
    assert _cli(env, project, "installed-skills") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].endswith("\tsource\tmode\tversion")
    modes = {line.split("\t")[2]: line.split("\t")[4] for line in lines[1:]}
    assert modes == {".claude/skills/alpha": "link", ".claude/skills/beta": "copy"}
    assert all(line.split("\t")[5] == "(none)" for line in lines[1:])

    assert _cli(env, project, "installed-skills", "--json") == 0
    entries = {item["bundleName"]: item for item in json.loads(capsys.readouterr().out)}
    assert entries["alpha"]["mode"] == "link" and entries["alpha"]["store"]
    assert entries["beta"]["mode"] == "copy" and "store" not in entries["beta"]


def test_store_list_update_and_gc(env, capsys) -> None:
    project, store = env["project"], env["store"]
    assert _cli(env, project, "store", "list") == 0
    assert capsys.readouterr().out.strip() == "(no store entries)"

    (plan,) = _link(env, project, "alpha")
    assert _cli(env, project, "store", "list") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "store_path\tcanonical_id\tlinks\tsource"
    assert lines[1].split("\t")[:3] == [plan.store_path, "plugins/one/skills/alpha/SKILL.md", "1"]
    assert _cli(env, project, "store", "list", "--json") == 0
    (item,) = json.loads(capsys.readouterr().out)
    assert item["referrers"] == [
        {"projectRoot": str(project), "installPath": ".claude/skills/alpha"}
    ]

    _edit_source(env, "from the store\n")
    guide = _skill(project) / "references" / "guide.md"
    assert _cli(env, project, "store", "update", "--dry-run") == 0
    assert "would update\t" + plan.store_path in capsys.readouterr().out
    assert guide.read_text(encoding="utf-8") == "alpha guide\n"
    assert _cli(env, project, "store", "update", "alpha") == 0
    assert guide.read_text(encoding="utf-8") == "from the store\n"

    # Drift in the store stops the update unless forced.
    (plan.link_target / "SKILL.md").write_text("edited\n", encoding="utf-8")
    assert _cli(env, project, "store", "update") == 4
    assert _cli(env, project, "store", "update", "--force") == 0
    assert (plan.link_target / "SKILL.md").read_text(encoding="utf-8") != "edited\n"

    # gc keeps linked entries, then removes the one whose link is gone.
    capsys.readouterr()
    assert _cli(env, project, "store", "gc") == 0
    assert capsys.readouterr().out.strip() == "(nothing to collect)"
    # A record whose project path is no longer a link to the entry is stale. (A
    # fresh record with no path at all survives the one-hour grace period.)
    remove_link(_skill(project))
    _skill(project).mkdir()
    assert _cli(env, project, "store", "gc", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "would forget\t" in out and "would remove\t" + plan.store_path in out
    assert plan.link_target.is_dir()
    assert _cli(env, project, "store", "gc") == 0
    assert not plan.link_target.exists()
    assert store.list_entries() == ()


def test_store_update_refuses_a_selected_entry_from_another_source(
    env, tmp_path, make_repo, capsys
) -> None:
    _link(env, env["project"], "alpha")
    other = make_repo(tmp_path / "other-source")
    text = env["config_file"].read_text(encoding="utf-8")
    env["config_file"].write_text(
        text.replace(env["source"].root.as_posix(), other.as_posix()), encoding="utf-8"
    )
    assert _cli(env, env["project"], "store", "update", "alpha") == 4
    assert _cli(env, env["project"], "store", "update") == 0
    assert "another source" in capsys.readouterr().err


def test_config_show_prints_install_mode_and_store_path(env, capsys) -> None:
    assert main(["config", "show", "--config", str(env["config_file"])], cwd=env["project"]) == 0
    out = capsys.readouterr().out
    assert "install_mode: copy" in out
    assert f"store.path: {env['store'].root}" in out


def test_update_reports_an_unchanged_store_entry_without_refreshing_it(env, capsys) -> None:
    _link(env, env["project"], "alpha")
    capsys.readouterr()

    assert _update(env, env["project"], "alpha", "--dry-run") == 0
    assert capsys.readouterr().out == (
        "unchanged\tplugins/one/skills/alpha/SKILL.md\t.claude/skills/alpha\n"
    )
    assert _update(env, env["project"], "alpha") == 0
    assert capsys.readouterr().out.startswith("unchanged\t")

    _edit_source(env, "new guide\n")
    assert _update(env, env["project"], "alpha") == 0
    assert capsys.readouterr().out.startswith("update\t")
    guide = _skill(env["project"]) / "references" / "guide.md"
    assert guide.read_text(encoding="utf-8") == "new guide\n"


def test_remove_forgets_a_missing_link_and_leaves_its_referrer_to_gc(env, capsys) -> None:
    project, store = env["project"], env["store"]
    (plan,) = _link(env, project, "alpha")
    remove_link(_skill(project))

    assert main(["remove-skills", "alpha"], cwd=project) == 0
    assert "(directory missing)" in capsys.readouterr().out
    assert _entries(project) == []
    (store_entry,) = store.list_entries()
    assert [item.install_path for item in store_entry.referrers] == [".claude/skills/alpha"]
    result = store.collect_garbage(grace_seconds=0)
    assert [item.store_path for item in result.removed] == [plan.store_path]


def test_remove_keep_files_refuses_a_link_entry(env) -> None:
    project = env["project"]
    _link(env, project, "alpha")
    assert main(["remove-skills", "--keep-files", "alpha"], cwd=project) == 2
    assert is_link_like(_skill(project))
    assert len(_entries(project)) == 1


def test_update_points_a_missing_link_at_install_overwrite(env, capsys) -> None:
    project = env["project"]
    _link(env, project, "alpha")
    remove_link(_skill(project))

    assert _update(env, project, "--force") == 4
    assert "install-skills --overwrite" in capsys.readouterr().err
    assert _cli(env, project, "install-skills", "--overwrite", "alpha") == 0
    assert (_skill(project) / "SKILL.md").is_file()
    assert _update(env, project) == 0
