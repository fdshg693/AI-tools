"""`skills installed --unmanaged`: skills in the destinations the manifest does not record."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from skill_tools.cli import main
from skill_tools.install.state import manifest_path
from skill_tools.install.policy import BundlePolicy
from skill_tools.install.unmanaged import (
    IDENTICAL,
    MODIFIED,
    FoundDirectory,
    classify,
    destination_candidates,
    directory_hashes,
    find_unmanaged,
)

ALPHA_ID = "plugins/one/skills/alpha/SKILL.md"
BETA_ID = "plugins/two/beta/SKILL.md"
ALPHA_DIR = Path("plugins/one/skills/alpha")


@pytest.fixture
def env(tmp_path: Path, make_repo, write_config):
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    with config.open("a", encoding="utf-8") as stream:
        stream.write(f"store:\n  path: {(tmp_path / 'store').resolve().as_posix()}\n")
    return source, project.resolve(), config


def _copy_alpha(source: Path, destination: Path) -> Path:
    target = destination / "alpha"
    shutil.copytree(source / ALPHA_DIR, target)
    return target


def _unmanaged(config: Path | None, cwd: Path, *argv: str, capsys) -> tuple[int, dict]:
    capsys.readouterr()
    selected = [] if config is None else ["--config", str(config)]
    code = main(["skills", "installed", "--unmanaged", "--json", *selected, *argv], cwd=cwd)
    return code, json.loads(capsys.readouterr().out)


def _skills(payload: dict, scope: int = 0) -> dict[str, dict]:
    return {item["installPath"]: item for item in payload["scopes"][scope]["skills"]}


def test_identical_copy_is_matched_and_cache_files_are_ignored(env, capsys) -> None:
    source, project, config = env
    target = _copy_alpha(source, project / ".claude" / "skills")
    (target / "__pycache__").mkdir()
    (target / "__pycache__" / "x.pyc").write_bytes(b"cache")
    before = sorted(p.name for p in project.iterdir())

    code, payload = _unmanaged(config, project, capsys=capsys)

    alpha = _skills(payload)[".claude/skills/alpha"]
    assert code == 0
    assert alpha["status"] == IDENTICAL
    assert alpha["canonicalIds"] == [ALPHA_ID]
    assert alpha["destination"] == ".claude/skills"
    assert sorted(p.name for p in project.iterdir()) == before


def test_modified_copy_lists_the_differences(env, capsys) -> None:
    source, project, config = env
    target = _copy_alpha(source, project / ".claude" / "skills")
    (target / "references" / "guide.md").write_text("edited\n", encoding="utf-8")
    (target / "notes.txt").write_text("mine\n", encoding="utf-8")

    _, payload = _unmanaged(config, project, capsys=capsys)

    alpha = _skills(payload)[".claude/skills/alpha"]
    assert alpha["status"] == MODIFIED
    assert alpha["canonicalIds"] == [ALPHA_ID]
    assert "modified: references/guide.md" in alpha["detail"]
    assert "extra: notes.txt" in alpha["detail"]


def test_unknown_and_invalid_skill_md_do_not_stop_the_listing(env, capsys) -> None:
    source, project, config = env
    skills = project / ".claude" / "skills"
    (skills / "mine").mkdir(parents=True)
    (skills / "mine" / "SKILL.md").write_text(
        "---\nname: mine\ndescription: d\n---\n", encoding="utf-8"
    )
    (skills / "broken").mkdir()
    (skills / "broken" / "SKILL.md").write_text("no frontmatter\n", encoding="utf-8")
    (skills / "not-a-skill").mkdir()

    code, payload = _unmanaged(config, project, capsys=capsys)

    found = _skills(payload)
    assert code == 0
    assert set(found) == {".claude/skills/mine", ".claude/skills/broken"}
    assert found[".claude/skills/mine"]["status"] == "unknown"
    assert found[".claude/skills/broken"]["status"] == "unknown"
    assert found[".claude/skills/broken"]["detail"].startswith("invalid SKILL.md")


def test_managed_skills_are_not_listed(env, capsys) -> None:
    source, project, config = env
    assert main(["skills", "install", "beta", "--config", str(config)], cwd=project) == 0
    _copy_alpha(source, project / ".claude" / "skills")

    _, payload = _unmanaged(config, project, capsys=capsys)

    assert list(_skills(payload)) == [".claude/skills/alpha"]


def test_target_destinations_are_searched(env, capsys) -> None:
    source, project, config = env
    with config.open("a", encoding="utf-8") as stream:
        stream.write("targets:\n  codex:\n    destination: .codex/skills\n")
    _copy_alpha(source, project / ".codex" / "skills")

    _, payload = _unmanaged(config, project, capsys=capsys)

    alpha = _skills(payload)[".codex/skills/alpha"]
    assert (alpha["status"], alpha["destination"]) == (IDENTICAL, ".codex/skills")


def test_offline_does_not_read_the_source(env, tmp_path, write_config, capsys) -> None:
    source, project, config = env
    _copy_alpha(source, project / ".claude" / "skills")
    missing = write_config(tmp_path / "missing.yaml", tmp_path / "nowhere", tmp_path / "i.json")

    code, payload = _unmanaged(missing, project, "--offline", capsys=capsys)

    alpha = _skills(payload)[".claude/skills/alpha"]
    assert code == 0
    assert (alpha["name"], alpha["status"]) == ("alpha", "unchecked")
    assert payload["scopes"][0]["source"] is None


def test_link_into_the_store_missing_from_the_manifest(env, capsys) -> None:
    source, project, config = env
    args = ["skills", "install", "alpha", "--mode", "link", "--config", str(config)]
    assert main(args, cwd=project) == 0
    manifest_path(project).unlink()

    _, payload = _unmanaged(config, project, capsys=capsys)

    alpha = _skills(payload)[".claude/skills/alpha"]
    assert alpha["status"] == "store-link"


def test_text_output(env, capsys) -> None:
    source, project, config = env
    _copy_alpha(source, project / ".claude" / "skills")
    capsys.readouterr()

    assert main(["skills", "installed", "--unmanaged", "--config", str(config)], cwd=project) == 0
    out, err = capsys.readouterr()
    assert out.splitlines()[0] == "install_path\tname\tstatus\tcanonical_id\tdetail"
    assert f".claude/skills/alpha\talpha\tidentical\t{ALPHA_ID}\t" in out
    assert "summary: 1 identical" in err


def test_options_need_unmanaged_and_plain_listing_is_unchanged(env, capsys) -> None:
    source, project, config = env
    assert main(["skills", "installed", "--offline"], cwd=project) == 2
    assert main(["skills", "installed", "--config", str(config)], cwd=project) == 2
    assert main(["skills", "installed", "--all-projects"], cwd=project) == 2
    assert main(["skills", "installed", "--unmanaged", "--check-lock"], cwd=project) == 2
    capsys.readouterr()
    assert main(["skills", "installed"], cwd=project) == 0
    assert capsys.readouterr().out == "(no managed skills)\n"


def test_global_scope(env, isolated_home, capsys) -> None:
    source, project, config = env
    _copy_alpha(source, isolated_home["home"] / ".claude" / "skills")

    capsys.readouterr()
    args = ["skills", "installed", "--unmanaged", "--global", "--config", str(config)]
    assert main(args, cwd=project) == 0
    out = capsys.readouterr().out
    assert f"~/.claude/skills/alpha\talpha\tidentical\t{ALPHA_ID}" in out


def test_all_projects_walks_the_ledger(env, tmp_path, capsys) -> None:
    source, project, config = env
    shutil.copyfile(config, project / "skill-tools.yaml")
    assert main(["skills", "install", "beta"], cwd=project) == 0
    _copy_alpha(source, project / ".claude" / "skills")

    code, payload = _unmanaged(None, tmp_path, "--all-projects", capsys=capsys)

    assert code == 0
    roots = [scope["root"] for scope in payload["scopes"]]
    assert str(project) in roots
    scope = roots.index(str(project))
    assert _skills(payload, scope)[".claude/skills/alpha"]["status"] == IDENTICAL
    assert (
        main(
            ["skills", "installed", "--unmanaged", "--all-projects", "--config", str(config)],
            cwd=project,
        )
        == 2
    )


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def test_same_name_in_several_plugins_picks_the_equal_one(tmp_path) -> None:
    directory = tmp_path / "alpha"
    directory.mkdir()
    (directory / "SKILL.md").write_text("b", encoding="utf-8")
    found = FoundDirectory(directory, ".claude/skills/alpha", ".claude/skills", name="alpha")
    records = [
        SimpleNamespace(bundle=SimpleNamespace(name="alpha"), canonical_id=cid, version=None)
        for cid in ("one/alpha", "two/alpha")
    ]
    hashes = {"one/alpha": {"SKILL.md": _digest("a")}, "two/alpha": {"SKILL.md": _digest("b")}}
    policy = BundlePolicy()

    result = classify(found, records, policy, lambda r: hashes[r.canonical_id])
    assert (result.status, result.candidates) == (IDENTICAL, ["two/alpha"])

    (directory / "SKILL.md").write_text("c", encoding="utf-8")
    result = classify(found, records, policy, lambda r: hashes[r.canonical_id])
    assert (result.status, result.candidates) == (MODIFIED, ["one/alpha", "two/alpha"])


def test_directory_hashes_apply_the_bundle_policy(tmp_path) -> None:
    (tmp_path / "SKILL.md").write_text("x", encoding="utf-8")
    (tmp_path / ".env").write_text("secret", encoding="utf-8")
    (tmp_path / ".venv" / "lib").mkdir(parents=True)
    (tmp_path / ".venv" / "lib" / "a.py").write_text("x", encoding="utf-8")

    hashes, links = directory_hashes(tmp_path, BundlePolicy())

    assert list(hashes) == [PurePosixPath("SKILL.md").as_posix()]
    assert links == []


def _destinations_config(
    *, targets=None, destinations=None, target_destinations=None, global_values=None
) -> SimpleNamespace:
    resolved = {None: ".claude/skills"} if global_values is None else global_values
    return SimpleNamespace(
        targets=targets or {},
        destinations=destinations or {},
        target_destinations=target_destinations or {},
        global_destination_for=lambda name: resolved[name],
    )


def _find_one(root: Path, content: bytes) -> FoundDirectory:
    directory = root / ".claude" / "skills" / "x"
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_bytes(content)
    (found,) = find_unmanaged(root, _destinations_config(), [], global_scope=False)
    return found


@pytest.mark.parametrize(
    "content",
    [
        b"---\nname: a\n---\nbody\n",
        b"---\r\nname: a\r\n---\r\n",
        b"---\nname: ' a '\n---",
    ],
)
def test_found_skill_takes_the_frontmatter_name(tmp_path: Path, content: bytes) -> None:
    found = _find_one(tmp_path, content)

    assert (found.name, found.error) == ("a", None)


_MISSING = "YAML frontmatter is missing or incomplete"
_NO_NAME = "frontmatter field 'name' must be a non-empty string"


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", _MISSING),
        (b"\xef\xbb\xbf---\nname: a\n---\n", _MISSING),
        (b"\n---\nname: a\n---\n", _MISSING),
        (b"---\n---\n", _MISSING),
        (b"---\nname: a\n----\n", _MISSING),
        (b"---\nname: [\n---\n", "invalid YAML frontmatter"),
        (b"---\n\n---\n", _NO_NAME),
        (b"---\n- a\n---\n", _NO_NAME),
        (b"---\ndescription: d\n---\n", _NO_NAME),
        (b"---\nname: 1\n---\n", _NO_NAME),
        (b"---\nname: '  '\n---\n", _NO_NAME),
    ],
)
def test_found_skill_reports_bad_frontmatter(tmp_path: Path, content: bytes, message: str) -> None:
    found = _find_one(tmp_path, content)

    assert (found.name, found.error) == (None, f"invalid SKILL.md: {message}")


def test_found_skill_reports_non_utf8(tmp_path: Path) -> None:
    with pytest.raises(UnicodeDecodeError) as expected:
        b"\xff".decode("utf-8")

    found = _find_one(tmp_path, b"\xff")

    assert (found.name, found.error) == (None, f"invalid SKILL.md: {expected.value}")


def test_found_skill_reports_an_unreadable_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(self: Path) -> bytes:
        raise OSError("boom")

    monkeypatch.setattr(Path, "read_bytes", fail)

    found = _find_one(tmp_path, b"---\nname: a\n---\n")

    assert (found.name, found.error) == (None, "invalid SKILL.md: boom")


def test_project_destination_candidates_list_every_setting_in_order() -> None:
    config = _destinations_config(
        targets={"b": "t/b", "a": "t/a"},
        destinations={"one": "d/one"},
        target_destinations={"b": {"one": "td/b"}, "a": {"one": "td/a", "two": "td/a2"}},
        global_values={None: "g/default", "b": "g/b", "a": "g/a"},
    )

    result = destination_candidates(config, global_scope=False)

    assert result == (".claude/skills", "t/b", "t/a", "d/one", "td/b", "td/a", "td/a2")


def test_project_destination_candidates_without_settings_keep_the_default() -> None:
    result = destination_candidates(_destinations_config(), global_scope=False)

    assert result == (".claude/skills",)


def test_global_destination_candidates_use_only_the_global_resolutions() -> None:
    config = _destinations_config(
        targets={"b": "t/b", "a": "t/a"},
        destinations={"one": "d/one"},
        target_destinations={"b": {"one": "td/b"}},
        global_values={None: "g/default", "b": "g/b", "a": "g/a"},
    )

    result = destination_candidates(config, global_scope=True)

    assert result == ("g/default", "g/b", "g/a")


def test_destination_candidates_keep_the_first_spelling_of_duplicates() -> None:
    config = _destinations_config(
        targets={"x": "./.Claude/Skills/", "y": "Extra/Skills"},
        destinations={"one": "extra/skills/"},
        target_destinations={"x": {"one": "EXTRA//skills", "two": "other"}},
        global_values={None: "Home/Skills", "x": "home/skills/", "y": "home/other"},
    )

    assert destination_candidates(config, global_scope=False) == (
        ".claude/skills",
        "Extra/Skills",
        "other",
    )
    assert destination_candidates(config, global_scope=True) == ("Home/Skills", "home/other")
