"""Repo notes (``<skill>/repo-notes/<repo_id>/*.md``): which are installed, and none is lost."""

from __future__ import annotations

from pathlib import Path

import pytest

from skill_tools.cli import main
from skill_tools.config import load_config
from skill_tools.install.installer import execute_install, execute_remove
from skill_tools.install.link_install import execute_link_install
from skill_tools.install.plan import build_plan
from skill_tools.install.state import load_project_manifest
from skill_tools.install.store import Store
from skill_tools.models import InstallError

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

    from skill_tools.catalog import discover_bundles
    from skill_tools.source import LocalSource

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
    from dataclasses import replace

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
