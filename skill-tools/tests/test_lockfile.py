"""skill-tools.lock: `lock`, the `lockfile: true` rewrite, `--check-lock` and `skills sync --locked`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from skill_tools.cli import main
from skill_tools.install.lockfile import (
    LOCKFILE_NAME,
    build_lockfile,
    bundle_hash,
    load_lockfile,
    lock_source,
)
from skill_tools.models import InstallError

ALPHA = "plugins/one/skills/alpha/SKILL.md"
BETA = "plugins/two/beta/SKILL.md"


def _write_alpha(source: Path, version: str, body: str = "# alpha\n") -> None:
    (source / "plugins" / "one" / "skills" / "alpha" / "SKILL.md").write_text(
        "---\nname: alpha\ndescription: Description for alpha\n"
        f"meta:\n  version: {version}\n---\n\n{body}",
        encoding="utf-8",
    )


@pytest.fixture
def env(tmp_path: Path, make_repo, write_config):
    source = make_repo(tmp_path / "source")
    _write_alpha(source, "1.0.0")
    project = (tmp_path / "project").resolve()
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    with config.open("a", encoding="utf-8") as stream:
        stream.write(f"store:\n  path: {(tmp_path / 'store').resolve().as_posix()}\n")
    return {"source": source, "project": project, "config": config, "tmp": tmp_path}


def _run(env, *argv: str, project: Path | None = None) -> int:
    command = [argv[0]] if argv[0] == "lock" else list(argv[:2])
    rest = argv[len(command) :]
    config = ["--config", str(env["config"])]
    if command in (["lock"], ["skills", "installed"], ["skills", "remove"]):
        config = []
    return main([*command, *config, *rest], cwd=project or env["project"])


def _lock(project: Path) -> dict:
    return yaml.safe_load((project / LOCKFILE_NAME).read_text(encoding="utf-8"))


def _append(config: Path, text: str) -> None:
    with config.open("a", encoding="utf-8") as stream:
        stream.write(text)


# --- building ----------------------------------------------------------------


def test_bundle_hash_is_order_independent() -> None:
    a = {"SKILL.md": "1" * 64, "references/guide.md": "2" * 64}
    assert bundle_hash(a) == bundle_hash(dict(reversed(list(a.items()))))
    assert bundle_hash(a).startswith("sha256:")
    assert bundle_hash(a) != bundle_hash({**a, "SKILL.md": "3" * 64})


def test_lock_source_drops_the_local_path() -> None:
    assert lock_source({"type": "local", "path": "C:/src/ai"}) == {"type": "local"}
    github = {"type": "github", "owner": "o", "repository": "r", "ref": "main", "commit": "c"}
    assert lock_source(github) == github


def test_lock_writes_skills_without_machine_specific_paths(env, capsys) -> None:
    assert _run(env, "skills", "install", "alpha") == 0
    capsys.readouterr()
    assert _run(env, "lock") == 0
    assert capsys.readouterr().out.startswith("wrote\t")
    data = _lock(env["project"])
    (skill,) = data["skills"]
    assert skill["canonicalId"] == ALPHA
    assert skill["installPath"] == ".claude/skills/alpha"
    assert skill["mode"] == "copy"
    assert skill["source"] == {"type": "local"}
    assert skill["version"] == "1.0.0"
    assert skill["hash"].startswith("sha256:")
    assert data["hooks"] == []
    text = (env["project"] / LOCKFILE_NAME).read_text(encoding="utf-8")
    assert str(env["source"].as_posix()) not in text and str(env["source"]) not in text

    assert _run(env, "lock") == 0
    assert capsys.readouterr().out.startswith("unchanged\t")


def test_lock_refuses_global(env, capsys) -> None:
    assert main(["skills", "installed", "--global", "--check-lock"], cwd=env["project"]) == 2
    assert "--global" in capsys.readouterr().err


def test_link_entries_take_the_hash_from_the_store(env) -> None:
    assert _run(env, "skills", "install", "--mode", "link", "alpha") == 0
    assert _run(env, "lock") == 0
    linked = _lock(env["project"])["skills"][0]
    assert linked["mode"] == "link"
    assert linked["hash"] is not None

    copy_project = (env["tmp"] / "copy").resolve()
    copy_project.mkdir()
    assert _run(env, "skills", "install", "alpha", project=copy_project) == 0
    assert _run(env, "lock", project=copy_project) == 0
    assert _lock(copy_project)["skills"][0]["hash"] == linked["hash"]


def test_a_missing_store_entry_is_recorded_as_null_with_a_warning(env) -> None:
    manifest = {
        "entries": [
            {
                "canonicalId": ALPHA,
                "bundleName": "alpha",
                "target": None,
                "installPath": ".claude/skills/alpha",
                "source": {"type": "local", "path": "x"},
                "files": {},
                "mode": "link",
                "store": "local-x/abcd/alpha",
            }
        ],
        "hooks": [],
    }
    built = build_lockfile(manifest, lambda entry: None)
    assert built.data["skills"][0]["hash"] is None
    assert "hash: null" in built.warnings[0]


# --- automatic rewrite -------------------------------------------------------


def test_lockfile_is_not_written_by_default(env) -> None:
    assert _run(env, "skills", "install", "alpha") == 0
    assert not (env["project"] / LOCKFILE_NAME).exists()


def test_lockfile_true_rewrites_after_install_update_and_remove(env) -> None:
    _append(env["config"], "lockfile: true\n")
    assert _run(env, "skills", "install", "alpha", "--dry-run") == 0
    assert not (env["project"] / LOCKFILE_NAME).exists()

    assert _run(env, "skills", "install", "alpha") == 0
    assert _lock(env["project"])["skills"][0]["version"] == "1.0.0"

    _write_alpha(env["source"], "1.1.0", "# changed\n")
    assert _run(env, "skills", "update") == 0
    assert _lock(env["project"])["skills"][0]["version"] == "1.1.0"

    # skills remove takes no --config: the project skill-tools.yaml decides.
    (env["project"] / "skill-tools.yaml").write_text("lockfile: true\n", encoding="utf-8")
    assert _run(env, "skills", "remove", "alpha") == 0
    assert _lock(env["project"])["skills"] == []


def test_lockfile_true_is_ignored_with_global(env, tmp_path, monkeypatch) -> None:
    _append(env["config"], "lockfile: true\n")
    home = (tmp_path / "home").resolve()
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("SKILL_TOOLS_HOME", str(tmp_path / "st-home"))
    assert _run(env, "skills", "install", "--global", "alpha") == 0
    assert not (home / LOCKFILE_NAME).exists()


def test_lockfile_must_be_a_boolean(env, capsys) -> None:
    _append(env["config"], "lockfile: yes please\n")
    assert _run(env, "skills", "install", "alpha") == 2
    assert "lockfile must be true or false" in capsys.readouterr().err


# --- --check-lock --------------------------------------------------------------


def test_check_lock_reports_differences_and_exits_4(env, capsys) -> None:
    assert _run(env, "skills", "installed", "--check-lock") == 4
    assert "skill-tools lock" in capsys.readouterr().err

    assert _run(env, "skills", "install", "alpha") == 0
    assert _run(env, "lock") == 0
    capsys.readouterr()
    assert _run(env, "skills", "installed", "--check-lock") == 0
    assert capsys.readouterr().out.startswith("ok\t")

    _write_alpha(env["source"], "1.1.0", "# changed\n")
    assert _run(env, "skills", "update") == 0
    assert _run(env, "skills", "install", "beta") == 0
    capsys.readouterr()
    assert _run(env, "skills", "installed", "--check-lock") == 4
    out = capsys.readouterr().out
    assert f"differs\tskill {ALPHA} (.claude/skills/alpha)\tversion: 1.0.0 -> 1.1.0" in out
    assert f"not in lockfile\tskill {BETA}" in out


def test_an_invalid_lockfile_is_an_install_error(env) -> None:
    path = env["project"] / LOCKFILE_NAME
    path.write_text("schemaVersion: 99\nskills: []\nhooks: []\n", encoding="utf-8")
    with pytest.raises(InstallError, match="unsupported"):
        load_lockfile(path)
    path.write_text("schemaVersion: 1\nskills: [{canonicalId: x}]\nhooks: []\n", encoding="utf-8")
    with pytest.raises(InstallError, match="must contain exactly"):
        load_lockfile(path)


# --- skills sync --locked --------------------------------------------------------


def _clone(env, name: str) -> Path:
    """A second checkout of the project: the committed files, nothing installed."""

    clone = (env["tmp"] / name).resolve()
    clone.mkdir()
    (clone / LOCKFILE_NAME).write_bytes((env["project"] / LOCKFILE_NAME).read_bytes())
    return clone


def test_sync_locked_installs_when_the_source_matches(env, capsys) -> None:
    _append(env["config"], "install_skills: [alpha, beta]\nlockfile: true\n")
    assert _run(env, "skills", "sync") == 0
    clone = _clone(env, "clone")
    assert _run(env, "skills", "sync", "--locked", project=clone) == 0
    assert (clone / ".claude" / "skills" / "alpha" / "SKILL.md").is_file()
    assert _lock(clone) == _lock(env["project"])
    capsys.readouterr()
    assert _run(env, "skills", "installed", "--check-lock", project=clone) == 0


def test_sync_locked_stops_without_changes_when_the_source_moved_on(env, capsys) -> None:
    _append(env["config"], "install_skills: [alpha]\nlockfile: true\n")
    assert _run(env, "skills", "sync") == 0
    clone = _clone(env, "clone")
    _write_alpha(env["source"], "1.1.0", "# changed\n")
    capsys.readouterr()
    assert _run(env, "skills", "sync", "--locked", project=clone) == 4
    captured = capsys.readouterr()
    assert f"source differs\t{ALPHA}\t.claude/skills/alpha\tlocked 1.0.0, source 1.1.0" in (
        captured.out
    )
    assert "nothing was changed" in captured.err
    assert not (clone / ".claude").exists()
    assert not (clone / ".skill-tools" / "manifest.json").exists()


def test_sync_locked_stops_when_install_skills_and_lockfile_disagree(env, capsys) -> None:
    _append(env["config"], "install_skills: [alpha]\nlockfile: true\n")
    assert _run(env, "skills", "sync") == 0
    _append(env["config"], "install_skills: [alpha, beta]\n")
    capsys.readouterr()
    assert _run(env, "skills", "sync", "--locked") == 4
    assert f"not in lockfile\t{BETA}" in capsys.readouterr().out
    manifest = json.loads((env["project"] / ".skill-tools" / "manifest.json").read_text("utf-8"))
    assert [entry["canonicalId"] for entry in manifest["entries"]] == [ALPHA]


def test_sync_locked_checks_skills_it_keeps(env, capsys) -> None:
    _append(env["config"], "install_skills: [alpha]\n")
    assert _run(env, "skills", "sync") == 0
    assert _run(env, "lock") == 0
    # The installed copy is updated past the lockfile without rewriting it.
    _write_alpha(env["source"], "1.1.0", "# changed\n")
    assert _run(env, "skills", "update") == 0
    capsys.readouterr()
    assert _run(env, "skills", "sync", "--locked") == 4
    assert f"installed differs\t{ALPHA}" in capsys.readouterr().out


def test_sync_locked_without_a_lockfile_stops(env, capsys) -> None:
    _append(env["config"], "install_skills: [alpha]\n")
    assert _run(env, "skills", "sync", "--locked") == 4
    assert "does not exist" in capsys.readouterr().err
    assert not (env["project"] / ".claude").exists()


def _edit_lock(project: Path, edit) -> None:
    path = project / LOCKFILE_NAME
    data = _lock(project)
    edit(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _relocate_alpha(data: dict) -> None:
    data["skills"][0]["installPath"] = ".agents/skills/alpha"


def test_sync_locked_checks_where_kept_skills_are_installed(env, capsys) -> None:
    _append(env["config"], "install_skills: [alpha]\n")
    assert _run(env, "skills", "sync") == 0
    assert _run(env, "lock") == 0
    _edit_lock(env["project"], _relocate_alpha)
    capsys.readouterr()
    assert _run(env, "skills", "sync", "--locked") == 4
    out = capsys.readouterr().out
    assert f"not installed\t{ALPHA}\t.agents/skills/alpha" in out
    assert f"not in lockfile\t{ALPHA}\t.claude/skills/alpha" in out
    # --check-lock agrees with --locked.
    assert _run(env, "skills", "installed", "--check-lock") == 4


def test_sync_locked_checks_where_new_skills_would_go(env, capsys) -> None:
    _append(env["config"], "install_skills: [alpha]\n")
    assert _run(env, "skills", "sync") == 0
    assert _run(env, "lock") == 0
    clone = _clone(env, "clone")
    _edit_lock(clone, _relocate_alpha)
    capsys.readouterr()
    assert _run(env, "skills", "sync", "--locked", project=clone) == 4
    out = capsys.readouterr().out
    assert f"not installed\t{ALPHA}\t.agents/skills/alpha" in out
    assert f"not in lockfile\t{ALPHA}\t.claude/skills/alpha" in out
    assert not (clone / ".claude").exists()


def test_sync_locked_reports_a_locked_target_it_cannot_add(env, capsys) -> None:
    _append(env["config"], "install_skills: [alpha]\n")
    assert _run(env, "skills", "sync") == 0
    assert _run(env, "lock") == 0

    def add_target(data: dict) -> None:
        extra = dict(data["skills"][0], target="codex", installPath=".agents/skills/alpha")
        data["skills"].append(extra)

    _edit_lock(env["project"], add_target)
    capsys.readouterr()
    assert _run(env, "skills", "sync", "--locked") == 4
    out = capsys.readouterr().out
    assert f"not installed\t{ALPHA}\t.agents/skills/alpha" in out
    assert f"skills install --target codex {ALPHA}" in out


def test_mode_and_source_differences_are_only_noted(env, capsys) -> None:
    _append(env["config"], "install_skills: [alpha]\n")
    assert _run(env, "skills", "sync") == 0
    assert _run(env, "lock") == 0

    def other_machine(data: dict) -> None:
        data["skills"][0]["mode"] = "link"
        data["skills"][0]["source"] = {
            "type": "github",
            "owner": "o",
            "repository": "r",
            "ref": "main",
            "commit": "abc",
        }

    _edit_lock(env["project"], other_machine)
    capsys.readouterr()
    assert _run(env, "skills", "installed", "--check-lock") == 0
    out = capsys.readouterr().out
    assert f"note\tskill {ALPHA} (.claude/skills/alpha)\tmode: link -> copy" in out
    assert "ok\t" in out
    assert _run(env, "skills", "sync", "--locked") == 0
    assert "mode: link -> copy" in capsys.readouterr().err

    clone = _clone(env, "clone")
    assert _run(env, "skills", "sync", "--locked", project=clone) == 0
    assert (clone / ".claude" / "skills" / "alpha" / "SKILL.md").is_file()


def test_a_hash_difference_still_fails_beside_a_mode_difference(env, capsys) -> None:
    _append(env["config"], "install_skills: [alpha]\n")
    assert _run(env, "skills", "sync") == 0
    assert _run(env, "lock") == 0

    def changed(data: dict) -> None:
        data["skills"][0]["mode"] = "link"
        data["skills"][0]["hash"] = "sha256:" + "0" * 64

    _edit_lock(env["project"], changed)
    capsys.readouterr()
    assert _run(env, "skills", "installed", "--check-lock") == 4
    assert "differs\tskill" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [
        ["skills", "install", "alpha"],
        ["skills", "update"],
        ["skills", "sync"],
        ["skills", "remove", "alpha"],
        ["skills", "adopt", "--all"],
        ["hooks", "install", "h"],
        ["hooks", "update"],
        ["hooks", "sync"],
        ["hooks", "remove"],
    ],
)
def test_mutating_commands_rewrite_the_lockfile(argv: list[str]) -> None:
    from skill_tools.cli import build_parser
    from skill_tools.cli.arguments import command_key
    from skill_tools.cli.lock_cmd import MUTATING_COMMANDS

    assert command_key(build_parser().parse_args(argv)) in MUTATING_COMMANDS


@pytest.mark.parametrize(
    "argv", [["skills", "list"], ["skills", "installed"], ["hooks", "installed"], ["lock"]]
)
def test_read_only_commands_leave_the_lockfile_alone(argv: list[str]) -> None:
    from skill_tools.cli import build_parser
    from skill_tools.cli.arguments import command_key
    from skill_tools.cli.lock_cmd import MUTATING_COMMANDS

    assert command_key(build_parser().parse_args(argv)) not in MUTATING_COMMANDS


def test_a_lockfile_with_the_old_header_still_matches(env, capsys) -> None:
    """0.18.0 renamed the commands in the header; the checks read the data, not the header."""

    assert _run(env, "skills", "install", "alpha") == 0
    assert _run(env, "lock") == 0
    path = env["project"] / LOCKFILE_NAME
    current = path.read_text(encoding="utf-8")
    old = current.replace("`skill-tools skills installed ", "`skill-tools installed-skills ")
    old = old.replace("`skill-tools skills sync --locked`", "`skill-tools sync-skills --locked`")
    assert old != current
    path.write_text(old, encoding="utf-8")
    capsys.readouterr()

    assert _run(env, "skills", "installed", "--check-lock") == 0
    assert capsys.readouterr().out.startswith("ok\t")
    assert _run(env, "lock") == 0
    assert capsys.readouterr().out.startswith("wrote\t")
    assert path.read_text(encoding="utf-8") == current
