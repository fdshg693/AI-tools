"""Repo notes (``<skill>/repo-notes/<repo_id>/*.md``): which are installed, and none is lost."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from skill_tools.catalog import discover_bundles, discover_catalog
from skill_tools.cli import main
from skill_tools.config import load_config
from skill_tools.install.installer import execute_install, execute_remove
from skill_tools.install.link_install import execute_link_install
from skill_tools.install.plan import build_plan
from skill_tools.install.state import load_project_manifest
from skill_tools.install.store import Store
from skill_tools.install.policy import load_bundle_policy
from skill_tools.models import ConfigError, InstallError
from skill_tools.repo_notes import note_owner, note_selection
from skill_tools.source import LocalSource

ALPHA_ID = "plugins/one/skills/alpha/SKILL.md"
ALPHA_DIR = Path("plugins/one/skills/alpha")
INSTALLED = Path(".claude/skills/alpha")
REPOSITORY_IGNORE = Path(__file__).parents[1] / ".gitignore"


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class Env:
    """One source and as many projects as a test asks for, each with its own ``repo_id``."""

    def __init__(self, tmp_path: Path, source: Path) -> None:
        self.tmp_path = tmp_path
        self.source = source
        self.alpha = source / ALPHA_DIR
        write(
            source / "tools/skill-tools/.gitignore", REPOSITORY_IGNORE.read_text(encoding="utf-8")
        )

    def project(self, name: str, repo_id: str | None = None, extra: str = "") -> Project:
        root = (self.tmp_path / name).resolve()
        root.mkdir()
        project = Project(self, root)
        project.configure(repo_id, extra)
        return project

    def note(self, repo_id: str, name: str = "README.md", text: str = "note\n") -> Path:
        return write(self.alpha / "repo-notes" / repo_id / name, text)

    def change(self, text: str = "changed\n") -> None:
        write(self.alpha / "references/guide.md", text)


class Project:
    def __init__(self, env: Env, root: Path) -> None:
        self.env = env
        self.root = root

    def configure(self, repo_id: str | None, extra: str = "") -> None:
        name = "" if repo_id is None else f"repo_id: {repo_id}\n"
        write(
            self.root / "skill-tools.yaml",
            f"source:\n  type: local\n  path: {self.env.source.as_posix()}\n"
            f"store:\n  path: {(self.env.tmp_path / 'store').as_posix()}\n{name}{extra}",
        )

    def run(self, *argv: str) -> int:
        return main(list(argv), cwd=self.root)

    def skills(self, *argv: str) -> int:
        return self.run("skills", *argv)

    @property
    def alpha(self) -> Path:
        return self.root / INSTALLED

    def note(self, repo_id: str, name: str = "new.md", text: str = "mine\n") -> Path:
        return write(self.alpha / "repo-notes" / repo_id / name, text)

    def notes(self) -> list[str]:
        top = self.alpha / "repo-notes"
        return sorted(p.relative_to(top).as_posix() for p in top.rglob("*") if p.is_file())

    def recorded(self) -> list[str]:
        [entry] = load_project_manifest(self.root)["entries"]
        return sorted(path for path in entry["files"] if path.startswith("repo-notes/"))


@pytest.fixture
def env(tmp_path: Path, make_repo) -> Env:
    return Env(tmp_path, make_repo(tmp_path / "source").resolve())


# -- a note that is only here stops what would delete it ------------------------


@pytest.fixture
def written(env: Env) -> tuple[Env, Project, Path]:
    """A project with a note nobody saved, and a change in the source to update to."""

    project = env.project("a", "owner/a")
    assert project.skills("install", "alpha") == 0
    env.change()
    return env, project, project.note("owner/a")


@pytest.mark.parametrize(
    ("command", "discard"),
    [
        (("update",), "--force"),
        (("update", "--dry-run"), "--force"),
        (("remove", "alpha"), "--force"),
        (("remove", "alpha", "--dry-run"), "--force"),
        (("install", "--overwrite", "alpha"), "delete them"),
        (("install", "--overwrite", "--mode", "link", "alpha"), "delete them"),
    ],
)
def test_a_note_that_is_only_here_stops_the_command(written, capsys, command, discard) -> None:
    _, project, note = written
    before = load_project_manifest(project.root)

    assert project.skills(*command) == 4

    err = capsys.readouterr().err
    assert "repo-notes/owner/a/new.md" in err and discard in err
    assert note.read_text("utf-8") == "mine\n"
    assert load_project_manifest(project.root) == before


@pytest.mark.parametrize("flags", [("--update",), ()])
def test_sync_stops_too(written, flags) -> None:
    _, project, note = written
    listed = "alpha" if flags else "beta"
    project.configure("owner/a", f"install_skills: [{listed}]\n")

    assert project.skills("sync", *flags) == 4
    assert note.is_file()

    assert project.skills("sync", "--force", *flags) == 0
    assert not note.exists()


@pytest.mark.parametrize("command", [("update",), ("remove", "alpha")])
def test_force_discards_the_note(written, command) -> None:
    _, project, note = written

    assert project.skills(*command, "--force") == 0

    assert not note.exists()


def test_keep_files_does_not_stop(written) -> None:
    _, project, note = written

    assert project.skills("remove", "--keep-files", "alpha") == 0

    assert note.is_file()


def test_an_unchanged_skill_does_not_stop(env: Env, capsys) -> None:
    project = env.project("a", "owner/a")
    assert project.skills("install", "alpha") == 0
    note = project.note("owner/a")

    assert project.skills("update") == 0

    assert f"unchanged\t{ALPHA_ID}" in capsys.readouterr().out
    assert note.is_file()


@pytest.mark.parametrize("name", [".DS_Store", ".env", "__pycache__/x.pyc"])
def test_by_products_do_not_stop(env: Env, name: str) -> None:
    project = env.project("a", "owner/a")
    assert project.skills("install", "alpha") == 0
    env.change()
    project.note("owner/a", name)

    assert project.skills("update") == 0


def test_the_notice_about_deleted_files_leaves_out_the_notes(written, capsys) -> None:
    env, project, note = written
    note.unlink()
    note.with_name(".DS_Store").write_bytes(b"")

    assert project.skills("update") == 0
    assert "unmanaged files" not in capsys.readouterr().out


def test_a_directory_that_is_not_managed_is_protected_too(env: Env) -> None:
    project = env.project("a", "owner/a")
    note = project.note("owner/a")

    assert project.skills("install", "--overwrite", "alpha") == 4
    assert note.is_file()


def test_the_installer_checks_again_under_the_lock(written) -> None:
    """A note written after the plan was shown is not lost either."""

    env, project, note = written
    source = LocalSource(env.source)
    bundles = tuple(bundle for bundle in discover_bundles(source) if bundle.name == "alpha")
    config = load_config(cwd=project.root)
    [entry] = load_project_manifest(project.root)["entries"]
    plan = build_plan(project.root, bundles, config, True)

    with pytest.raises(InstallError, match="repo-notes/owner/a/new.md"):
        execute_install(source, plan, project.root, managed_entries=(entry,))
    with pytest.raises(InstallError, match="repo-notes/owner/a/new.md"):
        execute_remove(project.root, (entry,))
    store = Store(env.tmp_path / "other-store")
    [stored] = store.ensure(source, bundles)
    link = replace(plan[0], mode="link", store_path=stored.store_path, link_target=stored.path)
    with pytest.raises(InstallError, match="repo-notes/owner/a/new.md"):
        execute_link_install(source.descriptor, (link,), project.root)

    assert note.read_text("utf-8") == "mine\n"
    assert (project.alpha / "references/guide.md").read_text("utf-8") == "alpha guide\n"
    assert load_project_manifest(project.root)["entries"] == [entry]
    assert [path.name for path in project.alpha.parent.iterdir()] == ["alpha"]


def test_a_note_written_through_a_link_survives_the_store_commands(env: Env, capsys) -> None:
    project = env.project("a", "owner/a")
    other = env.project("b", "owner/b")
    for item in (project, other):
        assert item.skills("install", "--mode", "link", "alpha") == 0
    env.change()
    note = project.note("owner/a")
    stored = note.resolve()

    for command in (("skills", "update"), ("store", "update"), ("store", "update", "--dry-run")):
        assert other.run(*command) == 4
        assert "--force" in capsys.readouterr().err
    for item in (project, other):
        assert item.skills("remove", "alpha") == 0
    capsys.readouterr()
    assert project.run("store", "gc") == 4
    assert "repo-notes/owner/a/new.md" in capsys.readouterr().err
    assert stored.read_text("utf-8") == "mine\n"

    stored.unlink()
    assert project.run("store", "gc") == 0


def test_store_update_with_force_discards_the_note(env: Env) -> None:
    project = env.project("a", "owner/a")
    assert project.skills("install", "--mode", "link", "alpha") == 0
    env.change()
    note = project.note("owner/a")

    assert project.run("store", "update", "--force") == 0

    assert not note.exists()


# -- which notes are installed ---------------------------------------------------


@pytest.fixture
def two(env: Env) -> tuple[Env, Project, Project]:
    env.note("owner/a", text="a\n")
    env.note("owner/b", text="b\n")
    return env, env.project("a", "owner/a"), env.project("b", "owner/b")


def test_a_project_gets_only_its_own_notes(two) -> None:
    _, a, b = two
    for project in (a, b):
        assert project.skills("install", "alpha") == 0

    assert a.notes() == ["owner/a/README.md"]
    assert a.recorded() == ["repo-notes/owner/a/README.md"]
    assert b.notes() == ["owner/b/README.md"]


def test_include_adds_and_drops_the_notes_of_another_repository(two, capsys) -> None:
    _, a, _ = two
    assert a.skills("install", "alpha") == 0

    a.configure("owner/a", "repo_notes:\n  include: [Owner/B]\n")
    assert a.run("status") == 0
    assert "repo notes changed" in capsys.readouterr().out
    assert a.skills("update") == 0
    out = capsys.readouterr().out
    assert "  repo note added: repo-notes/owner/b/README.md\n" in out
    assert "not bumped" not in out and "CHANGELOG" not in out
    assert a.notes() == ["owner/a/README.md", "owner/b/README.md"]

    a.configure("owner/a")
    assert a.skills("update") == 0
    assert "  repo note removed: repo-notes/owner/b/README.md\n" in capsys.readouterr().out
    assert a.notes() == ["owner/a/README.md"]


def test_a_star_includes_every_repository(two) -> None:
    _, a, _ = two
    a.configure(None, 'repo_notes:\n  include: ["*"]\n')

    assert a.skills("install", "alpha") == 0

    assert a.notes() == ["owner/a/README.md", "owner/b/README.md"]


def test_a_misspelt_include_is_reported(two, capsys) -> None:
    _, a, _ = two
    a.configure("owner/a", 'repo_notes:\n  include: [owner/b, owner/typo, "*"]\n')

    assert a.skills("install", "alpha") == 0

    err = capsys.readouterr().err
    assert "no skill in the source has notes of owner/typo" in err
    assert err.count("repo_notes.include") == 1


def test_no_note_for_this_repository_is_normal(two, env: Env, capsys) -> None:
    project = env.project("c", "owner/c")

    assert project.skills("install", "alpha") == 0

    assert project.notes() == []
    assert "repo_notes" not in capsys.readouterr().err


@pytest.mark.parametrize(
    "text",
    ["[owner/a]", "{other: 1}", "{include: owner/a}", "{include: [../up]}", "{include: [1]}"],
)
def test_a_malformed_setting_is_refused(env: Env, text: str) -> None:
    project = env.project("a", "owner/a", f"repo_notes: {text}\n")

    with pytest.raises(ConfigError, match="repo_notes"):
        load_config(cwd=project.root)


def test_a_project_list_replaces_the_global_one(env: Env, tmp_path: Path, monkeypatch) -> None:
    from skill_tools.config import user_config_path

    write(user_config_path(), "repo_notes:\n  include: [owner/x]\n")
    project = env.project("a", "owner/a")
    assert load_config(cwd=project.root).repo_notes_include == ("owner/x",)

    project.configure("owner/a", "repo_notes:\n  include: [owner/y]\n")
    assert load_config(cwd=project.root).repo_notes_include == ("owner/y",)


def test_config_show_prints_the_included_repositories(env: Env, capsys) -> None:
    project = env.project("a", "owner/a", "repo_notes:\n  include: [owner/b]\n")

    assert project.run("config", "show") == 0

    assert "repo_notes.include: owner/b\n" in capsys.readouterr().out


def test_only_markdown_right_below_a_repository_counts(env: Env) -> None:
    for relative in ("owner/a/.env", "owner/a/data.json", "loose.md", "owner/loose.md"):
        write(env.alpha / "repo-notes" / relative, "x\n")
    write(env.alpha / "repo-notes/Owner/B/README.md", "x\n")
    write(env.alpha / "repo-notes/owner/a/node_modules/x.md", "x\n")
    env.note("owner/a")

    [record] = [r for r in discover_catalog(LocalSource(env.source)) if r.name == "alpha"]

    assert [path.as_posix() for path in record.bundle.notes] == ["repo-notes/owner/a/README.md"]
    assert not [path for path in record.files if path.parts[0] == "repo-notes"]


@pytest.mark.parametrize(
    ("path", "owner"),
    [
        ("repo-notes/owner/a/x.md", "owner/a"),
        ("repo-notes/host.example/owner/a/x.md", "host.example/owner/a"),
        ("repo-notes/Owner/a/x.md", None),
        ("repo-notes/owner/x.md", None),
        ("references/repo-notes/owner/a/x.md", None),
        ("repo-notes/owner/a/x.txt", None),
    ],
)
def test_note_owner(path: str, owner: str | None) -> None:
    assert note_owner(path) == owner


def test_an_include_in_the_source_does_not_restore_notes(env: Env) -> None:
    write(env.source / "tools/skill-tools/.skill-tools", "include:\n  - .env\n  - uv.lock\n")
    write(env.alpha / "repo-notes/owner/a/.env", "SECRET=1\n")
    write(env.alpha / "repo-notes/owner/a/uv.lock", "x\n")
    project = env.project("a", "owner/a")

    assert project.skills("install", "alpha") == 0

    assert project.notes() == []
    policy = load_bundle_policy(LocalSource(env.source))
    assert policy.keep("repo-notes/owner/a/x.md")
    assert not policy.keep("repo-notes/owner/a/.ENV")
    assert not policy.keep("repo-notes/owner/a/uv.lock")
    # Only the repo-notes/ right below the skill is special.
    assert not policy.keep("references/repo-notes/x.md")


def test_a_skill_md_among_the_notes_is_not_a_skill(env: Env) -> None:
    before = {record.canonical_id for record in discover_catalog(LocalSource(env.source))}
    env.note("owner/a", "SKILL.md", "no frontmatter\n")

    assert {r.canonical_id for r in discover_catalog(LocalSource(env.source))} == before


def test_a_skill_may_be_called_repo_notes(env: Env) -> None:
    skill = env.alpha.parent / "repo-notes"
    shutil.copytree(env.alpha, skill)
    write(skill / "SKILL.md", (skill / "SKILL.md").read_text("utf-8").replace("alpha", "other"))

    ids = {record.canonical_id for record in discover_catalog(LocalSource(env.source))}

    assert "plugins/one/skills/repo-notes/SKILL.md" in ids


# -- the commands agree on the selection -----------------------------------------


def test_every_command_sees_the_same_notes(two, capsys) -> None:
    env, a, b = two
    a.configure("owner/a", "install_skills: [alpha]\nlockfile: true\n")
    assert a.skills("sync") == 0
    assert b.skills("install", "alpha") == 0
    assert a.notes() == ["owner/a/README.md"]
    capsys.readouterr()

    assert a.run("status", "--exit-code") == 0
    assert a.run("status", "--exit-code", "--all-projects") == 0
    assert a.skills("sync", "--update", "--dry-run") == 0
    assert "(no changes)" in capsys.readouterr().out
    assert a.skills("diff", "alpha") == 0
    assert "(no differences)" in capsys.readouterr().out
    assert a.skills("installed", "--check-lock") == 0
    shutil.rmtree(a.root / ".claude")
    shutil.rmtree(a.root / ".skill-tools")
    assert a.skills("sync", "--locked") == 0
    assert a.notes() == ["owner/a/README.md"]

    # A note of B is no update for A.
    env.note("owner/b", text="b2\n")
    capsys.readouterr()
    assert a.skills("update", "--all-projects") == 0
    out = capsys.readouterr().out
    assert out.count("unchanged\t") == 1 and out.count("update\t") == 1
    assert "  repo note changed: repo-notes/owner/b/README.md\n" in out


def test_unmanaged_copies_are_matched_with_each_projects_notes(two, capsys) -> None:
    _, a, b = two
    for project in (a, b):
        assert project.skills("install", "alpha") == 0
        assert project.skills("remove", "--keep-files", "alpha") == 0
        assert project.skills("install", "beta") == 0  # keeps the project in the ledger
    capsys.readouterr()

    assert a.skills("installed", "--unmanaged", "--all-projects", "--json") == 0
    scopes = json.loads(capsys.readouterr().out)["scopes"]
    assert [skill["status"] for scope in scopes for skill in scope["skills"]] == ["identical"] * 2

    assert a.skills("adopt", "alpha") == 0
    assert a.run("status", "--exit-code") == 0


def test_link_mode_and_global_leave_the_notes_out(two, isolated_home, capsys) -> None:
    env, a, b = two
    assert a.skills("install", "--mode", "link", "alpha") == 0
    assert "the repo notes of alpha are not installed in link mode" in capsys.readouterr().err
    assert a.notes() == []
    assert a.run("status", "--exit-code") == 0
    assert a.skills("diff", "alpha") == 0
    env.change()
    assert a.skills("update") == 0
    assert a.notes() == []

    c = env.project("c", "owner/c")
    capsys.readouterr()
    assert c.skills("install", "--mode", "link", "alpha") == 0
    assert "repo notes" not in capsys.readouterr().err

    config = str(a.root / "skill-tools.yaml")
    assert b.skills("install", "--global", "--config", config, "alpha") == 0
    assert "not installed with --global" in capsys.readouterr().err
    home = Path.home() / INSTALLED
    assert (home / "SKILL.md").is_file() and not (home / "repo-notes").exists()


# -- a repo_id that hides the real name --------------------------------------------


def test_origin_is_not_used_when_an_unread_config_names_the_repository(env: Env) -> None:
    project = env.project("a", "owner/alias")
    for command in (
        ("init", "-q"),
        ("remote", "add", "origin", "https://github.com/owner/secret.git"),
    ):
        subprocess.run(["git", *command], cwd=project.root, check=True)
    folder = project.root / "sub"
    folder.mkdir()

    assert note_selection(load_config(cwd=project.root), project.root).own == "owner/alias"
    selection = note_selection(load_config(cwd=folder), folder)
    assert selection.own is None and "skill-tools.yaml" in selection.reason
    explicit = write(env.tmp_path / "explicit.yaml", "lockfile: false\n")
    assert note_selection(load_config(explicit, project.root), project.root).own is None

    project.configure(None)
    assert note_selection(load_config(cwd=folder), folder).own == "owner/secret"


# -- handing notes back (`skills upstream`) ----------------------------------------


@pytest.fixture
def installed(two) -> tuple[Env, Project, Project]:
    env, a, b = two
    for project in (a, b):
        assert project.skills("install", "alpha") == 0
    return env, a, b


def test_a_new_note_goes_back_without_include_new(installed, capsys) -> None:
    env, a, b = installed
    subprocess.run(["git", "init", "-q"], cwd=env.source, check=True)
    a.note("owner/a")
    write(a.alpha / "other.md", "x\n")

    assert a.skills("upstream", "--dry-run", "alpha") == 0
    assert "would add" in capsys.readouterr().out
    assert a.skills("upstream", "alpha") == 0

    captured = capsys.readouterr()
    assert f"add\t{ALPHA_ID}\trepo-notes/owner/a/new.md" in captured.out
    assert "do not include secrets or private names" in captured.err
    assert "next: commit in the repository above" in captured.err
    assert (env.alpha / "repo-notes/owner/a/new.md").read_text("utf-8") == "mine\n"
    assert not (env.alpha / "other.md").exists()
    assert "repo-notes/owner/a/new.md" in a.recorded()
    # It is an update for nobody.
    capsys.readouterr()
    for project in (a, b):
        assert project.run("status", "--exit-code") == 0
        assert project.skills("update") == 0
    assert "update\t" not in capsys.readouterr().out


def test_an_edited_note_goes_back_and_a_skill_change_still_asks_for_a_version(
    installed, capsys
) -> None:
    env, a, _ = installed
    subprocess.run(["git", "init", "-q"], cwd=env.source, check=True)
    a.note("owner/a", "README.md", "better\n")
    write(a.alpha / "references/guide.md", "better\n")

    assert a.skills("upstream", "alpha") == 0

    err = capsys.readouterr().err
    assert "bump meta.version of the changed skills" in err
    assert "Repo notes alone are no reason to bump" in err
    assert (env.alpha / "repo-notes/owner/a/README.md").read_text("utf-8") == "better\n"


@pytest.mark.parametrize("flags", [(), ("--force", "--include-new", "--include-deleted")])
def test_notes_of_other_repositories_are_never_changed(installed, capsys, flags) -> None:
    env, a, _ = installed
    env.note("owner/b", "gone.md")
    a.configure("owner/a", "repo_notes:\n  include: [owner/b]\n")
    assert a.skills("update") == 0
    a.note("owner/b", "README.md", "edited\n")
    a.note("owner/b", "extra.md")
    (a.alpha / "repo-notes/owner/b/gone.md").unlink()
    capsys.readouterr()

    assert a.skills("upstream", *flags, "alpha") == 0

    err = capsys.readouterr().err
    assert "repo-notes/owner/b/README.md: a repo note of owner/b" in err
    assert "repo-notes/owner/b/extra.md: a repo note of owner/b" in err
    assert "rename the folder to repo-notes/owner/a/" in err
    folder = env.alpha / "repo-notes/owner/b"
    assert sorted(path.name for path in folder.iterdir()) == ["README.md", "gone.md"]
    assert (folder / "README.md").read_text("utf-8") == "b\n"


def test_a_deleted_note_of_this_repository_can_be_deleted_in_the_source(installed) -> None:
    env, a, _ = installed
    (a.alpha / "repo-notes/owner/a/README.md").unlink()

    assert a.skills("upstream", "alpha") == 0
    assert (env.alpha / "repo-notes/owner/a/README.md").exists()
    assert a.skills("upstream", "--include-deleted", "alpha") == 0
    assert not (env.alpha / "repo-notes/owner/a/README.md").exists()


@pytest.mark.parametrize("patch", [False, True])
def test_secrets_and_other_files_stay_here(installed, capsys, patch: bool) -> None:
    env, a, _ = installed
    write(env.source / "tools/skill-tools/.skill-tools", "include:\n  - .env\n")
    for name in (".env", ".venv/x.md", "data.json", ".DS_Store"):
        a.note("owner/a", name, "SECRET=1\n")
    a.note("owner/a")

    flags = ("--patch",) if patch else ()
    assert a.skills("upstream", "--include-new", "alpha", *flags) == 0

    captured = capsys.readouterr()
    assert "data.json: not a repo note" in captured.err
    assert ".env" not in captured.out and "SECRET" not in captured.out
    assert ".DS_Store" not in captured.out + captured.err
    names = sorted(path.name for path in (env.alpha / "repo-notes/owner/a").iterdir())
    assert names == (["README.md"] if patch else ["README.md", "new.md"])


def test_a_different_note_of_that_name_in_the_source_is_a_conflict(installed) -> None:
    env, a, _ = installed
    env.note("owner/a", "new.md", "theirs\n")
    a.note("owner/a")

    assert a.skills("upstream", "alpha") == 4
    assert (env.alpha / "repo-notes/owner/a/new.md").read_text("utf-8") == "theirs\n"


def test_patch_holds_the_new_note_and_applying_it_ends_the_stop(installed, capsys) -> None:
    env, a, _ = installed
    a.note("owner/a")
    a.note("owner/b")
    env.change()
    assert a.skills("update") == 4
    assert f"skills upstream {ALPHA_ID}" in capsys.readouterr().err

    assert a.skills("upstream", "alpha", "--patch") == 0
    captured = capsys.readouterr()
    assert "do not include secrets or private names" in captured.err
    assert "repo-notes/owner/b/new.md: a repo note of owner/b" in captured.err
    assert "b/plugins/one/skills/alpha/repo-notes/owner/a/new.md" in captured.out
    assert "repo-notes/owner/b" not in captured.out
    patch = env.tmp_path / "note.patch"
    patch.write_bytes(captured.out.encode("utf-8"))
    subprocess.run(["git", "apply", str(patch)], cwd=env.source, check=True)

    shutil.rmtree(a.alpha / "repo-notes/owner/b")
    assert a.skills("update") == 0
    assert a.notes() == ["owner/a/README.md", "owner/a/new.md"]
    assert "repo-notes/owner/a/new.md" in a.recorded()


@pytest.mark.parametrize("patch", [(), ("--patch",)])
def test_shared_copies_hand_no_notes_back(two, isolated_home, capsys, patch) -> None:
    env, a, b = two
    assert a.skills("install", "--mode", "link", "alpha") == 0
    a.note("owner/a")
    config = str(b.root / "skill-tools.yaml")
    assert b.skills("install", "--global", "--config", config, "alpha") == 0
    write(Path.home() / INSTALLED / "repo-notes/owner/b/new.md", "mine\n")
    capsys.readouterr()

    assert a.skills("upstream", "alpha", *patch) == 0
    assert "write the note in the source instead" in capsys.readouterr().err
    assert b.skills("upstream", "--global", "--config", config, "alpha", *patch) == 0
    assert "write the note in the source instead" in capsys.readouterr().err
    assert not list((env.alpha / "repo-notes").rglob("new.md"))


def test_no_note_goes_back_while_the_repository_name_is_uncertain(env: Env, capsys) -> None:
    project = env.project("a")  # neither repo_id nor origin
    assert project.skills("install", "alpha") == 0
    project.note("owner/a")

    assert project.skills("upstream", "alpha") == 0

    assert "no git remote named origin" in capsys.readouterr().err
    assert not (env.alpha / "repo-notes").exists()


def test_after_a_new_repo_id_the_old_folder_is_not_lost(installed, capsys) -> None:
    env, a, _ = installed
    a.note("owner/a")
    a.configure("owner/renamed")

    assert a.skills("update") == 4
    assert a.skills("upstream", "alpha") == 0
    assert "rename the folder to repo-notes/owner/renamed/" in capsys.readouterr().err

    (a.alpha / "repo-notes/owner/a").rename(a.alpha / "repo-notes/owner/renamed")
    assert a.skills("upstream", "alpha") == 0
    assert (env.alpha / "repo-notes/owner/renamed/new.md").is_file()
    assert a.skills("update", "--force") == 0
    assert a.notes() == ["owner/renamed/README.md", "owner/renamed/new.md"]
