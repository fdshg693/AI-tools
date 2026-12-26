"""``meta.needs_skills`` / ``needs_hooks``: what is missing, and what each command does about it."""

from __future__ import annotations

import json
import shutil
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest
import yaml

from skill_tools.catalog import discover_catalog
from skill_tools.cli import main
from skill_tools.config import create_source, load_config
from skill_tools.models import CatalogError
from skill_tools.needs import skill_requirements

ALPHA = "plugins/one/skills/alpha/SKILL.md"
BETA = "plugins/two/beta/SKILL.md"
GAMMA = "plugins/two/gamma/SKILL.md"
HOOK_FIX = "hooks install --agent claude nested_rules"


class Env:
    def __init__(self, tmp: Path, source: Path, config: Path, home: Path, capsys) -> None:
        self.source, self.config, self.home, self._capsys = source, config, home, capsys
        self.project = (tmp / "project").resolve()
        self.project.mkdir()
        self._base = config.read_text(encoding="utf-8")

    def skill(
        self, canonical_id: str, *, skills: str = "none", hooks: str = "none", body=""
    ) -> None:
        path = self.source / canonical_id
        path.parent.mkdir(parents=True, exist_ok=True)
        name = path.parent.name
        path.write_text(
            f"---\nname: {name}\ndescription: d\nmeta:\n  needs_skills: {skills}\n"
            f"  needs_hooks: {hooks}\n---\n# {name}\n{body}",
            encoding="utf-8",
        )

    def configure(self, body: str) -> None:
        self.config.write_text(self._base + body, encoding="utf-8")

    def run(self, *argv: str, config: bool = True, cwd: Path | None = None) -> tuple[int, str, str]:
        extra = ["--config", str(self.config)] if config else []
        code = main([*argv, *extra], cwd=cwd or self.project)
        captured = self._capsys.readouterr()
        return code, captured.out, captured.err

    def ok(self, *argv: str, config: bool = True) -> str:
        code, out, err = self.run(*argv, config=config)
        assert code == 0, err
        return out + err

    def needs(self, *argv: str) -> list[dict]:
        code, out, err = self.run("status", "--json", *argv)
        assert code == 0, err
        return json.loads(out)["scopes"][0]["needs"]

    def managed(self) -> set[str]:
        path = self.project / ".skill-tools" / "manifest.json"
        if not path.exists():
            return set()
        data = json.loads(path.read_text("utf-8"))
        return {e["canonicalId"] for e in data["entries"]} | {e["hookId"] for e in data["hooks"]}


@pytest.fixture
def env(tmp_path, make_repo, make_hook_repo, hook_catalog, write_config, isolated_home, capsys):
    source = make_hook_repo(make_repo(tmp_path / "source"), hook_catalog)
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    result = Env(tmp_path, source, config, isolated_home["home"], capsys)
    result.skill(ALPHA, skills="beta")
    return result


def test_catalog_reads_needs_and_ignores_unusable_values(env) -> None:
    env.skill(ALPHA, skills="beta, none , beta", hooks="[nested_rules]")
    config = load_config(env.config)
    record = next(r for r in discover_catalog(create_source(config)) if r.canonical_id == ALPHA)
    assert record.needs.skills == ("beta",)
    assert record.needs.hooks == ()


# --- requirements ----------------------------------------------------------------

_TOOLS = (SimpleNamespace(key="one", path=PurePosixPath("tools/one")),)


def _source(content: bytes | OSError) -> SimpleNamespace:
    def read_file(path: PurePosixPath) -> bytes:
        assert path == PurePosixPath("x/SKILL.md")
        if isinstance(content, OSError):
            raise content
        return content

    return SimpleNamespace(read_file=read_file)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("tail", ["", "newline"])
def test_requirements_are_read_from_meta(newline: str, tail: str) -> None:
    lines = [
        "---",
        "meta:",
        "  requires_repo_tools: tools/one, unknown, none",
        "  requires_env: B, , A",
        "---",
    ]
    text = newline.join(lines) + (newline if tail else "")
    assert skill_requirements(_source(text.encode()), "x/SKILL.md", _TOOLS) == (
        ("one",),
        ("B", "A"),
    )


@pytest.mark.parametrize("body", ["name: a", "meta: {}"])
def test_requirements_without_meta_values_are_empty(body: str) -> None:
    content = f"---\n{body}\n---\n".encode()
    assert skill_requirements(_source(content), "x/SKILL.md", _TOOLS) == ((), ())


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "YAML frontmatter is missing or incomplete"),
        (b"\xef\xbb\xbf---\nmeta: {}\n---\n", "YAML frontmatter is missing or incomplete"),
        (b"---\n---\n", "YAML frontmatter is missing or incomplete"),
        (b"---\nmeta: {}\n----\n", "YAML frontmatter is missing or incomplete"),
        (b"---\n\n---\n", "frontmatter metadata must be a mapping"),
        (b"---\n- a\n---\n", "frontmatter metadata must be a mapping"),
        (b"---\nmeta:\n---\n", "frontmatter metadata must be a mapping"),
        (b"---\nmeta: []\n---\n", "frontmatter metadata must be a mapping"),
        (b"---\nmeta: text\n---\n", "frontmatter metadata must be a mapping"),
    ],
)
def test_requirements_reject_bad_frontmatter(content: bytes, message: str) -> None:
    with pytest.raises(CatalogError) as caught:
        skill_requirements(_source(content), "x/SKILL.md", _TOOLS)
    assert str(caught.value) == f"x/SKILL.md: {message}"


def test_requirements_report_yaml_error_details() -> None:
    with pytest.raises(yaml.YAMLError) as expected:
        yaml.safe_load("meta: [")
    with pytest.raises(CatalogError) as caught:
        skill_requirements(_source(b"---\nmeta: [\n---\n"), "x/SKILL.md", _TOOLS)
    assert str(caught.value) == f"x/SKILL.md: invalid YAML frontmatter: {expected.value}"


def test_requirements_report_an_unreadable_file() -> None:
    with pytest.raises(CatalogError) as caught:
        skill_requirements(_source(OSError("boom")), "x/SKILL.md", _TOOLS)
    assert str(caught.value) == "x/SKILL.md: could not read skill metadata: boom"


def test_requirements_report_non_utf8() -> None:
    with pytest.raises(UnicodeDecodeError) as expected:
        b"\xff".decode("utf-8")
    with pytest.raises(CatalogError) as caught:
        skill_requirements(_source(b"\xff"), "x/SKILL.md", _TOOLS)
    assert str(caught.value) == f"x/SKILL.md: could not read skill metadata: {expected.value}"


# --- status ----------------------------------------------------------------------


@pytest.mark.parametrize("offline", [(), ("--offline",)])
def test_status_reports_a_missing_skill_until_it_is_installed(env, offline) -> None:
    env.ok("skills", "install", "--no-deps", "alpha")
    assert env.needs(*offline) == [
        {
            "kind": "skill",
            "name": "beta",
            "agent": None,
            "neededBy": ["alpha"],
            "state": "needs-missing",
            "fix": "skill-tools skills install beta",
        }
    ]
    code, out, err = env.run("status", "--exit-code", *offline)
    assert code == 5
    assert "skill\tbeta\t-\tneeds-missing\tneeded by alpha; run `skill-tools skills" in out
    assert "1 needs-missing" in err

    env.ok("skills", "install", "beta")
    assert env.needs(*offline) == []
    assert env.run("status", "--exit-code", *offline)[0] == 0


def test_status_reads_the_installed_skill_not_the_source(env) -> None:
    env.ok("skills", "install", "--no-deps", "alpha")
    env.skill(ALPHA)
    assert [need["name"] for need in env.needs()] == ["beta"]


@pytest.mark.parametrize("place", ["project", "home"])
def test_an_unmanaged_copy_meets_a_need(env, place) -> None:
    env.ok("skills", "install", "--no-deps", "alpha")
    copy = (env.project if place == "project" else env.home) / ".claude" / "skills" / "beta"
    shutil.copytree((env.source / BETA).parent, copy)
    assert env.needs() == []


def test_user_wide_parts_meet_a_need(env) -> None:
    env.skill(ALPHA, skills="beta", hooks="nested_rules")
    env.ok("skills", "install", "--no-deps", "alpha")
    assert len(env.needs()) == 2
    env.ok("skills", "install", "--global", "beta")
    env.ok("hooks", "install", "--global", "--agent", "claude", "nested_rules")
    assert env.needs() == []


def test_a_project_copy_does_not_meet_the_need_of_a_user_wide_skill(env) -> None:
    env.ok("skills", "install", "--no-deps", "--global", "alpha")
    env.ok("skills", "install", "beta")
    (need,) = env.needs("--global")
    assert need["fix"] == "skill-tools skills install --global beta"


def test_a_hook_is_needed_for_the_agent_that_reads_the_skill(env) -> None:
    env.skill(ALPHA, hooks="nested_rules")
    targets = "targets:\n  codex:\n    destination: .agents/skills\n  other:\n    destination: x\n"
    env.configure(targets)
    env.ok("skills", "install", "--no-deps", "--target", "codex,other", "alpha")
    # The hook does not exist for codex, and nothing says who reads `other`.
    assert env.needs() == []
    assert [need["agent"] for need in env.needs("--offline")] == ["codex"]
    env.configure(targets + "hooks:\n  default_agents: [claude]\n")
    (need,) = env.needs()
    assert need["fix"] == f"skill-tools {HOOK_FIX}"


def test_needs_skip_silences_and_requires_a_reason(env) -> None:
    env.ok("skills", "install", "--no-deps", "alpha")
    env.configure("needs:\n  skip:\n    beta: from a plugin\n")
    assert env.needs() == env.needs("--offline") == []
    assert "needs.skip: beta" in env.ok("config", "show")
    for bad in ("skip:\n    beta: ''", "skip: [beta]", "other: 1"):
        env.configure(f"needs:\n  {bad}\n")
        assert env.run("status")[0] == 2


# --- skills sync -----------------------------------------------------------------


def test_sync_installs_and_keeps_needed_skills_through_a_cycle(env) -> None:
    env.skill(BETA, skills="gamma")
    env.skill(GAMMA, skills="alpha")
    env.configure("install_skills: [alpha]\n")
    assert f"note: adding {GAMMA} (needed by beta)" in env.ok("skills", "sync")
    assert env.managed() == {ALPHA, BETA, GAMMA}
    out = env.ok("skills", "sync")
    assert "(no changes)" in out
    assert f"note: keeping {BETA} (needed by alpha)" in out
    # The installed SKILL.md decides, unless this sync updates it.
    env.skill(ALPHA)
    env.ok("skills", "sync")
    assert env.managed() == {ALPHA, BETA, GAMMA}
    env.ok("skills", "sync", "--update")
    assert env.managed() == {ALPHA}


def test_sync_keeps_needs_of_a_skill_whose_directory_is_gone(env) -> None:
    env.configure("install_skills: [alpha]\n")
    env.ok("skills", "sync")
    shutil.rmtree(env.project / ".claude" / "skills" / "alpha")
    env.ok("skills", "sync")
    assert env.managed() == {ALPHA, BETA}


def test_sync_leaves_out_skipped_and_user_wide_skills(env) -> None:
    env.configure("install_skills: [alpha]\nneeds:\n  skip:\n    beta: not here\n")
    env.ok("skills", "sync")
    assert env.managed() == {ALPHA}
    env.configure("install_skills: [alpha]\n")
    env.ok("skills", "install", "--global", "beta")
    env.ok("skills", "sync")
    assert env.managed() == {ALPHA}


def test_sync_warns_about_hooks_and_unknown_skills(env) -> None:
    env.skill(ALPHA, skills="nowhere", hooks="nested_rules")
    env.configure("install_skills: [alpha]\n")
    out = env.ok("skills", "sync")
    assert "the skill nowhere is not installed but needed by alpha" in out
    assert HOOK_FIX in out
    assert env.managed() == {ALPHA}


def test_sync_locked_covers_needed_skills(env) -> None:
    env.skill(ALPHA)
    env.configure("install_skills: [alpha]\n")
    env.ok("skills", "sync")
    env.ok("lock", config=False)
    env.skill(ALPHA, skills="beta")
    env.ok("skills", "update")
    env.ok("lock", config=False)  # the lock now has the new alpha, but not beta
    code, out, err = env.run("skills", "sync", "--locked")
    assert code == 4
    assert f"not in lockfile\t{BETA}" in out
    assert "without --locked, then `skill-tools lock`" in err
    env.ok("skills", "sync")
    env.ok("lock", config=False)
    # A user-wide copy on this device must not make the locked list look different.
    shutil.rmtree(env.project / ".skill-tools")
    shutil.rmtree(env.project / ".claude")
    env.ok("skills", "install", "--global", "beta")
    env.ok("skills", "sync", "--locked")
    assert env.managed() == {ALPHA, BETA}


# --- hooks sync / remove / update ------------------------------------------------


def test_hooks_sync_keeps_a_needed_hook_but_adds_none(env) -> None:
    env.skill(ALPHA, hooks="nested_rules")
    env.configure("hooks:\n  install:\n    claude: []\n")
    env.ok("skills", "install", "--no-deps", "alpha")
    env.ok("hooks", "sync")
    assert env.managed() == {ALPHA}
    env.ok("hooks", "install", "--agent", "claude", "nested_rules")
    out = env.ok("hooks", "sync")
    assert "note: keeping nested_rules (claude) (needed by alpha)" in out
    assert env.managed() == {ALPHA, "nested_rules"}
    env.configure("hooks:\n  install:\n    claude: []\nneeds:\n  skip:\n    nested_rules: no\n")
    # YAML reads a bare `no` as false, which is not a reason.
    assert env.run("hooks", "sync")[0] == 2
    env.configure("hooks:\n  install:\n    claude: []\nneeds:\n  skip:\n    nested_rules: x\n")
    env.ok("hooks", "sync")
    assert env.managed() == {ALPHA}


def test_remove_warns_only_while_a_skill_needs_the_part(env) -> None:
    env.skill(ALPHA, skills="beta", hooks="nested_rules")
    env.ok("skills", "install", "alpha", "beta")
    still = "the skill beta is still needed by alpha"
    assert still in env.ok("skills", "remove", "--dry-run", "beta", config=False)
    assert "still needed" not in env.ok("skills", "remove", "--dry-run", config=False)
    assert "still needed" not in env.ok("skills", "remove", "--dry-run", "alpha", config=False)
    assert "nested_rules (claude) is still needed by alpha" in env.ok(
        "hooks", "remove", "nested_rules", config=False
    )
    assert still in env.ok("skills", "remove", "beta", config=False)
    assert env.managed() == {ALPHA}


def test_remove_keep_files_still_provides_the_skill(env) -> None:
    env.ok("skills", "install", "alpha", "beta")
    out = env.ok("skills", "remove", "--keep-files", "beta", config=False)
    assert "still needed" not in out


def test_remove_works_with_a_broken_config(env) -> None:
    env.ok("skills", "install", "alpha", "beta")
    (env.project / "skill-tools.yaml").write_text("nonsense: 1\n", encoding="utf-8")
    assert "is still needed by alpha" in env.ok("skills", "remove", "beta", config=False)
    assert env.managed() == {ALPHA}


def test_update_warns_about_needs_the_new_version_adds(env) -> None:
    env.skill(ALPHA)
    env.ok("skills", "install", "alpha")
    env.skill(ALPHA, skills="beta", hooks="nested_rules")
    for argv in (("--dry-run",), ()):
        out = env.ok("skills", "update", *argv)
        assert "the skill beta is not installed but needed by alpha" in out
        assert HOOK_FIX in out
    env.ok("hooks", "install", "--agent", "kilo", "nested_rules")
    assert HOOK_FIX in env.ok("hooks", "update")


# --- skills install --------------------------------------------------------------


def _settings(env) -> str:
    path = env.project / ".claude" / "settings.json"
    return path.read_text("utf-8") if path.exists() else ""


@pytest.mark.parametrize("mode", ["copy", "link"])
def test_install_adds_all_needed_parts_through_a_cycle(env, mode) -> None:
    env.skill(ALPHA, skills="beta", hooks="nested_rules")
    env.skill(BETA, skills="gamma")
    env.skill(GAMMA, skills="alpha")
    dry = env.ok("skills", "install", "--mode", mode, "--dry-run", "alpha")
    assert env.managed() == set()
    assert "would register\tnested_rules\tclaude" in dry
    out = env.ok("skills", "install", "--mode", mode, "alpha")
    for text in (dry, out):
        assert f"note: adding {BETA} (needed by alpha)" in text
        assert f"note: adding {GAMMA} (needed by beta)" in text
        assert "note: adding the hook nested_rules (claude) (needed by alpha)" in text
    assert env.managed() == {ALPHA, BETA, GAMMA, "nested_rules"}
    assert "nested_rules.py" in _settings(env)
    assert env.run("status", "--exit-code")[0] == 0


def test_install_again_adds_only_what_is_missing(env) -> None:
    env.skill(ALPHA, skills="beta", hooks="nested_rules")
    env.skill(BETA, skills="gamma")
    env.skill(GAMMA)
    env.ok("skills", "install", "alpha")
    env.ok("hooks", "remove", "nested_rules", config=False)
    env.ok("skills", "remove", "gamma", config=False)
    edited = env.project / ".claude" / "skills" / "alpha" / "SKILL.md"
    edited.write_text(edited.read_text("utf-8") + "mine\n", encoding="utf-8")
    assert env.run("status", "--exit-code")[0] == 5
    out = env.ok("skills", "install", "alpha")
    assert f"note: {ALPHA} is already installed; adding only what is missing" in out
    assert "(needed by beta)" in out
    assert edited.read_text("utf-8").endswith("mine\n")
    assert env.managed() == {ALPHA, BETA, GAMMA, "nested_rules"}
    # Nothing is missing now, so the skill itself is the conflict it always was.
    code, _, err = env.run("skills", "install", "alpha")
    assert code == 4
    assert "skill already exists" in err


def test_install_again_places_new_skills_next_to_a_repaired_one(env) -> None:
    env.ok("skills", "install", "--no-deps", "alpha")
    env.skill(GAMMA)
    env.ok("skills", "install", "alpha", "gamma")
    assert env.managed() == {ALPHA, BETA, GAMMA}


def test_install_no_deps_only_warns(env) -> None:
    env.skill(ALPHA, skills="beta", hooks="nested_rules")
    for argv in (("--dry-run",), ()):
        out = env.ok("skills", "install", "--no-deps", *argv, "alpha")
        assert "the skill beta is not installed but needed by alpha" in out
        assert HOOK_FIX in out
    assert env.managed() == {ALPHA}
    assert env.run("skills", "install", "--no-deps", "alpha")[0] == 4


def test_overwrite_leaves_needed_parts_alone(env) -> None:
    env.ok("skills", "install", "alpha")
    beta = env.project / ".claude" / "skills" / "beta" / "SKILL.md"
    beta.write_text("mine\n", encoding="utf-8")
    env.skill(ALPHA, skills="beta, gamma")
    env.skill(GAMMA)
    # beta's name cannot be read any more, but its record still says what it is.
    env.ok("skills", "install", "--overwrite", "alpha")
    assert beta.read_text("utf-8") == "mine\n"
    assert env.managed() == {ALPHA, BETA, GAMMA}
    shutil.rmtree(env.project / ".skill-tools")
    beta.unlink()
    (beta.parent / "notes.txt").write_text("mine\n", encoding="utf-8")
    code, _, err = env.run("skills", "install", "--overwrite", "alpha")
    assert code == 4
    assert "is needed by alpha, but" in err
    assert env.managed() == set()


def test_install_places_needed_skills_at_every_target(env) -> None:
    env.configure(
        "targets:\n  claude:\n    destination: .claude/skills\n"
        "  codex:\n    destination: .agents/skills\n"
    )
    env.ok("skills", "install", "--target", "claude,codex", "alpha")
    for place in (".claude", ".agents"):
        assert (env.project / place / "skills" / "beta" / "SKILL.md").is_file()


def test_install_uses_parts_that_are_already_there(env) -> None:
    env.skill(ALPHA, skills="beta", hooks="nested_rules")
    env.ok("skills", "install", "--global", "beta")
    env.ok("hooks", "install", "--global", "--agent", "claude", "nested_rules")
    env.ok("skills", "install", "alpha")
    assert env.managed() == {ALPHA}


def test_global_install_adds_parts_user_wide(env) -> None:
    env.skill(ALPHA, skills="beta", hooks="nested_rules")
    env.ok("skills", "install", "--global", "alpha")
    assert (env.home / ".claude" / "skills" / "beta" / "SKILL.md").is_file()
    assert "nested_rules.py" in (env.home / ".claude" / "settings.json").read_text("utf-8")
    assert env.managed() == set()
    assert env.needs("--global") == []


def test_install_goes_on_without_parts_that_cannot_be_had(env, monkeypatch) -> None:
    env.skill(ALPHA, skills="nowhere", hooks="no_such_hook, repo_only, nested_rules")
    out = env.ok("skills", "install", "--agent", "codex", "alpha")
    assert "alpha needs the skill nowhere" in out
    assert "the hook no_such_hook, needed by alpha, is not in the source" in out
    assert "the hook nested_rules, needed by alpha, does not support codex" in out
    assert env.managed() == {ALPHA}
    out = env.ok("skills", "install", "--overwrite", "alpha")
    assert "the hook repo_only, needed by alpha, is not distributable" in out
    assert env.managed() == {ALPHA, "nested_rules"}
    monkeypatch.setattr("skill_tools.cli.needs_install.supports_global", lambda agent: False)
    out = env.ok("skills", "install", "--global", "alpha")
    assert "the hook nested_rules, needed by alpha, cannot be installed with --global" in out


def test_install_stops_when_the_agent_is_unknown(env) -> None:
    env.skill(ALPHA, hooks="nested_rules")
    env.configure("targets:\n  other:\n    destination: x\n")
    code, _, err = env.run("skills", "install", "--target", "other", "alpha")
    assert code == 2
    assert "pass --agent" in err
    assert not (env.project / "x").exists()
    env.ok("skills", "install", "--target", "other", "--agent", "claude", "alpha")
    assert env.managed() == {ALPHA, "nested_rules"}
    assert env.run("skills", "install", "--agent", "nobody", "alpha")[0] == 2


def test_a_hook_conflict_stops_before_the_skills_are_written(env) -> None:
    env.skill(ALPHA, skills="beta", hooks="nested_rules")
    mine = env.project / ".claude" / "hooks" / "nested_rules.py"
    mine.parent.mkdir(parents=True)
    mine.write_text("mine\n", encoding="utf-8")
    code, _, err = env.run("skills", "install", "--overwrite", "alpha")
    assert code == 4
    assert "nothing was changed" in err
    assert env.managed() == set()
    assert not (env.project / ".claude" / "skills").exists()
    assert mine.read_text("utf-8") == "mine\n"


def test_a_failure_after_the_skills_is_completed_by_the_same_command(env, monkeypatch) -> None:
    from skill_tools.cli import needs_install
    from skill_tools.models import InstallError

    env.skill(ALPHA, hooks="nested_rules")
    real = needs_install.apply_hook_changes

    def fail(*args, dry_run, **kwargs):
        if not dry_run:
            raise InstallError("settings changed")
        return real(*args, dry_run=dry_run, **kwargs)

    monkeypatch.setattr(needs_install, "apply_hook_changes", fail)
    code, _, err = env.run("skills", "install", "alpha")
    assert code == 4
    assert "run the same command again" in err
    assert env.managed() == {ALPHA}
    monkeypatch.setattr(needs_install, "apply_hook_changes", real)
    env.ok("skills", "install", "alpha")
    assert env.managed() == {ALPHA, "nested_rules"}


def test_install_leaves_out_skipped_parts(env) -> None:
    env.skill(ALPHA, skills="beta", hooks="nested_rules")
    env.configure("needs:\n  skip:\n    beta: plugin\n    nested_rules: by hand\n")
    env.ok("skills", "install", "alpha")
    assert env.managed() == {ALPHA}


def test_install_names_related_skills_once(env) -> None:
    path = env.source / ALPHA
    env.skill(GAMMA)
    path.write_text(
        path.read_text("utf-8").replace(
            "meta:\n", "meta:\n  requires_skills: beta, gamma, vendor:other\n"
        ),
        encoding="utf-8",
    )
    # beta is needed and installed; vendor:other is not a skill of this source.
    out = env.ok("skills", "install", "alpha")
    assert "related: gamma (not installed, optional)" in out
    env.ok("skills", "install", "gamma")
    assert "related:" not in env.ok("skills", "install", "--overwrite", "alpha")


def test_install_records_the_needed_parts_in_the_lockfile(env) -> None:
    env.skill(ALPHA, skills="beta", hooks="nested_rules")
    env.configure("lockfile: true\n")
    env.ok("skills", "install", "alpha")
    lock = (env.project / "skill-tools.lock").read_text("utf-8")
    assert BETA in lock and "nested_rules" in lock


# --- hooks install / tools install -----------------------------------------------


def test_hooks_install_names_the_skill_it_is_for(env) -> None:
    env.skill(ALPHA, hooks="nested_rules")
    out = env.ok("hooks", "install", "--agent", "claude", "nested_rules")
    assert "is for the skill alpha, which is not installed" in out
    assert "`skill-tools skills install alpha`" in out
    env.ok("skills", "install", "alpha")
    env.ok("hooks", "remove", "nested_rules", config=False)
    assert "is for the skill" not in env.ok("hooks", "install", "--agent", "claude", "nested_rules")


def test_hooks_install_works_without_a_readable_skill_catalog(env) -> None:
    (env.source / "ai-tools.yaml").write_text("tools: 1\n", encoding="utf-8")
    env.ok("hooks", "install", "--agent", "claude", "nested_rules")
    assert env.managed() == {"nested_rules"}


def test_tools_install_names_the_skills_that_use_the_tool(env, monkeypatch) -> None:
    monkeypatch.setattr("skill_tools.cli.tools_cmd.install_repo_tools", lambda *args: ())
    for canonical_id, value in ((ALPHA, "alpha-tool"), (BETA, "tools/alpha-tool")):
        env.skill(canonical_id)
        path = env.source / canonical_id
        text = path.read_text("utf-8").replace(
            "meta:\n", f"meta:\n  requires_repo_tools: {value}\n"
        )
        path.write_text(text, encoding="utf-8")
    out = env.ok("tools", "install", "alpha-tool", "beta-tool")
    assert "note: skills that use alpha-tool: alpha, beta" in out
    assert "use beta-tool" not in out


def test_unfetched_hook_catalog_stops_before_writing_but_not_after(env, fake_github) -> None:
    env.skill(ALPHA, hooks="nested_rules")
    github = fake_github.add_directory(env.source, ["plugins", "hooks", "tools"])
    fake_github.limited_trees.add("o/hooks")

    code, _, err = env.run("skills", "install", "--agent", "claude", "alpha", *github)
    assert code == 3
    assert "could not read submodule hooks" in err
    assert not (env.project / ".claude").exists()
    assert env.managed() == set()

    # Here the hook catalog is only read for the closing warnings.
    out = env.ok("skills", "install", "--no-deps", "--agent", "claude", "alpha", *github)
    assert "could not check which agents the needed hooks support" in out
    assert HOOK_FIX in out
    assert env.managed() == {ALPHA}

    assert env.run("status", *github)[0] == 3
