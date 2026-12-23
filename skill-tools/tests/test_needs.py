"""``meta.needs_skills`` / ``needs_hooks``: what is missing, and what each command does about it."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from skill_tools.catalog import discover_catalog
from skill_tools.cli import main
from skill_tools.config import create_source, load_config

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


# --- status ----------------------------------------------------------------------


@pytest.mark.parametrize("offline", [(), ("--offline",)])
def test_status_reports_a_missing_skill_until_it_is_installed(env, offline) -> None:
    env.ok("skills", "install", "alpha")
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
    env.ok("skills", "install", "alpha")
    env.skill(ALPHA)
    assert [need["name"] for need in env.needs()] == ["beta"]


@pytest.mark.parametrize("place", ["project", "home"])
def test_an_unmanaged_copy_meets_a_need(env, place) -> None:
    env.ok("skills", "install", "alpha")
    copy = (env.project if place == "project" else env.home) / ".claude" / "skills" / "beta"
    shutil.copytree((env.source / BETA).parent, copy)
    assert env.needs() == []


def test_user_wide_parts_meet_a_need(env) -> None:
    env.skill(ALPHA, skills="beta", hooks="nested_rules")
    env.ok("skills", "install", "alpha")
    assert len(env.needs()) == 2
    env.ok("skills", "install", "--global", "beta")
    env.ok("hooks", "install", "--global", "--agent", "claude", "nested_rules")
    assert env.needs() == []


def test_a_project_copy_does_not_meet_the_need_of_a_user_wide_skill(env) -> None:
    env.ok("skills", "install", "--global", "alpha")
    env.ok("skills", "install", "beta")
    (need,) = env.needs("--global")
    assert need["fix"] == "skill-tools skills install --global beta"


def test_a_hook_is_needed_for_the_agent_that_reads_the_skill(env) -> None:
    env.skill(ALPHA, hooks="nested_rules")
    targets = "targets:\n  codex:\n    destination: .agents/skills\n  other:\n    destination: x\n"
    env.configure(targets)
    env.ok("skills", "install", "--target", "codex,other", "alpha")
    # The hook does not exist for codex, and nothing says who reads `other`.
    assert env.needs() == []
    assert [need["agent"] for need in env.needs("--offline")] == ["codex"]
    env.configure(targets + "hooks:\n  default_agents: [claude]\n")
    (need,) = env.needs()
    assert need["fix"] == f"skill-tools {HOOK_FIX}"


def test_needs_skip_silences_and_requires_a_reason(env) -> None:
    env.ok("skills", "install", "alpha")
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
    env.ok("skills", "install", "alpha")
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
    env.ok("hooks", "install", "--agent", "claude", "nested_rules")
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
