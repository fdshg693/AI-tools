from __future__ import annotations

import json
import shutil
import hashlib
from pathlib import Path, PurePosixPath

import pytest

from skill_tools.catalog import discover_bundles
from skill_tools.config import IndexConfig, SkillToolsConfig, SourceConfig, load_config
from skill_tools.fs_links import link_target
from skill_tools.install.store import Store
from skill_tools.install.store_links import install_links
from skill_tools.install.installer import execute_install
from skill_tools.install.plan import build_plan, resolve_install_target
from skill_tools.install.installer import execute_remove
from skill_tools.install.manifest import validate_manifest
from skill_tools.install.state import load_project_manifest
from skill_tools.install.transaction import recover_transaction
from skill_tools.models import ConfigError, InstallError, SkillBundle, SourceError
from skill_tools.source import LocalSource

DEFAULT_DESTINATION = ".claude/skills"


def _config(destinations: dict[str, str] | None = None) -> SkillToolsConfig:
    return SkillToolsConfig(
        source=SourceConfig(type="github"),
        index=IndexConfig(Path("unused.json")),
        destinations=destinations or {},
    )


def test_default_and_per_skill_destination(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    bundle = SkillBundle(
        canonical_id="plugins/one/skills/alpha/SKILL.md",
        name="alpha",
        directory=PurePosixPath("plugins/one/skills/alpha"),
        files=(PurePosixPath("SKILL.md"),),
    )
    assert resolve_install_target(project, bundle, _config()) == (
        project / DEFAULT_DESTINATION / "alpha"
    )
    (project / "skill-tools.yaml").write_text(
        "skills:\n  plugins/one/skills/alpha/SKILL.md:\n    destination: Docs\n",
        encoding="utf-8",
    )
    assert resolve_install_target(project, bundle, load_config(cwd=project)) == (
        project / "Docs" / "alpha"
    )


def test_staging_failure_preserves_existing_skill(tmp_path: Path, make_repo) -> None:
    source_root = make_repo(tmp_path / "source")
    source = LocalSource(source_root)
    bundles = discover_bundles(source)
    project = tmp_path / "project"
    target = project / ".claude" / "skills" / "alpha"
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text("old\n", encoding="utf-8")
    plan = build_plan(project, bundles, _config(), overwrite=True)

    class InterruptedSource:
        def read_file(self, path):
            if path.as_posix().endswith("beta/SKILL.md"):
                raise SourceError("network interrupted")
            return source.read_file(path)

    with pytest.raises(SourceError, match="network interrupted"):
        execute_install(InterruptedSource(), plan, project)
    assert (target / "SKILL.md").read_text(encoding="utf-8") == "old\n"


def test_unsafe_bundle_path_and_existing_skill_require_explicit_overwrite(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    unsafe = SkillBundle(
        canonical_id="id",
        name="unsafe",
        directory=PurePosixPath("skills/unsafe"),
        files=(PurePosixPath("../outside"),),
    )
    plan = build_plan(project, (unsafe,), _config(), overwrite=False)
    with pytest.raises(InstallError, match="unsafe"):
        execute_install(object(), plan, project)

    bundle = SkillBundle(
        canonical_id="id",
        name="existing",
        directory=PurePosixPath("skills/existing"),
        files=(PurePosixPath("SKILL.md"),),
    )
    (project / ".claude" / "skills" / "existing").mkdir(parents=True)
    with pytest.raises(InstallError, match="--overwrite"):
        build_plan(project, (bundle,), _config(), overwrite=False)


def test_policy_include_and_excludes_reach_staging(tmp_path: Path, make_repo) -> None:
    source_root = make_repo(tmp_path / "source")
    alpha = source_root / "plugins" / "one" / "skills" / "alpha"
    (alpha / ".env").write_text("SECRET=keep\n", encoding="utf-8")
    cache = alpha / "__pycache__"
    cache.mkdir()
    (cache / "module.pyc").write_bytes(b"cache")
    policy_dir = source_root / "tools" / "skill-tools"
    policy_dir.mkdir(parents=True)
    (policy_dir / ".skill-tools").write_text("include:\n  - .env\n", encoding="utf-8")

    source = LocalSource(source_root)
    project = tmp_path / "project"
    project.mkdir()
    plan = build_plan(project, discover_bundles(source), _config(), overwrite=True)
    execute_install(source, plan, project)

    alpha_target = project / DEFAULT_DESTINATION / "alpha"
    assert (alpha_target / ".env").read_text(encoding="utf-8") == "SECRET=keep\n"
    assert not (alpha_target / "__pycache__").exists()


def test_env_is_not_staged_without_include(tmp_path: Path, make_repo) -> None:
    source_root = make_repo(tmp_path / "source")
    (source_root / "plugins" / "one" / "skills" / "alpha" / ".env").write_text(
        "SECRET=drop\n", encoding="utf-8"
    )
    source = LocalSource(source_root)
    project = tmp_path / "project"
    project.mkdir()
    plan = build_plan(project, discover_bundles(source), _config(), overwrite=True)
    execute_install(source, plan, project)
    assert not (project / DEFAULT_DESTINATION / "alpha" / ".env").exists()


def test_overlapping_targets_are_rejected(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    first = SkillBundle(
        canonical_id="one/SKILL.md",
        name="same",
        directory=PurePosixPath("one"),
        files=(PurePosixPath("SKILL.md"),),
    )
    second = SkillBundle(
        canonical_id="two/SKILL.md",
        name="same",
        directory=PurePosixPath("two"),
        files=(PurePosixPath("SKILL.md"),),
    )
    with pytest.raises(InstallError, match="both replace"):
        build_plan(project, (first, second), _config(), overwrite=False)


def test_destination_escape_is_rejected(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    bundle = SkillBundle(
        canonical_id="id",
        name="alpha",
        directory=PurePosixPath("alpha"),
        files=(PurePosixPath("SKILL.md"),),
    )
    with pytest.raises(ConfigError):
        resolve_install_target(project, bundle, _config({"id": "../outside"}))


def test_install_cannot_overwrite_managed_metadata_directory(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    bundle = SkillBundle(
        canonical_id="id",
        name="alpha",
        directory=PurePosixPath("alpha"),
        files=(PurePosixPath("SKILL.md"),),
    )

    with pytest.raises(InstallError, match="managed metadata"):
        build_plan(project, (bundle,), _config({"id": ".skill-tools"}), overwrite=False)


def test_multi_target_install_creates_each_target_copy(tmp_path: Path, make_repo) -> None:
    source_root = make_repo(tmp_path / "source")
    source = LocalSource(source_root)
    bundles = (discover_bundles(source)[0],)
    project = tmp_path / "project"
    project.mkdir()
    config = _config()
    config = config.__class__(
        source=config.source,
        index=config.index,
        destinations=config.destinations,
        targets={"claude": ".claude/skills", "agents": ".agents/skills"},
    )

    plan = build_plan(project, bundles, config, overwrite=False, targets=("claude", "agents"))
    execute_install(source, plan, project)

    assert (project / ".claude" / "skills" / "alpha" / "SKILL.md").is_file()
    assert (project / ".agents" / "skills" / "alpha" / "SKILL.md").is_file()


def test_multi_target_preflight_rejects_case_insensitive_path_collision(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    config = _config()
    config = config.__class__(
        source=config.source,
        index=config.index,
        destinations=config.destinations,
        targets={"one": "Skills", "two": "skills"},
    )
    bundle = SkillBundle(
        canonical_id="id",
        name="alpha",
        directory=PurePosixPath("alpha"),
        files=(PurePosixPath("SKILL.md"),),
    )

    with pytest.raises(InstallError, match="both replace"):
        build_plan(project, (bundle,), config, overwrite=False, targets=("one", "two"))


def test_later_target_failure_rolls_back_earlier_target(tmp_path: Path, make_repo) -> None:
    source_root = make_repo(tmp_path / "source")
    source = LocalSource(source_root)
    bundle = discover_bundles(source)[0]
    project = tmp_path / "project"
    project.mkdir()
    config = _config()
    config = config.__class__(
        source=config.source,
        index=config.index,
        destinations=config.destinations,
        targets={"first": "first", "second": "second"},
    )
    plan = build_plan(project, (bundle,), config, overwrite=False, targets=("first", "second"))

    original_rename = Path.rename

    def fail_second_incoming(path: Path, target: Path):
        if target == project / "second" / "alpha":
            raise OSError("injected target failure")
        return original_rename(path, target)

    Path.rename = fail_second_incoming
    try:
        with pytest.raises(InstallError, match="injected target failure"):
            execute_install(source, plan, project)
    finally:
        Path.rename = original_rename

    assert not (project / "first" / "alpha").exists()


def test_execute_revalidates_destination_symlinks_under_lock(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    destination = project / "skills"
    destination.mkdir()
    bundle = SkillBundle(
        canonical_id="id",
        name="alpha",
        directory=PurePosixPath("alpha"),
        files=(PurePosixPath("SKILL.md"),),
    )
    plan = build_plan(project, (bundle,), _config({"id": "skills"}), overwrite=False)
    destination.rmdir()
    destination.symlink_to(outside, target_is_directory=True)

    with pytest.raises(ConfigError, match="outside the project"):
        execute_install(object(), plan, project)

    assert not (outside / "alpha").exists()


def test_successful_install_records_each_target_in_manifest(tmp_path: Path, make_repo) -> None:
    source_root = make_repo(tmp_path / "source")
    source = LocalSource(source_root)
    project = tmp_path / "project"
    project.mkdir()
    bundle = discover_bundles(source)[0]
    config = _config()
    config = config.__class__(
        source=config.source,
        index=config.index,
        destinations=config.destinations,
        targets={"claude": ".claude/skills", "agents": ".agents/skills"},
    )
    plan = build_plan(project, (bundle,), config, overwrite=False, targets=("claude", "agents"))

    execute_install(source, plan, project)

    manifest = load_project_manifest(project)
    assert len(manifest["entries"]) == 2
    assert {entry["target"] for entry in manifest["entries"]} == {"claude", "agents"}
    assert all(entry["files"]["SKILL.md"] for entry in manifest["entries"])


def test_interrupted_transaction_is_rolled_back_on_recovery(tmp_path: Path) -> None:
    from skill_tools.install.state import _journal_path
    from skill_tools.install.transaction import _write_journal

    project = tmp_path / "project"
    target = project / ".claude" / "skills" / "alpha"
    target.mkdir(parents=True)
    (target / "SKILL.md").write_bytes(b"new\n")
    journal = {
        "schemaVersion": 1,
        "phase": "applying",
        "manifestBefore": None,
        "operations": [
            {
                "target": ".claude/skills/alpha",
                "incoming": ".claude/skills/.alpha-incoming",
                "backup": ".claude/skills/.alpha-backup",
                "hadTarget": False,
                "replaced": False,
                "newFiles": {"SKILL.md": hashlib.sha256(b"new\n").hexdigest()},
            }
        ],
    }
    _write_journal(_journal_path(project), journal)

    recover_transaction(project)

    assert not target.exists()
    assert not _journal_path(project).exists()


def test_manifest_write_failure_rolls_back_installed_directories(
    tmp_path: Path, make_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    from skill_tools.install import installer

    source = LocalSource(make_repo(tmp_path / "source"))
    project = tmp_path / "project"
    project.mkdir()
    plan = build_plan(project, (discover_bundles(source)[0],), _config(), overwrite=False)

    def fail_write(*args, **kwargs):
        raise InstallError("manifest write failed")

    monkeypatch.setattr(installer, "write_manifest", fail_write)
    with pytest.raises(InstallError, match="manifest write failed"):
        execute_install(source, plan, project)

    assert not (project / DEFAULT_DESTINATION / "alpha").exists()
    assert not (project / ".skill-tools" / "manifest.json").exists()
    assert not (project / ".skill-tools" / "transaction.json").exists()


def test_remove_manifest_write_failure_restores_managed_directory(
    tmp_path: Path, make_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    from skill_tools.install import installer

    source = LocalSource(make_repo(tmp_path / "source"))
    project = tmp_path / "project"
    project.mkdir()
    plan = build_plan(project, (discover_bundles(source)[0],), _config(), overwrite=False)
    execute_install(source, plan, project)
    target = project / DEFAULT_DESTINATION / "alpha"
    entries = tuple(load_project_manifest(project)["entries"])

    def fail_write(*args, **kwargs):
        raise InstallError("manifest write failed")

    monkeypatch.setattr(installer, "write_manifest", fail_write)
    with pytest.raises(InstallError, match="manifest write failed"):
        execute_remove(project, entries)

    assert (target / "SKILL.md").is_file()
    assert len(load_project_manifest(project)["entries"]) == 1
    assert not (project / ".skill-tools" / "transaction.json").exists()


def _install_two(tmp_path: Path, make_repo) -> tuple[Path, tuple[dict, ...]]:
    source = LocalSource(make_repo(tmp_path / "source"))
    project = tmp_path / "project"
    project.mkdir()
    bundles = tuple(sorted(discover_bundles(source), key=lambda bundle: bundle.name))[:2]
    execute_install(source, build_plan(project, bundles, _config(), overwrite=False), project)
    entries = tuple(
        sorted(load_project_manifest(project)["entries"], key=lambda entry: entry["bundleName"])
    )
    return project, entries


def test_remove_forgets_only_entries_planned_as_missing(tmp_path: Path, make_repo) -> None:
    project, (alpha, beta) = _install_two(tmp_path, make_repo)
    shutil.rmtree(project / alpha["installPath"])

    # Not planned as missing: the vanished directory still stops the removal.
    with pytest.raises(InstallError, match="missing"):
        execute_remove(project, (alpha, beta))
    assert len(load_project_manifest(project)["entries"]) == 2

    # Planned as missing, but it reappeared: nothing changes either.
    (project / alpha["installPath"]).mkdir()
    with pytest.raises(InstallError, match="reappeared"):
        execute_remove(project, (alpha, beta), missing=[alpha["installPath"]])
    assert len(load_project_manifest(project)["entries"]) == 2
    assert (project / beta["installPath"] / "SKILL.md").is_file()

    (project / alpha["installPath"]).rmdir()
    execute_remove(project, (alpha, beta), missing=[alpha["installPath"]])
    assert load_project_manifest(project)["entries"] == []
    assert not (project / beta["installPath"]).exists()


def test_failed_remove_restores_both_forgotten_and_removed_entries(
    tmp_path: Path, make_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    from skill_tools.install import installer

    project, (alpha, beta) = _install_two(tmp_path, make_repo)
    shutil.rmtree(project / alpha["installPath"])

    def fail_write(*args, **kwargs):
        raise InstallError("manifest write failed")

    monkeypatch.setattr(installer, "write_manifest", fail_write)
    with pytest.raises(InstallError, match="manifest write failed"):
        execute_remove(project, (alpha, beta), missing=[alpha["installPath"]])

    assert len(load_project_manifest(project)["entries"]) == 2
    assert (project / beta["installPath"] / "SKILL.md").is_file()
    assert not (project / ".skill-tools" / "transaction.json").exists()


def test_remove_first_recovers_an_interrupted_transaction(tmp_path: Path, make_repo) -> None:
    project, (alpha, beta) = _install_two(tmp_path, make_repo)
    manifest_file = project / ".skill-tools" / "manifest.json"
    before = manifest_file.read_text(encoding="utf-8")
    journal = {
        "schemaVersion": 1,
        "phase": "applying",
        "manifestBefore": before,
        "operations": [],
    }
    (project / ".skill-tools" / "transaction.json").write_text(
        json.dumps(journal), encoding="utf-8"
    )
    manifest_file.write_text(json.dumps({**json.loads(before), "entries": []}), encoding="utf-8")

    execute_remove(project, (alpha,))

    assert load_project_manifest(project)["entries"] == [beta]
    assert not (project / alpha["installPath"]).exists()
    assert (project / beta["installPath"] / "SKILL.md").is_file()
    assert not (project / ".skill-tools" / "transaction.json").exists()


def _record_journal_at_manifest_write(project: Path, monkeypatch: pytest.MonkeyPatch) -> list:
    from skill_tools.install import installer

    seen: list = []
    original = installer.write_manifest

    def recording_write(*args, **kwargs):
        journal_file = project / ".skill-tools" / "transaction.json"
        seen.append(json.loads(journal_file.read_text(encoding="utf-8")))
        return original(*args, **kwargs)

    monkeypatch.setattr(installer, "write_manifest", recording_write)
    return seen


def test_remove_journals_each_moved_directory(
    tmp_path: Path, make_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, entries = _install_two(tmp_path, make_repo)
    before = (project / ".skill-tools" / "manifest.json").read_text(encoding="utf-8")
    seen = _record_journal_at_manifest_write(project, monkeypatch)

    execute_remove(project, entries)

    (journal,) = seen
    assert list(journal) == ["schemaVersion", "phase", "manifestBefore", "operations"]
    assert journal["schemaVersion"] == 1
    assert journal["phase"] == "applying"
    assert journal["manifestBefore"] == before
    assert sorted(operation["target"] for operation in journal["operations"]) == [
        ".claude/skills/alpha",
        ".claude/skills/beta",
    ]
    for operation in journal["operations"]:
        assert operation["hadTarget"] is True
        assert operation["replaced"] is True
        assert operation["newFiles"] == {}
    assert not (project / ".skill-tools" / "transaction.json").exists()
    assert list((project / ".claude" / "skills").iterdir()) == []


def _install_link(tmp_path: Path, make_repo) -> tuple[Path, dict]:
    source = LocalSource(make_repo(tmp_path / "source"))
    project = (tmp_path / "project").resolve()
    project.mkdir()
    bundles = tuple(bundle for bundle in discover_bundles(source) if bundle.name == "alpha")
    plan = build_plan(project, bundles, _config(), False)
    store = Store((tmp_path / "store").resolve())
    install_links(store, source, plan, project, overwrite=False)
    (entry,) = load_project_manifest(project)["entries"]
    return project, entry


def test_remove_journals_a_link_operation(
    tmp_path: Path, make_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, entry = _install_link(tmp_path, make_repo)
    link = project / ".claude" / "skills" / "alpha"
    pointed_at = link_target(link)
    seen = _record_journal_at_manifest_write(project, monkeypatch)

    execute_remove(project, (entry,))

    (journal,) = seen
    assert journal["schemaVersion"] == 4
    (operation,) = journal["operations"]
    backup = operation.pop("backup")
    assert backup.startswith(".claude/skills/.alpha.skill-tools-backup-")
    assert operation == {
        "kind": "link",
        "target": ".claude/skills/alpha",
        "linkTarget": str(pointed_at),
        "hadTarget": True,
        "replaced": True,
    }
    assert list((project / ".claude" / "skills").iterdir()) == []
    assert (pointed_at / "SKILL.md").is_file()


def test_remove_keep_files_refuses_a_link_entry(tmp_path: Path, make_repo) -> None:
    project, entry = _install_link(tmp_path, make_repo)

    with pytest.raises(InstallError) as caught:
        execute_remove(project, (entry,), keep_files=True)

    assert str(caught.value) == (
        "--keep-files cannot be used with a link entry: .claude/skills/alpha"
    )
    assert load_project_manifest(project)["entries"] == [entry]
    assert not (project / ".skill-tools" / "transaction.json").exists()


def test_remove_backup_cleanup_failure_finishes_the_committed_removal(
    tmp_path: Path, make_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, (alpha, beta) = _install_two(tmp_path, make_repo)
    original = shutil.rmtree
    calls: list = []

    def fail_once(path, *args, **kwargs):
        calls.append(path)
        if len(calls) == 1:
            raise OSError("injected cleanup failure")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", fail_once)
    with pytest.raises(InstallError) as caught:
        execute_remove(project, (alpha,))

    assert str(caught.value) == (
        "could not remove managed skill directory: injected cleanup failure"
    )
    assert load_project_manifest(project)["entries"] == [beta]
    assert [path.name for path in (project / ".claude" / "skills").iterdir()] == ["beta"]
    assert not (project / ".skill-tools" / "transaction.json").exists()


def test_remove_reraises_an_unexpected_error_after_rollback(
    tmp_path: Path, make_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    from skill_tools.install import installer

    project, (alpha, beta) = _install_two(tmp_path, make_repo)

    def fail_write(*args, **kwargs):
        raise RuntimeError("unexpected failure")

    monkeypatch.setattr(installer, "write_manifest", fail_write)
    with pytest.raises(RuntimeError, match="unexpected failure"):
        execute_remove(project, (alpha, beta))

    assert len(load_project_manifest(project)["entries"]) == 2
    assert (project / alpha["installPath"] / "SKILL.md").is_file()
    assert (project / beta["installPath"] / "SKILL.md").is_file()
    assert not (project / ".skill-tools" / "transaction.json").exists()


def test_remove_reports_when_recovery_also_fails(
    tmp_path: Path, make_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    from skill_tools.install import installer

    project, (alpha, _beta) = _install_two(tmp_path, make_repo)
    failure = InstallError("manifest write failed")

    def fail_write(*args, **kwargs):
        # Lose the backup so that the rollback cannot restore the directory.
        (backup,) = (project / ".claude" / "skills").glob(".alpha.skill-tools-backup-*")
        shutil.rmtree(backup)
        raise failure

    monkeypatch.setattr(installer, "write_manifest", fail_write)
    with pytest.raises(InstallError) as caught:
        execute_remove(project, (alpha,))

    assert str(caught.value).startswith(
        "manifest write failed; transaction recovery stopped: "
        "interrupted transaction backup is missing; refusing cleanup: "
    )
    assert caught.value.__cause__ is failure
    assert (project / ".skill-tools" / "transaction.json").is_file()


def test_remove_refuses_entries_that_left_the_manifest(tmp_path: Path, make_repo) -> None:
    project, (alpha, beta) = _install_two(tmp_path, make_repo)
    execute_remove(project, (alpha,))

    with pytest.raises(InstallError) as caught:
        execute_remove(project, (alpha, beta))

    assert str(caught.value) == "managed manifest changed before remove; refusing changes"
    assert load_project_manifest(project)["entries"] == [beta]
    assert (project / beta["installPath"] / "SKILL.md").is_file()


def test_remove_keep_files_leaves_the_directory_unchecked(tmp_path: Path, make_repo) -> None:
    project, (alpha, beta) = _install_two(tmp_path, make_repo)
    skill = project / alpha["installPath"] / "SKILL.md"
    skill.write_text("edited\n", encoding="utf-8")

    execute_remove(project, (alpha,), keep_files=True)

    assert skill.read_text(encoding="utf-8") == "edited\n"
    assert [entry["bundleName"] for entry in load_project_manifest(project)["entries"]] == [
        beta["bundleName"]
    ]


def _manifest_entry(**changes: object) -> dict:
    return {
        "canonicalId": "repo/alpha",
        "bundleName": "alpha",
        "target": None,
        "destination": ".claude/skills",
        "installPath": ".claude/skills/alpha",
        "source": {"type": "local", "path": "src"},
        "files": {"SKILL.md": "a" * 64},
        **changes,
    }


def _hook_entry(**changes: object) -> dict:
    return {
        "hookId": "guard",
        "agent": "claude",
        "installDir": ".claude/hooks/guard",
        "files": {"run.py": "b" * 64},
        "seedFiles": ["config.yaml"],
        "registrations": [
            {
                "file": ".claude/settings.json",
                "event": "PreToolUse",
                "matcher": None,
                "sha256": "c" * 64,
            }
        ],
        "source": {"type": "local", "path": "src"},
        **changes,
    }


def _manifest(entries: list | None = None, hooks: list | None = None) -> dict:
    return {"schemaVersion": 4, "entries": entries or [], "hooks": hooks or []}


def test_manifest_returns_valid_skill_and_hook_entries() -> None:
    validated = validate_manifest(_manifest([_manifest_entry()], [_hook_entry()]))

    assert validated == _manifest([_manifest_entry(mode="copy")], [_hook_entry()])


@pytest.mark.parametrize("directory", ["a/.skill-tools", ".skill-tools-x"])
def test_manifest_reserves_only_the_first_path_part(directory: str) -> None:
    entry = _manifest_entry(destination=directory, installPath=f"{directory}/alpha")
    hook = _hook_entry(installDir=directory)

    validated = validate_manifest(_manifest([entry], [hook]))

    assert validated["entries"][0]["installPath"] == f"{directory}/alpha"
    assert validated["hooks"][0]["installDir"] == directory


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (
            {"destination": ".skill-tools", "installPath": ".skill-tools/alpha"},
            "managed install path overlaps skill-tools metadata",
        ),
        (
            {"destination": "other", "installPath": ".Skill-Tools/beta"},
            "managed install path overlaps skill-tools metadata",
        ),
        (
            {"installPath": ".claude/skills/beta"},
            "managed manifest install path does not match its destination and bundle",
        ),
        (
            {"destination": ".claude/other"},
            "managed manifest install path does not match its destination and bundle",
        ),
        (
            {"destination": "", "installPath": ".skill-tools/alpha"},
            "managed manifest has an invalid destination path",
        ),
        (
            {"installPath": None},
            "managed manifest has an invalid install path",
        ),
        (
            {"destination": ".", "installPath": ".skill-tools/alpha"},
            "managed manifest destination path must stay inside the install root: '.'",
        ),
    ],
)
def test_manifest_rejects_bad_install_paths(changes: dict, message: str) -> None:
    with pytest.raises(InstallError) as caught:
        validate_manifest(_manifest([_manifest_entry(**changes)]))

    assert str(caught.value) == message


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (
            {"installDir": ".skill-tools"},
            "managed hook install directory overlaps skill-tools metadata",
        ),
        (
            {"installDir": ".Skill-Tools/x", "files": {}},
            "managed hook install directory overlaps skill-tools metadata",
        ),
        (
            {"installDir": "../x", "files": {}},
            "managed manifest hook install path must stay inside the install root: '../x'",
        ),
        ({"hookId": ""}, "managed manifest hook entry has an invalid hookId"),
        ({"agent": None}, "managed manifest hook entry has an invalid agent"),
        ({"extra": 1}, "managed manifest contains an invalid hook entry"),
        ({"files": {}}, "managed manifest hook entry has an invalid files mapping"),
        ({"files": []}, "managed manifest hook entry has an invalid files mapping"),
        ({"seedFiles": None}, "managed manifest hook entry has an invalid seedFiles list"),
        (
            {"registrations": None},
            "managed manifest hook entry has an invalid registrations list",
        ),
    ],
)
def test_manifest_rejects_bad_hook_entries(changes: dict, message: str) -> None:
    with pytest.raises(InstallError) as caught:
        validate_manifest(_manifest(hooks=[_hook_entry(**changes)]))

    assert str(caught.value) == message
