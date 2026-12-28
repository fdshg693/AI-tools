"""What `skills update` / `skills sync --update` / `store update` say about an update."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from skill_tools.cli import main
from skill_tools.install.state import load_project_manifest

ALPHA_ID = "plugins/one/skills/alpha/SKILL.md"
ALPHA_DIR = Path("plugins/one/skills/alpha")
INSTALLED = Path(".claude/skills/alpha")

CHANGELOG = """\
# Changelog

## 1.2.0 - 2026-03-01

### Changed

- `run` を `start` に変えた。

### 導入先の作業

- スクリプトの `run` を置き換える。

## 1.1.0 - 2026-02-01

- 小さな追加。

## 1.0.0 - 2026-01-01

- 最初の版。
"""
SHOWN = """\
  CHANGELOG 1.0.0 -> 1.2.0:
    ## 1.2.0 - 2026-03-01

    ### Changed

    - `run` を `start` に変えた。

    ### 導入先の作業

    - スクリプトの `run` を置き換える。

    ## 1.1.0 - 2026-02-01

    - 小さな追加。
"""
FILES = """\
  changed: SKILL.md
  added: references/new.md
  removed: references/guide.md
"""


class Env:
    def __init__(self, tmp_path: Path, source: Path, config: Path) -> None:
        self.source = source
        self.config = config
        self.root = (tmp_path / "project").resolve()
        self.root.mkdir()
        self.skill("1.0.0")

    @property
    def alpha(self) -> Path:
        return self.source / ALPHA_DIR

    def skill(self, version: str | None, body: str = "# alpha\n") -> None:
        meta = "" if version is None else f"meta:\n  version: {version}\n"
        (self.alpha / "SKILL.md").write_text(
            f"---\nname: alpha\ndescription: Description for alpha\n{meta}---\n\n{body}",
            encoding="utf-8",
        )

    def changelog(self, text: str = CHANGELOG) -> None:
        (self.alpha / "CHANGELOG.md").write_text(text, encoding="utf-8")

    def release(self) -> None:
        """1.2.0: SKILL.md changed, one file added, one removed, and a CHANGELOG."""

        self.skill("1.2.0")
        (self.alpha / "references" / "guide.md").unlink()
        (self.alpha / "references" / "new.md").write_text("new\n", encoding="utf-8")
        self.changelog()

    def run(self, *argv: str, cwd: Path | None = None) -> int:
        return main([*argv, "--config", str(self.config)], cwd=cwd or self.root)


@pytest.fixture
def env(tmp_path: Path, make_repo, write_config) -> Env:
    source = make_repo(tmp_path / "source").resolve()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    with config.open("a", encoding="utf-8") as stream:
        stream.write(f"store:\n  path: {(tmp_path / 'store').resolve().as_posix()}\n")
    return Env(tmp_path, source, config)


def _details(out: str) -> str:
    """The indented lines below the update lines (blank CHANGELOG lines included)."""

    return "".join(line for line in out.splitlines(True) if line[0] in " \n")


@pytest.mark.parametrize("mode", ["copy", "link"])
def test_update_and_dry_run_show_files_and_changelog(env: Env, mode: str, capsys) -> None:
    assert env.run("skills", "install", "--mode", mode, "alpha") == 0
    env.release()
    capsys.readouterr()

    assert env.run("skills", "update", "--dry-run") == 0
    planned = capsys.readouterr().out
    assert env.run("skills", "update") == 0
    done = capsys.readouterr().out

    assert planned.startswith(f"would update\t{ALPHA_ID}\t.claude/skills/alpha\t1.0.0 -> 1.2.0")
    assert _details(planned) == FILES + SHOWN
    assert done == planned.replace("would update", "update")
    assert (env.root / INSTALLED / "references" / "new.md").is_file()
    assert not (env.root / INSTALLED / "CHANGELOG.md").exists()


def test_global_update_shows_the_same(env: Env, isolated_home, capsys) -> None:
    assert env.run("skills", "install", "--global", "alpha") == 0
    env.release()
    capsys.readouterr()

    assert env.run("skills", "update", "--global") == 0
    assert _details(capsys.readouterr().out) == FILES + SHOWN


def test_github_source_shows_the_same(env: Env, fake_github, tmp_path: Path, capsys) -> None:
    args = fake_github.add_directory(env.source, ())
    assert main(["skills", "install", *args, "alpha"], cwd=env.root) == 0
    env.release()
    fake_github.add_directory(env.source, ())
    capsys.readouterr()

    assert main(["skills", "update", *args, "--dry-run"], cwd=env.root) == 0
    assert _details(capsys.readouterr().out) == FILES + SHOWN


def test_sync_update_shows_the_same(env: Env, capsys) -> None:
    with env.config.open("a", encoding="utf-8") as stream:
        stream.write("install_skills: [alpha]\n")
    assert env.run("skills", "sync") == 0
    env.release()
    capsys.readouterr()

    assert env.run("skills", "sync", "--update", "--dry-run") == 0
    assert _details(capsys.readouterr().out) == FILES + SHOWN


def test_store_update_shows_the_same(env: Env, capsys) -> None:
    assert env.run("skills", "install", "--mode", "link", "alpha") == 0
    env.release()
    capsys.readouterr()

    assert env.run("store", "update", "--dry-run") == 0
    assert _details(capsys.readouterr().out) == FILES + SHOWN
    assert env.run("store", "update") == 0
    assert _details(capsys.readouterr().out) == FILES + SHOWN
    assert env.run("store", "update") == 0
    assert _details(capsys.readouterr().out) == "  (no files changed in the source)\n"


def test_without_a_changelog_only_the_files_are_shown(env: Env, capsys) -> None:
    assert env.run("skills", "install", "alpha") == 0
    env.skill("1.1.0")
    capsys.readouterr()

    assert env.run("skills", "update") == 0
    assert _details(capsys.readouterr().out) == "  changed: SKILL.md\n"


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        (None, "1.2.0", "the installed version is not recorded"),
        ("1.0.0", None, "the skill has no version in the source"),
        ("1.2.0", "1.2.0", "version 1.2.0 was not bumped"),
        ("1.2.0", "1.1.0", "version 1.1.0 went down from 1.2.0"),
        ("1.0.0", "2.0.0-beta", "version 2.0.0-beta is not in the form X.Y.Z"),
        ("1.2.0", "1.3.0", "it has no entry after 1.2.0 up to 1.3.0"),
    ],
)
def test_a_changelog_that_cannot_be_used_says_why(env: Env, old, new, reason, capsys) -> None:
    env.skill(old)
    env.changelog()
    assert env.run("skills", "install", "alpha") == 0
    env.skill(new, body="# edited\n")
    capsys.readouterr()

    assert env.run("skills", "update") == 0
    assert _details(capsys.readouterr().out) == (
        f"  changed: SKILL.md\n  CHANGELOG not shown: {reason}\n"
    )


def test_a_changelog_that_is_not_utf8_does_not_stop_the_update(env: Env, capsys) -> None:
    assert env.run("skills", "install", "alpha") == 0
    env.skill("1.1.0")
    (env.alpha / "CHANGELOG.md").write_bytes(b"\xff\xfe")
    capsys.readouterr()

    assert env.run("skills", "update") == 0
    assert "CHANGELOG not shown: it is not UTF-8" in capsys.readouterr().out


def test_a_changelog_only_edit_is_not_an_update(env: Env, capsys) -> None:
    assert env.run("skills", "install", "alpha") == 0
    env.changelog()
    capsys.readouterr()

    assert env.run("skills", "update") == 0
    assert capsys.readouterr().out.startswith("unchanged\t")


@pytest.mark.parametrize("mode", ["copy", "link"])
def test_local_edits_are_not_shown_as_changes_of_the_update(env: Env, mode: str, capsys) -> None:
    env.changelog()
    assert env.run("skills", "install", "--mode", mode, "alpha") == 0
    (env.root / INSTALLED / "references" / "guide.md").write_text("mine\n", encoding="utf-8")
    capsys.readouterr()

    assert env.run("skills", "update", "--force", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "not bumped" not in out
    assert _details(out) == "  (no files changed in the source)\n"

    env.skill("1.1.0")
    assert env.run("skills", "update", "--force") == 0
    out = capsys.readouterr().out
    assert "changed: SKILL.md" in out and "guide.md" not in out


def test_one_changelog_for_several_targets(env: Env, capsys) -> None:
    with env.config.open("a", encoding="utf-8") as stream:
        stream.write(
            "targets:\n  claude:\n    destination: .claude/skills\n"
            "  agents:\n    destination: .agents/skills\n"
        )
    assert env.run("skills", "install", "--target", "claude,agents", "alpha") == 0
    env.release()
    capsys.readouterr()

    assert env.run("skills", "update") == 0
    out = capsys.readouterr().out
    assert out.count("  added: references/new.md\n") == 2
    assert out.count("## 1.2.0") == 1
    assert "  CHANGELOG 1.0.0 -> 1.2.0: shown above\n" in out


def test_all_projects_shows_each_range_once(env: Env, tmp_path: Path, capsys) -> None:
    roots = [env.root]
    for name in ("b-project", "c-project"):
        roots.append((tmp_path / name).resolve())
        roots[-1].mkdir()
    for root in roots[:2]:
        assert env.run("skills", "install", "alpha", cwd=root) == 0
    env.skill("1.1.0")
    assert env.run("skills", "install", "alpha", cwd=roots[2]) == 0
    for root in roots:
        shutil.copyfile(env.config, root / "skill-tools.yaml")
    env.release()
    capsys.readouterr()

    assert main(["skills", "update", "--all-projects"], cwd=tmp_path) == 0
    out = capsys.readouterr().out
    assert out.count("  CHANGELOG 1.0.0 -> 1.2.0:\n") == 1
    assert out.count("  CHANGELOG 1.0.0 -> 1.2.0: shown above\n") == 1
    # Another range is another text, although the releases overlap.
    assert out.count("  CHANGELOG 1.1.0 -> 1.2.0:\n") == 1


def test_a_changelog_installed_by_an_older_version_goes_away_once(env: Env, capsys) -> None:
    """Older versions copied CHANGELOG.md; the next update drops it."""

    import skill_tools.install.policy as policy

    env.changelog()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(policy, "DEFAULT_EXCLUDES", policy.DEFAULT_EXCLUDES[:-1])
        assert env.run("skills", "install", "alpha") == 0
    assert (env.root / INSTALLED / "CHANGELOG.md").is_file()
    capsys.readouterr()

    assert env.run("skills", "update") == 0
    assert "  removed: CHANGELOG.md\n" in capsys.readouterr().out
    [entry] = load_project_manifest(env.root)["entries"]
    assert "CHANGELOG.md" not in entry["files"]
    assert env.run("skills", "update") == 0
    assert capsys.readouterr().out.startswith("unchanged\t")
