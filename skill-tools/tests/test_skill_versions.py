"""SKILL.md ``meta.version``: read by the catalog, recorded in manifest v4, shown by the CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from skill_tools.catalog import discover_catalog
from skill_tools.cli import main
from skill_tools.config import load_config
from skill_tools.feedback.versions import installed_skill_version
from skill_tools.install.plan import build_plan
from skill_tools.install.state import load_project_manifest, manifest_path
from skill_tools.install.store import Store
from skill_tools.install.store_links import install_links
from skill_tools.catalog import discover_bundles
from skill_tools.source import LocalSource

ALPHA_ID = "plugins/one/skills/alpha/SKILL.md"


def _alpha_document(meta: str | None, body: str = "# alpha\n") -> str:
    meta_block = f"meta:\n{meta}\n" if meta is not None else ""
    return f"---\nname: alpha\ndescription: Description for alpha\n{meta_block}---\n\n{body}"


def _write_alpha(source: Path, version: str | None, body: str = "# alpha\n") -> None:
    meta = None if version is None else f"  version: {version}"
    (source / "plugins" / "one" / "skills" / "alpha" / "SKILL.md").write_text(
        _alpha_document(meta, body), encoding="utf-8"
    )


def _drop_versions(root: Path, *, state_dir: Path | None = None) -> None:
    """Rewrite a manifest as an older skill-tools left it: v3, no versions."""

    path = manifest_path(root, state_dir=state_dir)
    raw = json.loads(path.read_text(encoding="utf-8"))
    for entry in raw["entries"]:
        entry.pop("version", None)
    raw["schemaVersion"] = 3
    path.write_text(json.dumps(raw), encoding="utf-8")


# --- catalog ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("meta", "expected"),
    [
        ("  version: 1.2.3", "1.2.3"),
        ('  version: " 2.0.0-beta "', "2.0.0-beta"),
        ("  version: 1.2", None),  # a YAML float, not a string
        ('  version: ""', None),
        ("  status: stable", None),
        (None, None),
    ],
)
def test_catalog_reads_meta_version_and_ignores_unusable_values(
    tmp_path: Path, make_repo, meta: str | None, expected: str | None
) -> None:
    source = make_repo(tmp_path / "source")
    (source / "plugins" / "one" / "skills" / "alpha" / "SKILL.md").write_text(
        _alpha_document(meta), encoding="utf-8"
    )

    records = {record.canonical_id: record for record in discover_catalog(LocalSource(source))}

    assert records[ALPHA_ID].version == expected
    assert records[ALPHA_ID].bundle.version == expected
    assert records["plugins/two/beta/SKILL.md"].version is None


# --- copies ----------------------------------------------------------------


@pytest.fixture
def copy_env(tmp_path: Path, make_repo, write_config):
    source = make_repo(tmp_path / "source")
    _write_alpha(source, "1.0.0")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    return source, project.resolve(), config


def _entry(project: Path, canonical_id: str = ALPHA_ID) -> dict:
    entries = load_project_manifest(project)["entries"]
    return next(entry for entry in entries if entry["canonicalId"] == canonical_id)


def test_install_and_installed_skills_show_the_version(copy_env, capsys) -> None:
    source, project, config = copy_env

    assert main(["skills", "install", "--config", str(config), "alpha", "beta"], cwd=project) == 0
    out = capsys.readouterr().out.splitlines()
    # A local source shows absolute paths; the version is one extra trailing column.
    assert [line.split("\t")[0] for line in out] == ["install", "install"]
    assert out[0].split("\t")[3:] == ["1.0.0"]
    assert len(out[1].split("\t")) == 3
    raw = json.loads(manifest_path(project).read_text(encoding="utf-8"))
    assert raw["schemaVersion"] == 4
    assert _entry(project)["version"] == "1.0.0"
    assert "version" not in _entry(project, "plugins/two/beta/SKILL.md")

    assert main(["skills", "installed"], cwd=project) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "canonical_id\ttarget\tinstall_path\tsource\tmode\tversion"
    versions = {line.split("\t")[0]: line.split("\t")[5] for line in lines[1:]}
    assert versions == {ALPHA_ID: "1.0.0", "plugins/two/beta/SKILL.md": "(none)"}

    assert main(["skills", "installed", "--json"], cwd=project) == 0
    entries = json.loads(capsys.readouterr().out)
    assert {entry.get("version") for entry in entries} == {"1.0.0", None}


def test_update_shows_the_version_change_or_a_missing_bump(copy_env, capsys) -> None:
    source, project, config = copy_env
    assert main(["skills", "install", "--config", str(config), "alpha"], cwd=project) == 0
    capsys.readouterr()

    _write_alpha(source, "1.1.0")
    assert main(["skills", "update", "--config", str(config)], cwd=project) == 0
    assert capsys.readouterr().out == (
        f"update\t{ALPHA_ID}\t.claude/skills/alpha\t1.0.0 -> 1.1.0\n  changed: SKILL.md\n"
    )
    assert _entry(project)["version"] == "1.1.0"

    _write_alpha(source, "1.1.0", body="# alpha, edited\n")
    assert main(["skills", "update", "--config", str(config)], cwd=project) == 0
    assert capsys.readouterr().out == (
        f"update\t{ALPHA_ID}\t.claude/skills/alpha\t1.1.0 (content changed, version not bumped)\n"
        "  changed: SKILL.md\n"
    )

    _write_alpha(source, None)
    assert main(["skills", "update", "--config", str(config)], cwd=project) == 0
    assert capsys.readouterr().out == (
        f"update\t{ALPHA_ID}\t.claude/skills/alpha\t1.1.0 -> (none)\n  changed: SKILL.md\n"
    )
    assert "version" not in _entry(project)


def test_update_records_the_version_of_an_unchanged_copy_without_touching_files(
    copy_env, capsys
) -> None:
    source, project, config = copy_env
    assert main(["skills", "install", "--config", str(config), "alpha"], cwd=project) == 0
    _drop_versions(project)
    installed = project / ".claude" / "skills" / "alpha" / "SKILL.md"
    before = installed.stat().st_mtime_ns
    capsys.readouterr()

    assert main(["skills", "update", "--config", str(config), "--dry-run"], cwd=project) == 0
    assert capsys.readouterr().out == f"unchanged\t{ALPHA_ID}\t.claude/skills/alpha\t1.0.0\n"
    assert json.loads(manifest_path(project).read_text(encoding="utf-8"))["schemaVersion"] == 3

    assert main(["skills", "update", "--config", str(config)], cwd=project) == 0
    assert capsys.readouterr().out == f"unchanged\t{ALPHA_ID}\t.claude/skills/alpha\t1.0.0\n"
    raw = json.loads(manifest_path(project).read_text(encoding="utf-8"))
    assert raw["schemaVersion"] == 4
    assert _entry(project)["version"] == "1.0.0"
    assert installed.stat().st_mtime_ns == before


# --- links -----------------------------------------------------------------


@pytest.fixture
def link_env(tmp_path: Path, make_repo, write_config):
    source_root = make_repo(tmp_path / "source")
    _write_alpha(source_root, "1.0.0")
    store_root = (tmp_path / "store").resolve()
    config_file = write_config(tmp_path / "cfg.yaml", source_root, tmp_path / "index.json")
    with config_file.open("a", encoding="utf-8") as stream:
        stream.write(f"store:\n  path: {store_root.as_posix()}\n")
    project = (tmp_path / "project").resolve()
    project.mkdir()
    return {
        "source_root": source_root,
        "config_file": config_file,
        "config": load_config(config_file),
        "store": Store(store_root),
        "project": project,
        "tmp": tmp_path,
    }


def _link_alpha(env, project: Path) -> None:
    source = LocalSource(env["source_root"])
    bundles = {bundle.name: bundle for bundle in discover_bundles(source)}
    plan = build_plan(project, (bundles["alpha"],), env["config"], False)
    install_links(env["store"], source, plan, project, overwrite=False)


def _store_entry(env) -> dict:
    (item,) = env["store"].list_entries()
    return item.entry


def test_link_entries_record_the_store_entry_version(link_env) -> None:
    env = link_env
    _link_alpha(env, env["project"])
    assert _store_entry(env)["version"] == "1.0.0"
    assert _entry(env["project"])["version"] == "1.0.0"

    # A second project linking the kept (not refreshed) store entry records what
    # the store holds, not the newer catalog version.
    _write_alpha(env["source_root"], "1.1.0")
    other = (env["tmp"] / "other").resolve()
    other.mkdir()
    _link_alpha(env, other)
    assert _store_entry(env)["version"] == "1.0.0"
    assert _entry(other)["version"] == "1.0.0"


def _rewrite_store_manifest(env, change) -> None:
    path = manifest_path(env["store"].root, state_dir=env["store"].state_dir)
    raw = json.loads(path.read_text(encoding="utf-8"))
    change(raw)
    path.write_text(json.dumps(raw), encoding="utf-8")


def test_installed_version_of_a_link_comes_from_the_store_record(link_env) -> None:
    env = link_env
    project = env["project"]
    source = LocalSource(env["source_root"])
    bundles = {bundle.name: bundle for bundle in discover_bundles(source)}
    plan = build_plan(project, (bundles["beta"], bundles["alpha"]), env["config"], False)
    install_links(env["store"], source, plan, project, overwrite=False)

    def change(raw) -> None:
        for entry in raw["entries"]:
            entry["version"] = "9.9.9" if entry["canonicalId"] == ALPHA_ID else "7.7.7"
            # The store path is matched without regard to case.
            parent = entry["destination"].upper()
            entry["destination"] = parent
            entry["installPath"] = f"{parent}/{entry['bundleName']}"

    _rewrite_store_manifest(env, change)

    assert installed_skill_version(ALPHA_ID, project) == "9.9.9"


@pytest.mark.parametrize("case", ["no-version", "no-record", "broken-manifest", "no-link"])
def test_installed_version_of_a_link_falls_back_to_the_project_entry(link_env, case: str) -> None:
    env = link_env
    project = env["project"]
    _link_alpha(env, project)
    store_manifest = manifest_path(env["store"].root, state_dir=env["store"].state_dir)

    if case == "no-version":
        _rewrite_store_manifest(env, lambda raw: raw["entries"][0].pop("version"))
    elif case == "no-record":
        _rewrite_store_manifest(env, lambda raw: raw.update(entries=[]))
    elif case == "broken-manifest":
        store_manifest.write_text("{not json", encoding="utf-8")
    else:
        _rewrite_store_manifest(env, lambda raw: raw["entries"][0].update(version="9.9.9"))
        (project / ".claude" / "skills" / "alpha").unlink()

    assert installed_skill_version(ALPHA_ID, project) == "1.0.0"


def test_installed_version_is_none_when_neither_record_has_one(link_env) -> None:
    env = link_env
    project = env["project"]
    _link_alpha(env, project)
    _drop_versions(project)
    _drop_versions(env["store"].root, state_dir=env["store"].state_dir)

    assert installed_skill_version(ALPHA_ID, project) is None


def test_update_of_a_link_records_versions_in_the_store_and_the_project(link_env, capsys) -> None:
    env = link_env
    project = env["project"]
    _link_alpha(env, project)
    _drop_versions(project)
    _drop_versions(env["store"].root, state_dir=env["store"].state_dir)
    update = ["skills", "update", "--config", str(env["config_file"])]
    capsys.readouterr()

    assert main(update, cwd=project) == 0
    assert capsys.readouterr().out == f"unchanged\t{ALPHA_ID}\t.claude/skills/alpha\t1.0.0\n"
    assert _store_entry(env)["version"] == "1.0.0"
    assert _entry(project)["version"] == "1.0.0"

    _write_alpha(env["source_root"], "1.1.0")
    assert main(update, cwd=project) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"update\t{ALPHA_ID}\t.claude/skills/alpha\t1.0.0 -> 1.1.0\t(shared: ")
    assert _store_entry(env)["version"] == "1.1.0"
    assert _entry(project)["version"] == "1.1.0"
