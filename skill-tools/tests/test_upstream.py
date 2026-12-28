"""`skills upstream`: write files edited at the install location back to the local source."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

from skill_tools.cli import main
from skill_tools.config import events_path
from skill_tools.install.state import load_project_manifest

ALPHA_ID = "plugins/one/skills/alpha/SKILL.md"
ALPHA_DIR = Path("plugins/one/skills/alpha")
INSTALLED = Path(".claude/skills/alpha")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def env(tmp_path: Path, make_repo, write_config):
    source = make_repo(tmp_path / "source")
    project = (tmp_path / "project").resolve()
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    assert main(["skills", "install", "--config", str(config), "alpha"], cwd=project) == 0
    return source.resolve(), project, config


def _upstream(config: Path, cwd: Path, *argv: str) -> int:
    return main(["skills", "upstream", "--config", str(config), *argv], cwd=cwd)


def _files(project: Path) -> dict[str, str]:
    [entry] = load_project_manifest(project)["entries"]
    return entry["files"]


def _installed(project: Path) -> Path:
    return project / INSTALLED


def test_file_changed_only_here_is_written_back(env, capsys) -> None:
    source, project, config = env
    (_installed(project) / "references" / "guide.md").write_text("better\n", encoding="utf-8")

    assert _upstream(config, project, "alpha") == 0

    out = capsys.readouterr().out
    assert f"write\t{ALPHA_ID}\treferences/guide.md" in out
    assert (source / ALPHA_DIR / "references" / "guide.md").read_text("utf-8") == "better\n"
    assert _files(project)["references/guide.md"] == _sha(b"better\n")
    # Nothing has drifted any more.
    assert main(["skills", "update", "--config", str(config), "--dry-run"], cwd=project) == 0
    assert "unchanged" in capsys.readouterr().out


def test_dry_run_writes_nothing(env, capsys) -> None:
    source, project, config = env
    (_installed(project) / "references" / "guide.md").write_text("better\n", encoding="utf-8")
    before = _files(project)

    assert _upstream(config, project, "--dry-run", "alpha") == 0

    assert "would write" in capsys.readouterr().out
    assert (source / ALPHA_DIR / "references" / "guide.md").read_text("utf-8") == "alpha guide\n"
    assert _files(project) == before


def test_unchanged_install_reports_unchanged(env, capsys) -> None:
    _, project, config = env

    assert _upstream(config, project, "alpha") == 0

    assert f"unchanged\t{ALPHA_ID}" in capsys.readouterr().out


def test_source_only_change_is_left_for_update(env, capsys) -> None:
    source, project, config = env
    (source / ALPHA_DIR / "references" / "guide.md").write_text("upstream\n", encoding="utf-8")
    before = _files(project)

    assert _upstream(config, project, "alpha") == 0

    assert f"unchanged\t{ALPHA_ID}" in capsys.readouterr().out
    assert _files(project) == before


def test_already_equal_file_is_only_recorded(env, capsys) -> None:
    source, project, config = env
    (_installed(project) / "references" / "guide.md").write_text("same\n", encoding="utf-8")
    (source / ALPHA_DIR / "references" / "guide.md").write_text("same\n", encoding="utf-8")

    assert _upstream(config, project, "alpha") == 0

    assert f"same\t{ALPHA_ID}\treferences/guide.md" in capsys.readouterr().out
    assert _files(project)["references/guide.md"] == _sha(b"same\n")


def test_change_on_both_sides_is_a_conflict_and_writes_nothing(env, capsys) -> None:
    source, project, config = env
    installed = _installed(project)
    (installed / "references" / "guide.md").write_text("mine\n", encoding="utf-8")
    (installed / "SKILL.md").write_text(
        (installed / "SKILL.md").read_text("utf-8") + "more\n", encoding="utf-8"
    )
    (source / ALPHA_DIR / "references" / "guide.md").write_text("theirs\n", encoding="utf-8")
    original_skill = (source / ALPHA_DIR / "SKILL.md").read_bytes()
    before = _files(project)

    assert _upstream(config, project, "alpha") == 4

    err = capsys.readouterr().err
    assert "conflict:" in err and "references/guide.md" in err
    assert (source / ALPHA_DIR / "references" / "guide.md").read_text("utf-8") == "theirs\n"
    # The non-conflicting SKILL.md is not written either: all or nothing.
    assert (source / ALPHA_DIR / "SKILL.md").read_bytes() == original_skill
    assert _files(project) == before


def test_force_writes_the_installed_version_over_a_conflict(env, capsys) -> None:
    source, project, config = env
    (_installed(project) / "references" / "guide.md").write_text("mine\n", encoding="utf-8")
    (source / ALPHA_DIR / "references" / "guide.md").write_text("theirs\n", encoding="utf-8")

    assert _upstream(config, project, "--force", "alpha") == 0

    assert (source / ALPHA_DIR / "references" / "guide.md").read_text("utf-8") == "mine\n"


def test_file_gone_from_source_is_a_conflict_and_force_recreates_it(env, capsys) -> None:
    source, project, config = env
    (_installed(project) / "references" / "guide.md").write_text("mine\n", encoding="utf-8")
    (source / ALPHA_DIR / "references" / "guide.md").unlink()

    assert _upstream(config, project, "alpha") == 4
    assert "gone from the source" in capsys.readouterr().err
    assert not (source / ALPHA_DIR / "references" / "guide.md").exists()

    assert _upstream(config, project, "--force", "alpha") == 0
    assert (source / ALPHA_DIR / "references" / "guide.md").read_text("utf-8") == "mine\n"


def test_deleted_file_is_skipped_by_default(env, capsys) -> None:
    source, project, config = env
    (_installed(project) / "references" / "guide.md").unlink()

    assert _upstream(config, project, "alpha") == 0

    assert "references/guide.md: deleted here" in capsys.readouterr().err
    assert (source / ALPHA_DIR / "references" / "guide.md").exists()
    assert "references/guide.md" in _files(project)


def test_include_deleted_deletes_from_source_and_record(env, capsys) -> None:
    source, project, config = env
    (_installed(project) / "references" / "guide.md").unlink()

    assert _upstream(config, project, "--include-deleted", "alpha") == 0

    assert f"delete\t{ALPHA_ID}\treferences/guide.md" in capsys.readouterr().out
    assert not (source / ALPHA_DIR / "references" / "guide.md").exists()
    assert set(_files(project)) == {"SKILL.md"}
    assert main(["skills", "update", "--config", str(config), "--dry-run"], cwd=project) == 0


def test_include_deleted_conflicts_when_source_changed(env, capsys) -> None:
    source, project, config = env
    (_installed(project) / "references" / "guide.md").unlink()
    (source / ALPHA_DIR / "references" / "guide.md").write_text("theirs\n", encoding="utf-8")

    assert _upstream(config, project, "--include-deleted", "alpha") == 4
    assert (source / ALPHA_DIR / "references" / "guide.md").exists()


def test_new_file_needs_include_new(env, capsys) -> None:
    source, project, config = env
    (_installed(project) / "notes.md").write_text("new\n", encoding="utf-8")

    assert _upstream(config, project, "alpha") == 0
    assert "notes.md: new file" in capsys.readouterr().err
    assert not (source / ALPHA_DIR / "notes.md").exists()

    assert _upstream(config, project, "--include-new", "alpha") == 0
    assert f"add\t{ALPHA_ID}\tnotes.md" in capsys.readouterr().out
    assert (source / ALPHA_DIR / "notes.md").read_text("utf-8") == "new\n"
    assert _files(project)["notes.md"] == _sha(b"new\n")
    # The source bundle now has the file too: the next update finds nothing to do.
    assert main(["skills", "update", "--config", str(config)], cwd=project) == 0
    assert "unchanged" in capsys.readouterr().out


def test_include_new_skips_policy_excluded_files(env, capsys) -> None:
    source, project, config = env
    installed = _installed(project)
    (installed / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (installed / "__pycache__").mkdir()
    (installed / "__pycache__" / "x.pyc").write_bytes(b"cache")

    assert _upstream(config, project, "--include-new", "alpha") == 0

    assert not (source / ALPHA_DIR / ".env").exists()
    assert not (source / ALPHA_DIR / "__pycache__").exists()


def test_include_new_skips_files_git_ignores_in_source(env, capsys) -> None:
    source, project, config = env
    if shutil.which("git") is None:
        pytest.skip("git is not available")
    subprocess.run(["git", "init", "-q", str(source)], check=True)
    (source / ".gitignore").write_text("*.log\n", encoding="utf-8")
    (_installed(project) / "run.log").write_text("log\n", encoding="utf-8")

    assert _upstream(config, project, "--include-new", "alpha") == 0

    assert "run.log: ignored by git" in capsys.readouterr().err
    assert not (source / ALPHA_DIR / "run.log").exists()


def test_new_file_differing_from_source_file_is_a_conflict(env, capsys) -> None:
    source, project, config = env
    (_installed(project) / "notes.md").write_text("mine\n", encoding="utf-8")
    (source / ALPHA_DIR / "notes.md").write_text("theirs\n", encoding="utf-8")

    assert _upstream(config, project, "--include-new", "alpha") == 4


def test_after_upstream_update_takes_source_only_changes(env, capsys) -> None:
    source, project, config = env
    (_installed(project) / "SKILL.md").write_text(
        (_installed(project) / "SKILL.md").read_text("utf-8") + "fixed here\n", encoding="utf-8"
    )
    (source / ALPHA_DIR / "references" / "guide.md").write_text("upstream\n", encoding="utf-8")

    assert _upstream(config, project, "alpha") == 0
    assert main(["skills", "update", "--config", str(config)], cwd=project) == 0

    assert "drift" not in capsys.readouterr().err
    guide = _installed(project) / "references" / "guide.md"
    assert guide.read_text("utf-8") == "upstream\n"
    assert "fixed here" in (_installed(project) / "SKILL.md").read_text("utf-8")


def test_missing_install_directory_exits_4(env, capsys) -> None:
    _, project, config = env
    shutil.rmtree(_installed(project))

    assert _upstream(config, project, "alpha") == 4
    assert _upstream(config, project, "--all") == 0
    assert "installed directory is gone" in capsys.readouterr().err


def test_skill_gone_from_catalog_exits_2(env, capsys) -> None:
    source, project, config = env
    (_installed(project) / "SKILL.md").write_text("edited\n", encoding="utf-8")
    shutil.move(source / ALPHA_DIR, source / "plugins" / "one" / "skills" / "renamed")
    renamed = source / "plugins" / "one" / "skills" / "renamed" / "SKILL.md"
    renamed.write_text(renamed.read_text("utf-8").replace("alpha", "renamed"), "utf-8")

    assert _upstream(config, project, "alpha") == 2
    assert not (source / ALPHA_DIR).exists()


def test_other_source_exits_3(env, tmp_path, make_repo, write_config, capsys) -> None:
    _, project, _ = env
    other = make_repo(tmp_path / "other")
    other_config = write_config(tmp_path / "other.yaml", other, tmp_path / "index2.json")

    assert _upstream(other_config, project, "alpha") == 3


def test_needs_names_or_all(env) -> None:
    _, project, config = env

    assert _upstream(config, project) == 2
    assert _upstream(config, project, "--all", "alpha") == 2


def test_upstream_is_not_an_event(env) -> None:
    _, project, config = env
    (_installed(project) / "SKILL.md").write_text("edited\n", encoding="utf-8")
    before = events_path().read_text("utf-8") if events_path().exists() else ""

    assert _upstream(config, project, "alpha") == 0

    after = events_path().read_text("utf-8") if events_path().exists() else ""
    assert after == before


def test_global_scope(tmp_path, isolated_home, make_repo, write_config, capsys) -> None:
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    base = ["--config", str(config), "--global"]
    assert main(["skills", "install", *base, "alpha"], cwd=elsewhere) == 0
    installed = isolated_home["home"] / ".claude" / "skills" / "alpha"
    (installed / "references" / "guide.md").write_text("global fix\n", encoding="utf-8")

    assert main(["skills", "upstream", *base, "alpha"], cwd=elsewhere) == 0

    assert (source / ALPHA_DIR / "references" / "guide.md").read_text("utf-8") == "global fix\n"
    [entry] = load_project_manifest(isolated_home["home"], state_dir=isolated_home["state"])[
        "entries"
    ]
    assert entry["files"]["references/guide.md"] == _sha(b"global fix\n")


def test_failed_write_restores_the_source(env, monkeypatch, capsys) -> None:
    source, project, config = env
    installed = _installed(project)
    (installed / "SKILL.md").write_text("edited skill\n", encoding="utf-8")
    (installed / "references" / "guide.md").write_text("edited guide\n", encoding="utf-8")
    original = (source / ALPHA_DIR / "SKILL.md").read_bytes()
    before = _files(project)

    import skill_tools.cli.skills_upstream as module

    def broken(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(module, "write_manifest", broken)

    assert _upstream(config, project, "alpha") == 4

    assert "restored" in capsys.readouterr().err
    assert (source / ALPHA_DIR / "SKILL.md").read_bytes() == original
    assert (source / ALPHA_DIR / "references" / "guide.md").read_text("utf-8") == "alpha guide\n"
    assert _files(project) == before


def test_file_restored_by_include_is_not_written_back(
    tmp_path, make_repo, write_config, capsys
) -> None:
    source = make_repo(tmp_path / "source")
    policy_dir = source / "tools" / "skill-tools"
    policy_dir.mkdir(parents=True)
    (policy_dir / ".skill-tools").write_text("include:\n  - .env\n", encoding="utf-8")
    (source / ALPHA_DIR / ".env").write_text("KEY=placeholder\n", encoding="utf-8")
    project = (tmp_path / "project").resolve()
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    assert main(["skills", "install", "--config", str(config), "alpha"], cwd=project) == 0
    assert ".env" in _files(project)
    (_installed(project) / ".env").write_text("KEY=real\n", encoding="utf-8")

    assert _upstream(config, project, "alpha") == 0

    assert ".env: restored by include" in capsys.readouterr().err
    assert (source / ALPHA_DIR / ".env").read_text("utf-8") == "KEY=placeholder\n"


@pytest.fixture
def linked(tmp_path: Path, make_repo, write_config):
    """Two projects linking alpha to the same store entry."""

    source = make_repo(tmp_path / "source")
    store = (tmp_path / "store").resolve()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    with config.open("a", encoding="utf-8") as stream:
        stream.write(f"store:\n  path: {store.as_posix()}\n")
    projects = []
    for name in ("project", "other"):
        project = (tmp_path / name).resolve()
        project.mkdir()
        argv = ["skills", "install", "--config", str(config), "--mode", "link", "alpha"]
        assert main(argv, cwd=project) == 0
        projects.append(project)
    return source.resolve(), store, config, projects


def _store_files(store: Path) -> dict[str, str]:
    [entry] = load_project_manifest(store, state_dir=store / ".skill-tools")["entries"]
    return entry["files"]


def test_link_entry_is_written_back_and_the_store_re_recorded(linked, capsys) -> None:
    source, store, config, (project, other) = linked
    [project_entry] = load_project_manifest(project)["entries"]
    (_installed(project) / "references" / "guide.md").write_text("better\n", encoding="utf-8")

    assert _upstream(config, project, "alpha") == 0

    assert f"write\t{ALPHA_ID}\treferences/guide.md" in capsys.readouterr().out
    assert (source / ALPHA_DIR / "references" / "guide.md").read_text("utf-8") == "better\n"
    assert _store_files(store)["references/guide.md"] == _sha(b"better\n")
    # The project's own entry (a link with no files) is left as it was.
    assert load_project_manifest(project)["entries"] == [project_entry]
    # Neither the store nor any linking project sees drift any more.
    for cwd in (project, other):
        assert main(["skills", "update", "--config", str(config), "alpha"], cwd=cwd) == 0
    assert main(["store", "update", "--config", str(config)], cwd=project) == 0
    assert (_installed(other) / "references" / "guide.md").read_text("utf-8") == "better\n"


def test_link_entry_conflict_writes_nothing(linked, capsys) -> None:
    source, store, config, (project, _) = linked
    before = _store_files(store)
    (_installed(project) / "references" / "guide.md").write_text("here\n", encoding="utf-8")
    (source / ALPHA_DIR / "references" / "guide.md").write_text("there\n", encoding="utf-8")

    assert _upstream(config, project, "alpha") == 4

    assert "conflict: " in capsys.readouterr().err
    assert (source / ALPHA_DIR / "references" / "guide.md").read_text("utf-8") == "there\n"
    assert _store_files(store) == before


def test_failed_store_record_restores_the_source(linked, monkeypatch, capsys) -> None:
    from skill_tools.install.store import Store

    source, store, config, (project, _) = linked
    before = _store_files(store)
    (_installed(project) / "references" / "guide.md").write_text("better\n", encoding="utf-8")

    def fail(self, manifest, files):
        raise OSError("store file in use")

    monkeypatch.setattr(Store, "record_files_locked", fail)

    assert _upstream(config, project, "alpha") == 4

    assert "source was restored" in capsys.readouterr().err
    assert (source / ALPHA_DIR / "references" / "guide.md").read_text("utf-8") == "alpha guide\n"
    assert _store_files(store) == before


def _git_apply_check(source: Path, patch: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(source), "apply", "--check", str(patch)],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def git_source(env):
    if shutil.which("git") is None:
        pytest.skip("git is not available")
    source, project, config = env
    subprocess.run(["git", "init", "-q", str(source)], check=True)
    return source, project, config


def test_patch_writes_nothing_and_applies_in_the_source(git_source, tmp_path, capsys) -> None:
    source, project, config = git_source
    installed = _installed(project)
    (installed / "references" / "guide.md").write_text("better\nmore", encoding="utf-8")
    (installed / "references" / "new.md").write_text("new\n", encoding="utf-8")
    before = _files(project)
    patch = tmp_path / "alpha.patch"

    assert _upstream(config, project, "--include-new", "--patch", str(patch), "alpha") == 0

    err = capsys.readouterr().err
    assert f"patch\t{ALPHA_ID}\treferences/guide.md" in err
    assert f"patch\t{ALPHA_ID}\treferences/new.md" in err
    text = patch.read_text("utf-8")
    assert "a/plugins/one/skills/alpha/references/guide.md" in text
    assert "\\ No newline at end of file" in text
    # Nothing written: the source and the manifest are as they were.
    assert (source / ALPHA_DIR / "references" / "guide.md").read_text("utf-8") == "alpha guide\n"
    assert _files(project) == before
    result = _git_apply_check(source, patch)
    assert result.returncode == 0, result.stderr
    subprocess.run(["git", "-C", str(source), "apply", str(patch)], check=True)
    assert (source / ALPHA_DIR / "references" / "guide.md").read_text("utf-8") == "better\nmore"
    assert (source / ALPHA_DIR / "references" / "new.md").read_text("utf-8") == "new\n"


def test_patch_goes_to_stdout_without_a_file(env, capsys) -> None:
    _, project, config = env
    (_installed(project) / "references" / "guide.md").write_text("better\n", encoding="utf-8")

    assert _upstream(config, project, "alpha", "--patch") == 0

    out = capsys.readouterr().out
    assert out.startswith("diff --git a/plugins/one/skills/alpha/references/guide.md")
    assert "+better" in out


def test_patch_deletion_applies(git_source, tmp_path, capsys) -> None:
    source, project, config = git_source
    (_installed(project) / "references" / "guide.md").unlink()
    patch = tmp_path / "alpha.patch"

    assert _upstream(config, project, "--include-deleted", "--patch", str(patch), "alpha") == 0

    assert "deleted file mode" in patch.read_text("utf-8")
    result = _git_apply_check(source, patch)
    assert result.returncode == 0, result.stderr


def test_patch_leaves_out_files_without_a_base_and_binaries(env, capsys) -> None:
    source, project, config = env
    installed = _installed(project)
    (installed / "references" / "guide.md").write_text("here\n", encoding="utf-8")
    (source / ALPHA_DIR / "references" / "guide.md").write_text("there\n", encoding="utf-8")
    (installed / "SKILL.md").write_bytes(b"\xff\xfe not utf-8")

    assert _upstream(config, project, "alpha", "--patch") == 0

    captured = capsys.readouterr()
    assert "references/guide.md: base unavailable" in captured.err
    assert "SKILL.md: binary" in captured.err
    assert "(nothing to patch)" in captured.err
    assert captured.out == ""


def test_patch_rejects_force(env) -> None:
    _, project, config = env
    assert _upstream(config, project, "--force", "alpha", "--patch") == 2


def test_patch_for_a_link_entry_uses_the_store_copy(linked, capsys) -> None:
    source, store, config, (project, _) = linked
    (_installed(project) / "references" / "guide.md").write_text("better\n", encoding="utf-8")
    before = _store_files(store)

    assert _upstream(config, project, "alpha", "--patch") == 0

    assert "+better" in capsys.readouterr().out
    assert _store_files(store) == before
    assert (source / ALPHA_DIR / "references" / "guide.md").read_text("utf-8") == "alpha guide\n"


def _as_github(project: Path, commit: str) -> None:
    from skill_tools.install.manifest import write_manifest
    from skill_tools.install.state import manifest_path

    manifest = load_project_manifest(project)
    github = {"type": "github", "owner": "o", "repository": "r", "ref": "main", "commit": commit}
    entries = [{**entry, "source": github} for entry in manifest["entries"]]
    write_manifest(manifest_path(project), {**manifest, "entries": entries})


def test_patch_for_a_github_entry_reads_the_recorded_commit(env, monkeypatch, capsys) -> None:
    from skill_tools.cli import skills_upstream
    from skill_tools.source import LocalSource

    source, project, config = env
    opened: list[tuple] = []

    class FakeGitHub:
        def __init__(self, owner: str, repository: str, ref: str) -> None:
            opened.append((owner, repository, ref))
            self._local = LocalSource(source)

        def list_files(self, roots):
            return self._local.list_files(roots)

        def read_file(self, path):
            return self._local.read_file(path)

    monkeypatch.setattr(skills_upstream, "GitHubSource", FakeGitHub)
    _as_github(project, "abc123")
    (_installed(project) / "references" / "guide.md").write_text("better\n", encoding="utf-8")

    assert _upstream(config, project, "alpha", "--patch") == 0

    assert "+better" in capsys.readouterr().out
    assert opened == [("o", "r", "abc123")]


def test_patch_with_the_source_clone_gone_leaves_files_out(env, tmp_path, capsys) -> None:
    from skill_tools.install.manifest import write_manifest
    from skill_tools.install.state import manifest_path

    _, project, config = env
    manifest = load_project_manifest(project)
    gone = {"type": "local", "path": str(tmp_path / "gone")}
    entries = [{**entry, "source": gone} for entry in manifest["entries"]]
    write_manifest(manifest_path(project), {**manifest, "entries": entries})
    (_installed(project) / "references" / "guide.md").write_text("better\n", encoding="utf-8")

    assert _upstream(config, project, "alpha", "--patch") == 0

    err = capsys.readouterr().err
    assert "its source cannot be read" in err
    assert "references/guide.md: base unavailable" in err


def test_patch_stops_when_the_submodule_of_the_skill_cannot_be_fetched(
    env, fake_github, capsys
) -> None:
    source, project, config = env
    fake_github.add_directory(source, ["plugins"])
    _as_github(project, "commit-sha")
    (_installed(project) / "references" / "guide.md").write_text("better\n", encoding="utf-8")
    assert _upstream(config, project, "alpha", "--patch") == 0
    assert "+better" in capsys.readouterr().out

    # Not "base unavailable": that would leave the change out and still succeed.
    fake_github.limited_trees.add("o/plugins")
    assert _upstream(config, project, "alpha", "--patch") == 3
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "could not read submodule plugins" in captured.err


def test_a_changelog_written_here_is_skipped_with_a_note(env, capsys) -> None:
    source, project, config = env
    (_installed(project) / "CHANGELOG.md").write_text("# Log\n", encoding="utf-8")

    for extra in ([], ["--patch"]):
        assert _upstream(config, project, "--include-new", "alpha", *extra) == 0
        captured = capsys.readouterr()
        assert f"skip: {ALPHA_ID}: CHANGELOG.md: a skill's CHANGELOG.md is not installed" in (
            captured.err
        )
        assert "+# Log" not in captured.out
    assert not (source / ALPHA_DIR / "CHANGELOG.md").exists()
