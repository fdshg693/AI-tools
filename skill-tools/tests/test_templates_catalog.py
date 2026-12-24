"""Template catalog, `templates list`, and templates in the index."""

from __future__ import annotations

import base64
import io
import json
import urllib.error
from email.message import Message
from pathlib import Path, PurePosixPath

import pytest

from skill_tools.cli import main
from skill_tools.index import collect_entries
from skill_tools.models import CatalogError, SourceError
from skill_tools.source import GitHubSource, LocalSource
from skill_tools.templates.catalog import load_template_catalog, matches

REPO_ROOT = Path(__file__).resolve().parents[3]
ROOT = "templates/core"
REGISTRY = "version: 1\nroot: templates/core\n"
PLANS = """\
schema = 1
version = "1.2.0"
description = "Write plans"
install_to = "plans"
exclude = ["tests/**"]
sectioned = ["AGENTS.md"]
seed = ["status.md"]
after_install = "Add one line."

[[extra]]
from = "references/profile.md"
to = "profile.md"
"""
VAULT = """\
schema = 1
version = "1.0.0"
description = "Keep notes"
install_to = "."
source = "references"

[[includes]]
template = "plans"
to = "planning"
"""
FILES = {
    "plans/template.toml": PLANS,
    "plans/README.md": "# plans\n\nreadme-only-word\n",
    "plans/CHANGELOG.md": "# Changelog\n",
    "plans/AGENTS.md": "rules\n",
    "plans/status.md": "status\n",
    "plans/guides/README.md": "guides\n",
    "plans/references/AGENTS.md": "example\n",
    "plans/references/profile.md": "profile\n",
    "plans/tests/test_x.py": "\n",
    "vault/template.toml": VAULT,
    "vault/README.md": "# vault\n",
    "vault/guides/adopt.md": "adopt\n",
    "vault/references/README.md": "sample\n",
    "vault/references/.gitignore": "x\n",
    # No declaration: not a template.
    "tests/test_check.py": "\n",
}


def write_templates(root: Path, **changes: str) -> Path:
    """Write the fixture; ``plans=`` / ``vault=`` / ``registry=`` replace a declaration."""

    files = {f"{ROOT}/{path}": text for path, text in FILES.items()}
    files["registry/repo-templates.yaml"] = changes.pop("registry", REGISTRY)
    for name, text in changes.items():
        files[f"{ROOT}/{name}/template.toml"] = text
    for path, text in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


def test_declarations_expand_to_files_with_their_kind(tmp_path: Path) -> None:
    plans, vault = load_template_catalog(LocalSource(write_templates(tmp_path)))

    assert (plans.name, plans.version, plans.install_to) == (
        "plans",
        "1.2.0",
        PurePosixPath("plans"),
    )
    assert plans.after_install == "Add one line."
    base = PurePosixPath(ROOT)
    assert {(str(f.install_path), f.kind) for f in plans.files} == {
        ("AGENTS.md", "sectioned"),
        ("status.md", "seed"),
        ("guides/README.md", "managed"),
        ("references/AGENTS.md", "managed"),
        ("references/profile.md", "managed"),
        ("profile.md", "seed"),
    }
    extra = next(f for f in plans.files if f.install_path == PurePosixPath("profile.md"))
    assert extra.source_path == base / "plans/references/profile.md"

    # With `source`, paths are relative to it and only the template's own README is withheld.
    assert vault.install_to == PurePosixPath(".")
    assert {(str(f.source_path), str(f.install_path)) for f in vault.files} == {
        (f"{ROOT}/vault/references/README.md", "README.md"),
        (f"{ROOT}/vault/references/.gitignore", ".gitignore"),
    }
    assert [(i.template, str(i.install_to)) for i in vault.includes] == [("plans", "planning")]


# The examples of core/VERSIONING.md, which the templates repository's checker tests as well.
@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("AGENTS.md", "AGENTS.md", True),
        ("AGENTS.md", "references/AGENTS.md", False),
        ("*.md", "asis.md", True),
        ("*.md", "guides/format.md", False),
        ("tests/**", "tests/a.py", True),
        ("tests/**", "tests/x/b.py", True),
        ("tests/**", "my-tests/a.py", False),
        ("**/AGENTS.md", "AGENTS.md", True),
        ("**/AGENTS.md", "a/b/AGENTS.md", True),
        ("**/AGENTS.md", "a/MY-AGENTS.md", False),
        ("a/**/z.md", "a/z.md", True),
        ("a/**/z.md", "a/b/c/z.md", True),
        ("a/**/z.md", "z.md", False),
        ("**", "a/b/c.md", True),
        ("*", ".gitignore", True),
        ("study/{topic}/*", "study/{topic}/PLAN.md", True),
        ("a?.md", "ab.md", True),
        ("a?b.md", "a/b.md", False),
        ("a.md", "abmd", False),
        ("agents.md", "AGENTS.md", False),
    ],
)
def test_glob_rules(pattern: str, path: str, expected: bool) -> None:
    assert matches(path, [pattern]) is expected


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"registry": "version: 2\nroot: templates/core\n"}, "version must be 1"),
        ({"registry": "version: 1\n"}, "exactly version and root"),
        ({"registry": "version: 1\nroot: ../x\n"}, "not a safe relative path"),
        ({"registry": "a: [\n"}, "invalid YAML"),
        ({"plans": "schema =\n"}, "plans/template.toml is not valid UTF-8 TOML"),
        ({"plans": PLANS.replace("schema = 1", "schema = 2\nnew = 1")}, "unsupported schema 2"),
        ({"plans": PLANS.replace('install_to = "plans"\n', "")}, "missing keys: install_to"),
        ({"plans": PLANS.replace("1.2.0", "1.2.0-beta")}, "must be X.Y.Z"),
        ({"plans": PLANS.replace('"Write plans"', '" "')}, "description must be a non-empty"),
        ({"plans": PLANS.replace('= "plans"', '= "../plans"')}, "install_to is not a safe"),
        ({"plans": PLANS.replace('["tests/**"]', '"tests/**"')}, "exclude must be a list"),
        ({"plans": PLANS.replace("tests/**", "te**/x")}, "whole path segment"),
        ({"plans": PLANS.replace("tests/**", "**")}, "no file to distribute"),
        ({"plans": PLANS.replace("status.md", "AGENTS.md")}, "both sectioned and seed"),
        ({"plans": PLANS.replace("references/profile.md", "none.md")}, "not a distributed file"),
        ({"plans": PLANS.replace('to = "profile.md"', 'to = "AGENTS.md"')}, "several files go to"),
        ({"plans": PLANS.replace('to = "profile.md"', "")}, "exactly from and to"),
        ({"vault": VAULT.replace('"references"', '"nowhere"')}, "no file to distribute"),
        ({"vault": VAULT.replace('"plans"', '"none"')}, "includes an unknown template"),
    ],
)
def test_validation_is_strict(tmp_path: Path, changes: dict[str, str], message: str) -> None:
    with pytest.raises(CatalogError, match=message):
        load_template_catalog(LocalSource(write_templates(tmp_path, **changes)))


def test_unknown_keys_are_ignored_with_a_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = LocalSource(write_templates(tmp_path))
    expected = load_template_catalog(source)
    assert capsys.readouterr().err == ""

    # A value and a table, as a later release may add them.
    newer = PLANS.replace("schema = 1", 'schema = 1\nnotes = ["x"]') + '\n[[parts]]\nname = "a"\n'
    write_templates(tmp_path, plans=newer)

    assert load_template_catalog(source) == expected
    err = capsys.readouterr().err
    assert "warning: templates/core/plans/template.toml: ignoring unknown keys: notes, parts" in err


def test_github_source_reads_submodule_templates_with_one_request_each(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    local = load_template_catalog(LocalSource(write_templates(tmp_path)))
    umbrella = {
        "registry/repo-templates.yaml": REGISTRY.encode(),
        ".gitmodules": b'[submodule "templates"]\n\tpath = templates\n'
        b"\turl = https://github.com/owner/repo-templates.git\n",
    }
    repos = {
        "repo": umbrella,
        "repo-templates": {f"core/{path}": text.encode() for path, text in FILES.items()},
    }
    requested: list[str] = []

    def fake_request(self: GitHubSource, url: str):
        requested.append(url)
        if "/commits/" in url:
            return {"sha": "main-sha"}
        name, _, rest = url.split("/repos/owner/", 1)[1].partition("/git/")
        paths = sorted(repos[name])
        if rest.startswith("trees/"):
            tree = [{"type": "blob", "path": p, "sha": str(i)} for i, p in enumerate(paths)]
            if name == "repo":
                tree.append({"type": "commit", "path": "templates", "sha": "sub-sha"})
            return {"truncated": False, "tree": tree}
        content = repos[name][paths[int(rest.rsplit("/", 1)[1])]]
        return {"encoding": "base64", "content": base64.b64encode(content).decode()}

    monkeypatch.setattr(GitHubSource, "_request_json", fake_request)
    source = GitHubSource("owner", "repo")
    requested.clear()

    assert load_template_catalog(source) == local
    assert len(requested) == 1 + len(local)  # repo-templates.yaml and each template.toml


def test_rate_limit_error_names_the_token(monkeypatch: pytest.MonkeyPatch) -> None:
    def limited(request, timeout):
        headers = Message()
        headers["X-RateLimit-Remaining"] = "0"
        raise urllib.error.HTTPError(request.full_url, 403, "x", headers, io.BytesIO(b"{}"))

    monkeypatch.setattr("urllib.request.urlopen", limited)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    with pytest.raises(SourceError, match="set GITHUB_TOKEN"):
        GitHubSource("owner", "repo")
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    with pytest.raises(SourceError, match=r"rate limit exhausted\)"):
        GitHubSource("owner", "repo")


@pytest.fixture
def cli(tmp_path: Path, make_repo, write_config, embedder, capsys):
    """Run a command against a source that has skills and tools too."""

    source = write_templates(make_repo(tmp_path / "source"))
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")

    def run(*argv: str):
        code = main([*argv, "--config", str(config)], cwd=tmp_path, embedder=embedder)
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    run.source = source
    return run


def test_templates_list(cli) -> None:
    code, out, err = cli("templates", "list")
    assert code == 0
    assert out.splitlines() == ["plans\t1.2.0\tplans\tWrite plans", "vault\t1.0.0\t.\tKeep notes"]
    assert "source: local" in err

    rows = json.loads(cli("templates", "list", "--json")[1])
    assert rows[1] == {
        "name": "vault",
        "version": "1.0.0",
        "installTo": ".",
        "description": "Keep notes",
        "includes": [{"template": "plans", "installTo": "planning"}],
        "bundle": {"skills": [], "hooks": [], "tools": []},
        "afterInstall": None,
        "path": str((cli.source / ROOT / "vault").resolve()),
    }


def test_a_source_without_the_registry_file_has_no_templates(cli) -> None:
    (cli.source / "registry/repo-templates.yaml").unlink()
    assert cli("templates", "list")[:2] == (0, "(no templates)\n")
    assert collect_entries(LocalSource(cli.source))[1] == ()


def test_missing_submodule_fails_the_list_but_not_the_index(cli) -> None:
    (cli.source / "templates").rename(cli.source / "elsewhere")
    code, out, err = cli("templates", "list")
    assert (code, out) == (2, "")
    assert "git submodule update --init templates" in err

    code, out, err = cli("index", "build")
    assert code == 0
    assert "tools: 3, templates: 0" in out
    assert "warning: templates are left out" in err


def test_index_finds_templates_by_name_description_and_readme(cli) -> None:
    code, out, _ = cli("index", "build")
    assert code == 0
    assert "templates: 2" in out

    search = ("index", "search", "--query", "readme-only-word", "--json")
    items = json.loads(cli(*search, "--kind", "template")[1])
    assert {item["kind"] for item in items} == {"template"}
    first = items[0]
    assert (first["canonicalId"], first["version"], first["installTo"]) == (
        "plans",
        "1.2.0",
        "plans",
    )
    assert "readme-only-word" in first["snippet"]
    assert first["inSourceCatalog"] is True
    assert "install" not in first

    # A new version alone rebuilds a fresh index without embedding again.
    declaration = cli.source / ROOT / "plans/template.toml"
    declaration.write_text(PLANS.replace("1.2.0", "1.3.0"), encoding="utf-8")
    assert "embedded: 0" in cli("index", "build")[1]
    assert json.loads(cli(*search)[1])[0]["version"] == "1.3.0"


@pytest.mark.skipif(
    not (REPO_ROOT / "templates/core/VERSIONING.md").is_file()
    or not (REPO_ROOT / "registry/repo-templates.yaml").is_file(),
    reason="not inside the ai repository with the templates submodule",
)
def test_repository_templates_satisfy_the_contract() -> None:
    names = {template.name for template in load_template_catalog(LocalSource(REPO_ROOT))}
    declared = {path.parent.name for path in (REPO_ROOT / ROOT).glob("*/template.toml")}
    assert "plans" in names
    assert names == declared
