"""``[bundle]`` of template.toml: the skills, hooks, and tools that come with a template."""

from __future__ import annotations

import json
import os
import shutil

import pytest

from skill_tools.cli import main
from skill_tools.index import collect_entries
from skill_tools.models import CatalogError
from skill_tools.source import LocalSource
from skill_tools.templates.catalog import load_template_catalog

ALPHA = "plugins/one/skills/alpha/SKILL.md"
BETA = "plugins/two/beta/SKILL.md"
BUNDLE = '[bundle]\nskills = ["alpha"]\nhooks = ["nested_rules"]\ntools = ["alpha-tool"]\n'
AGAIN = "skill-tools templates install plans"


class Project:
    """``threads`` includes ``plans``, which comes with alpha (it needs beta), a hook, and a tool."""

    def __init__(self, base, make_repo, make_hook_repo, hook_catalog) -> None:
        self.base, self.root, self.source = base, base.root, base.source
        made = make_hook_repo(make_repo(base.tmp_path / "made"), hook_catalog)
        shutil.copytree(made, self.source, dirs_exist_ok=True)
        self.needs(ALPHA, "beta")
        self.bundle(BUNDLE)
        self._config = base.config.read_text(encoding="utf-8")

    def needs(self, canonical_id: str, skills: str) -> None:
        name = canonical_id.split("/")[-2]
        self.base.write_source(
            canonical_id,
            f"---\nname: {name}\ndescription: d\nmeta:\n  needs_skills: {skills}\n---\n# {name}\n",
        )

    def bundle(self, text: str, name: str = "plans") -> None:
        path = self.source / f"core/{name}/template.toml"
        head = path.read_text(encoding="utf-8").split("[bundle]")[0]
        path.write_text(head + text, encoding="utf-8")

    def configure(self, body: str) -> None:
        self.base.config.write_text(self._config + body, encoding="utf-8")

    def run(self, *argv: str, code: int = 0) -> str:
        actual, out, err = self.base.run(*argv)
        assert actual == code, out + err
        return out + err

    def install(self, *argv: str, code: int = 0) -> str:
        return self.run("templates", "install", *argv, code=code)

    def parts(self) -> set[str]:
        path = self.root / ".skill-tools/manifest.json"
        if not path.exists():
            return set()
        data = json.loads(path.read_text(encoding="utf-8"))
        return {e["bundleName"] for e in data["entries"]} | {e["hookId"] for e in data["hooks"]}

    def missing(self) -> dict[str, dict]:
        scope = json.loads(self.base.run("status", "--json")[1])["scopes"][0]
        return {item["name"]: item for item in scope["bundles"]}


ALL = {"alpha", "beta", "nested_rules"}


@pytest.fixture
def project(template_project, make_repo, make_hook_repo, hook_catalog, isolated_home, monkeypatch):
    monkeypatch.setattr(
        "skill_tools.cli.templates_bundle.shutil.which", lambda name, *args, **kwargs: None
    )
    return Project(template_project, make_repo, make_hook_repo, hook_catalog)


# --- the declaration ---------------------------------------------------------------


def test_bundle_is_read_listed_and_indexed(project) -> None:
    expected = {"skills": ["alpha"], "hooks": ["nested_rules"], "tools": ["alpha-tool"]}
    code, out, _ = project.base.run("templates", "list", "--json")
    assert code == 0
    rows = {row["name"]: row["bundle"] for row in json.loads(out)}
    assert rows == {"plans": expected, "threads": {"skills": [], "hooks": [], "tools": []}}
    entries, _ = collect_entries(LocalSource(project.source))
    (entry,) = [e for e in entries if (e.kind, e.name) == ("template", "plans")]
    assert entry.attributes["bundle"] == expected


def test_search_results_carry_the_bundle(project, embedder, capsys) -> None:
    common = ("--config", str(project.base.config))
    assert main(["index", "build", *common], cwd=project.root, embedder=embedder) == 0
    capsys.readouterr()
    argv = ["index", "search", "--query", "plans", "--kind", "template", "--json", *common]
    assert main(argv, cwd=project.root, embedder=embedder) == 0
    rows = {row["name"]: row for row in json.loads(capsys.readouterr().out)}
    assert rows["plans"]["bundle"]["hooks"] == ["nested_rules"]


@pytest.mark.parametrize("text", ['skills = "alpha"', "hooks = [1]", 'tools = [" "]'])
def test_bad_bundle_values_are_errors(project, text) -> None:
    project.bundle(f"[bundle]\n{text}\n")
    with pytest.raises(CatalogError, match="must be a list of names"):
        load_template_catalog(LocalSource(project.source))


def test_unknown_bundle_keys_are_ignored_with_a_warning(project, capsys) -> None:
    project.bundle('[bundle]\nagents = ["x"]\n')
    load_template_catalog(LocalSource(project.source))
    assert "ignoring unknown keys: bundle.agents" in capsys.readouterr().err


# --- templates install -------------------------------------------------------------


def test_install_adds_the_bundle_and_what_it_needs(project) -> None:
    output = project.install("plans", "--dry-run")
    for line in (
        f"note: adding {ALPHA} (needed by the template plans)",
        f"note: adding {BETA} (needed by alpha)",
        "note: adding the hook nested_rules (claude) (needed by the template plans)",
        "install it with `skill-tools tools install alpha-tool`",
    ):
        assert line in output
    assert "would install" in output and "would add\tplans" in output
    assert list(project.root.iterdir()) == []

    output = project.install("plans")
    assert "next: link plans" in output
    assert "Add .skill-tools/ to .gitignore" in output
    assert project.parts() == ALL
    assert "nested_rules" in (project.root / ".claude/settings.json").read_text(encoding="utf-8")
    assert (project.root / "plans/AGENTS.md").is_file()
    assert project.missing() == {}
    assert "already installed" in project.install("plans", code=4)


def test_included_templates_bring_their_bundle(project) -> None:
    project.install("threads")
    assert project.parts() == ALL
    # The included template is repaired through either name.
    for name, to in (("threads", ()), ("plans", ("--to", "threads/planning"))):
        project.run("skills", "remove", "alpha")
        project.install(name, *to)
        assert project.parts() == ALL


def test_install_again_adds_only_what_is_missing(project) -> None:
    project.install("plans", "--to", "docs/plans")
    guide = project.root / "docs/plans/guides/a.md"
    guide.write_text("mine\n", encoding="utf-8")
    lock = (project.root / "skill-tools.templates.lock").read_bytes()
    shutil.rmtree(project.root / ".skill-tools")  # what a fresh clone lacks
    shutil.rmtree(project.root / ".claude")

    missing = project.missing()
    assert set(missing) == {"alpha", "nested_rules"}
    assert missing["alpha"]["fix"] == f"{AGAIN} --to docs/plans"
    assert missing["alpha"]["templates"] == ["plans"]

    assert "adding only what is missing" in project.install("plans", "--to", "docs/plans")
    assert project.parts() == ALL
    assert guide.read_text(encoding="utf-8") == "mine\n"
    assert (project.root / "skill-tools.templates.lock").read_bytes() == lock
    # Settling files is not what a repair does.
    project.run("skills", "remove", "alpha")
    assert "templates update" in project.install(
        "plans", "--to", "docs/plans", "--theirs-all", code=4
    )
    assert "alpha" not in project.parts()


def test_no_deps_names_the_parts(project) -> None:
    output = project.install("plans", "--no-deps")
    assert f"the skill alpha comes with the template plans but is not installed; run `{AGAIN}`" in (
        output
    )
    assert project.parts() == set()
    assert "already installed" in project.install("plans", "--no-deps", code=4)


def test_conflicting_files_do_not_hold_back_the_bundle(project) -> None:
    project.configure("lockfile: true\n")
    project.base.write("plans/guides/b.md", "mine\n")
    assert "conflict: plans/guides/b.md" in project.install("plans", code=4)
    assert project.parts() == ALL
    lock = (project.root / "skill-tools.lock").read_text(encoding="utf-8")
    assert ALPHA in lock and "nested_rules" in lock


def test_nothing_is_written_when_the_template_or_a_part_cannot_be(project) -> None:
    project.base.write(".claude/hooks/nested_rules.py", "mine\n")
    project.install("plans", code=4)
    assert project.parts() == set() and not (project.root / "plans").exists()
    shutil.rmtree(project.root / ".claude")

    # The template would write into the skill that is about to be installed.
    project.install("plans", "--to", ".claude/skills/alpha", code=4)
    assert project.parts() == set()
    assert not (project.root / ".claude").exists()


def test_a_failure_after_the_parts_is_completed_by_the_same_command(project, monkeypatch) -> None:
    from skill_tools.models import InstallError
    from skill_tools.templates import install as module

    def fail(*args, **kwargs):
        raise InstallError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(module, "execute_file_transaction", fail)
        project.install("plans", code=4)
    assert project.parts() == ALL and not (project.root / "plans").exists()
    project.install("plans")
    assert (project.root / "plans/AGENTS.md").is_file()


def test_skipped_and_user_wide_parts_are_left_out(project) -> None:
    project.configure("needs:\n  skip:\n    nested_rules: not wanted\n    alpha-tool: not wanted\n")
    project.run("skills", "install", "--global", "alpha")
    output = project.install("plans")
    assert project.parts() == set()
    assert "alpha-tool" not in output
    assert project.missing() == {}


def test_agent_chooses_where_hooks_are_registered(project) -> None:
    project.install("plans", "--agent", "kilo")
    data = json.loads((project.root / ".skill-tools/manifest.json").read_text(encoding="utf-8"))
    assert [hook["agent"] for hook in data["hooks"]] == ["kilo"]


# --- update, remove, status --------------------------------------------------------


def test_status_does_not_count_missing_parts_as_a_problem(project) -> None:
    project.install("plans", "--no-deps")
    output = project.run("status", "--exit-code")
    assert (
        f"skill\talpha\t-\tbundle-missing\tcomes with the template plans; run `{AGAIN}`" in output
    )
    assert "2 bundle-missing" in output
    assert "bundle-missing" not in project.run("status", "--offline", "--exit-code")

    # What a skill needs is a problem, and is reported once.
    project.needs(BETA, "alpha")
    project.run("skills", "install", "--no-deps", "beta")
    assert set(project.missing()) == {"nested_rules"}
    project.run("status", "--exit-code", code=5)


def test_update_names_parts_that_a_new_version_adds(project) -> None:
    project.bundle("")
    project.install("plans")
    project.bundle(BUNDLE)
    for argv in (("--dry-run",), ("plans",), ()):
        output = project.run("templates", "update", *argv)
        assert "the hook nested_rules (claude) comes with the template plans" in output
    assert project.parts() == set()


def test_remove_keeps_the_parts_and_says_so(project) -> None:
    project.install("plans")
    assert "came with the template stay" in project.run("templates", "remove", "plans")
    assert project.parts() == ALL


# --- sync --------------------------------------------------------------------------

SYNC = 'install_skills: ["plugins/one/skills/other/SKILL.md"]\nhooks:\n  install:\n    kilo: [nested_rules]\n'


@pytest.fixture
def synced(project):
    project.needs("plugins/one/skills/other/SKILL.md", "none")
    project.configure(SYNC)
    return project


def test_sync_keeps_the_bundle_but_adds_none_of_it(synced) -> None:
    synced.install("plans")
    output = synced.run("skills", "sync")
    assert f"note: keeping {ALPHA} (needed by the template plans)" in output
    output = synced.run("hooks", "sync")
    assert "keeping nested_rules (claude) (needed by the template plans)" in output
    assert synced.parts() == {*ALL, "other"}

    synced.run("skills", "remove", "alpha", "beta")
    synced.run("hooks", "remove", "--agent", "claude")
    synced.run("skills", "sync")
    synced.run("hooks", "sync")
    assert synced.parts() == {"other", "nested_rules"}  # nested_rules for kilo, as listed

    synced.install("plans")
    synced.run("templates", "remove", "plans")
    synced.run("skills", "sync")
    assert synced.parts() == {"other", "nested_rules"}


@pytest.mark.parametrize("broken", ["catalog", "lock"])
def test_sync_stops_when_it_cannot_tell_what_belongs_to_a_template(synced, broken) -> None:
    synced.install("plans")
    if broken == "catalog":
        os.rename(synced.source / "core", synced.source / "elsewhere")
    else:
        (synced.root / "skill-tools.templates.lock").write_text("a: [\n", encoding="utf-8")
    code = 2 if broken == "catalog" else 4
    synced.run("skills", "sync", code=code)
    synced.run("hooks", "sync", code=code)
    assert synced.parts() == ALL


def test_sync_needs_no_templates_when_nothing_would_go(synced) -> None:
    synced.install("plans", "--no-deps")
    os.rename(synced.source / "core", synced.source / "elsewhere")
    synced.run("skills", "sync")
    synced.run("hooks", "sync")


def test_sync_warns_about_a_template_the_source_dropped(synced) -> None:
    synced.install("plans")
    shutil.rmtree(synced.source / "core/plans")
    shutil.rmtree(synced.source / "core/threads")
    synced.base.release("plans2", "1.0.0")
    toml = synced.source / "core/plans2/template.toml"
    toml.write_text(toml.read_text("utf-8").split("[[includes]]")[0], encoding="utf-8")
    assert "the template plans is not in the source" in synced.run("skills", "sync")
    assert "alpha" not in synced.parts()


def test_sync_locked_reproduces_the_bundle_of_a_fresh_clone(synced) -> None:
    synced.install("plans")
    synced.run("skills", "sync")
    assert main(["lock"], cwd=synced.root) == 0
    shutil.rmtree(synced.root / ".skill-tools")
    shutil.rmtree(synced.root / ".claude")
    synced.run("skills", "sync", "--locked")
    assert synced.parts() == {"alpha", "beta", "other"}
