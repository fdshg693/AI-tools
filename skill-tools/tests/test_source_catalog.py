from __future__ import annotations

import base64
from itertools import pairwise
from pathlib import Path, PurePosixPath

import pytest
import yaml

from skill_tools.catalog import discover_catalog, read_skill_header, select_records
from skill_tools.models import CatalogError, SourceError
from skill_tools.source import GitHubSource, LocalSource, display_skill_path

CATALOG = """\
tools:
  claude-code:
    plugins:
      - path: plugins/one
        kind: plugin
        skills_layout: subdir
  cursor:
    plugins:
      - path: plugins/two
        kind: plugin
        skills_layout: direct
"""


def _skill(name: str) -> bytes:
    return f"---\nname: {name}\ndescription: Description for {name}\n---\n\n# {name}\n".encode()


def make_repository(root: Path) -> Path:
    root.mkdir()
    (root / "ai-tools.yaml").write_text(CATALOG, encoding="utf-8")
    alpha = root / "plugins" / "one" / "skills" / "alpha"
    alpha.mkdir(parents=True)
    (alpha / "SKILL.md").write_bytes(_skill("alpha"))
    (alpha / "guide.md").write_text("guide\n", encoding="utf-8")
    (alpha / ".env").write_text("SECRET=not-a-bundle-file\n", encoding="utf-8")
    beta = root / "plugins" / "two" / "beta"
    beta.mkdir(parents=True)
    (beta / "SKILL.md").write_bytes(_skill("beta"))
    (root / "meta-plugins" / "skills" / "private").mkdir(parents=True)
    (root / "meta-plugins" / "skills" / "private" / "SKILL.md").write_bytes(_skill("private"))
    return root


def _write_policy_files(
    root: Path, *, gitignore: str | None = None, include: list[str] | None = None
) -> None:
    policy_dir = root / "tools" / "skill-tools"
    policy_dir.mkdir(parents=True, exist_ok=True)
    if gitignore is not None:
        (policy_dir / ".gitignore").write_text(gitignore, encoding="utf-8")
    if include is not None:
        body = (
            "include: []\n"
            if not include
            else "include:\n" + "".join(f"  - {pattern}\n" for pattern in include)
        )
        (policy_dir / ".skill-tools").write_text(body, encoding="utf-8")


def _install_fake_github(monkeypatch: pytest.MonkeyPatch, blobs: dict[str, bytes]) -> None:
    paths = tuple(sorted(PurePosixPath(name) for name in blobs))
    sha_by_path = {path: f"blob-{index}" for index, path in enumerate(paths)}

    def fake_request(self: GitHubSource, url: str):
        if "/commits/" in url:
            return {"sha": "commit-sha"}
        if "/git/trees/" in url:
            return {
                "truncated": False,
                "tree": [
                    {"type": "blob", "path": path.as_posix(), "sha": sha_by_path[path]}
                    for path in paths
                ],
            }
        sha = url.rsplit("/", 1)[-1]
        path = next(path for path in paths if sha_by_path[path] == sha)
        return {"encoding": "base64", "content": base64.b64encode(blobs[path.as_posix()]).decode()}

    monkeypatch.setattr(GitHubSource, "_request_json", fake_request)


def test_local_catalog_uses_both_layouts_and_excludes_unregistered_and_env(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "source")
    source = LocalSource(root)
    records = discover_catalog(source)
    assert [
        (record.canonical_id, record.name, record.tool, record.plugin) for record in records
    ] == [
        ("plugins/one/skills/alpha/SKILL.md", "alpha", "Claude Code", "one"),
        ("plugins/two/beta/SKILL.md", "beta", "Cursor", "two"),
    ]
    assert records[0].files == (PurePosixPath("SKILL.md"), PurePosixPath("guide.md"))
    assert "# alpha" in records[0].body
    assert select_records(records, ["alpha", "plugins/two/beta/SKILL.md"]) == records
    listed = display_skill_path(records[0].canonical_id, source.descriptor)
    assert listed == str((root / "plugins" / "one" / "skills" / "alpha" / "SKILL.md").resolve())
    assert select_records(records, [listed], source_descriptor=source.descriptor) == (records[0],)
    assert "treeDigest" in source.fingerprint


def test_local_source_rejects_escape(tmp_path: Path) -> None:
    source = LocalSource(make_repository(tmp_path / "source"))
    with pytest.raises(SourceError, match="unsafe|escapes"):
        source.read_file(PurePosixPath("../secret"))


def test_local_source_walk_skips_dependency_and_cache_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without git, the walk must not descend into node_modules/.venv style trees."""

    root = make_repository(tmp_path / "source")
    for excluded in ("node_modules", ".venv", "__pycache__"):
        directory = root / "plugins" / "one" / excluded / "nested"
        directory.mkdir(parents=True)
        (directory / "payload.txt").write_text("ignored", encoding="utf-8")

    source = LocalSource(root)
    # Force the no-git fallback regardless of whether tmp_path happens to sit in a clone.
    monkeypatch.setattr(LocalSource, "_git_visible_files", lambda self: None)
    walked = source._visible_files()  # noqa: SLF001 - fallback walk is the behaviour under test

    assert PurePosixPath("plugins/one/skills/alpha/SKILL.md") in walked
    excluded_names = {"node_modules", ".venv", "__pycache__"}
    assert not [path for path in walked if excluded_names & set(path.parts)]


def test_duplicate_short_name_requires_canonical_id(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "source")
    duplicate = root / "plugins" / "two" / "alpha"
    duplicate.mkdir(parents=True)
    (duplicate / "SKILL.md").write_bytes(_skill("alpha"))
    records = discover_catalog(LocalSource(root))
    with pytest.raises(CatalogError, match="ambiguous"):
        select_records(records, ["alpha"])


def test_github_catalog_matches_local_catalog(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = make_repository(tmp_path / "source")
    local_source = LocalSource(root)
    paths = local_source.list_files((PurePosixPath("plugins"), PurePosixPath("ai-tools.yaml")))
    blobs = {path: local_source.read_file(path) for path in paths}
    blobs[PurePosixPath("ai-tools.yaml")] = CATALOG.encode()
    paths = tuple(sorted(blobs))
    sha_by_path = {path: f"blob-{index}" for index, path in enumerate(paths)}

    def fake_request(self: GitHubSource, url: str):
        if "/commits/" in url:
            return {"sha": "commit-sha"}
        if "/git/trees/" in url:
            return {
                "truncated": False,
                "tree": [
                    {"type": "blob", "path": path.as_posix(), "sha": sha_by_path[path]}
                    for path in paths
                ],
            }
        sha = url.rsplit("/", 1)[-1]
        path = next(path for path, blob_sha in sha_by_path.items() if blob_sha == sha)
        return {"encoding": "base64", "content": base64.b64encode(blobs[path]).decode()}

    monkeypatch.setattr(GitHubSource, "_request_json", fake_request)
    remote = GitHubSource("owner", "repo", "main")
    assert discover_catalog(remote) == discover_catalog(local_source)
    assert remote.fingerprint["commit"] == "commit-sha"
    assert display_skill_path("plugins/one/skills/alpha/SKILL.md", remote.descriptor) == (
        "https://github.com/owner/repo/blob/commit-sha/plugins/one/skills/alpha/SKILL.md"
    )


def test_local_include_rescues_git_hidden_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_repository(tmp_path / "source")
    _write_policy_files(root, include=[".env"])
    monkeypatch.setattr(LocalSource, "_git_visible_files", lambda self: None)
    walked = LocalSource(root)._visible_files()  # noqa: SLF001 - walk is the listing under test
    hidden = tuple(path for path in walked if path.name != ".env")
    monkeypatch.setattr(LocalSource, "_git_visible_files", lambda self: hidden)

    records = discover_catalog(LocalSource(root))
    assert PurePosixPath(".env") in records[0].files


def test_local_catalog_excludes_env_case_insensitively(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "source")
    alpha = root / "plugins" / "one" / "skills" / "alpha"
    (alpha / ".ENV").write_text("SECRET=not-a-bundle-file\n", encoding="utf-8")
    records = discover_catalog(LocalSource(root))
    assert records[0].files == (PurePosixPath("SKILL.md"), PurePosixPath("guide.md"))


def test_gitignore_negation_restores_env_exclusion(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "source")
    _write_policy_files(root, gitignore="!.env\n")
    records = discover_catalog(LocalSource(root))
    assert PurePosixPath(".env") in records[0].files


def test_include_does_not_rescue_pruned_directories(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "source")
    nested = root / "plugins" / "one" / "skills" / "alpha" / "node_modules"
    nested.mkdir(parents=True)
    (nested / ".env").write_text("SECRET=not-a-bundle-file\n", encoding="utf-8")
    _write_policy_files(root, include=["node_modules/.env"])
    records = discover_catalog(LocalSource(root))
    assert records[0].files == (PurePosixPath("SKILL.md"), PurePosixPath("guide.md"))


def test_include_rescue_skips_symlinks(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "source")
    alpha = root / "plugins" / "one" / "skills" / "alpha"
    target = alpha / "real-secret.txt"
    target.write_text("secret\n", encoding="utf-8")
    link = alpha / ".env"
    link.unlink()
    try:
        link.symlink_to(target.name)
    except OSError:
        pytest.skip("symlinks are not available on this platform")
    _write_policy_files(root, include=[".env"])

    records = discover_catalog(LocalSource(root))
    assert PurePosixPath(".env") not in records[0].files


def test_github_catalog_applies_excludes_and_include_to_tree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = {
        "ai-tools.yaml": CATALOG.encode(),
        "plugins/one/skills/alpha/SKILL.md": _skill("alpha"),
        "plugins/one/skills/alpha/.env": b"SECRET=tree-only\n",
        "plugins/two/beta/SKILL.md": _skill("beta"),
    }
    _install_fake_github(monkeypatch, base)
    remote = GitHubSource("owner", "repo", "main")
    assert discover_catalog(remote)[0].files == (PurePosixPath("SKILL.md"),)

    with_include = dict(base)
    with_include["tools/skill-tools/.skill-tools"] = b"include:\n  - .env\n"
    _install_fake_github(monkeypatch, with_include)
    remote = GitHubSource("owner", "repo", "main")
    # GitHub can only include files that exist in the tree; the include restores
    # the committed ``.env`` (no untracked rescue exists for remote sources).
    assert PurePosixPath(".env") in discover_catalog(remote)[0].files


def _write_site_overrides(root: Path, body: str) -> None:
    directory = root / "site" / "skills-site"
    directory.mkdir(parents=True)
    (directory / "site-overrides.yaml").write_text(body, encoding="utf-8")


def _register_alpha_twice(root: Path) -> None:
    (root / "ai-tools.yaml").write_text(
        CATALOG + "      - path: plugins/one/skills/alpha\n        skills_layout: direct\n",
        encoding="utf-8",
    )


def test_site_overrides_exclude_skill_path(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "source")
    _write_site_overrides(root, "exclude:\n  skills:\n    - plugins/one/skills/alpha/SKILL.md\n")
    records = discover_catalog(LocalSource(root))
    assert [record.canonical_id for record in records] == ["plugins/two/beta/SKILL.md"]


def test_site_overrides_exclude_source_id(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "source")
    _write_site_overrides(root, "exclude:\n  sources:\n    - claude-one\n")
    records = discover_catalog(LocalSource(root))
    assert [record.canonical_id for record in records] == ["plugins/two/beta/SKILL.md"]


def test_skill_under_two_registered_roots_is_rejected(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "source")
    _register_alpha_twice(root)
    with pytest.raises(CatalogError) as caught:
        discover_catalog(LocalSource(root))
    assert str(caught.value) == (
        "skill is registered more than once: plugins/one/skills/alpha/SKILL.md"
    )


def test_excluded_skill_is_skipped_before_duplicate_check(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "source")
    _register_alpha_twice(root)
    _write_site_overrides(root, "exclude:\n  skills:\n    - plugins/one/skills/alpha/SKILL.md\n")
    records = discover_catalog(LocalSource(root))
    assert [record.canonical_id for record in records] == ["plugins/two/beta/SKILL.md"]


def test_files_belong_only_to_the_nearest_skill_directory(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "source")
    skills = root / "plugins" / "one" / "skills"
    (skills / "README.md").write_text("outside any skill\n", encoding="utf-8")
    inner = skills / "alpha" / "inner"
    inner.mkdir()
    (inner / "SKILL.md").write_bytes(_skill("inner"))
    (inner / "note.md").write_text("note\n", encoding="utf-8")

    records = discover_catalog(LocalSource(root))

    assert [(record.canonical_id, record.files) for record in records] == [
        (
            "plugins/one/skills/alpha/SKILL.md",
            (PurePosixPath("SKILL.md"), PurePosixPath("guide.md")),
        ),
        (
            "plugins/one/skills/alpha/inner/SKILL.md",
            (PurePosixPath("SKILL.md"), PurePosixPath("note.md")),
        ),
        ("plugins/two/beta/SKILL.md", (PurePosixPath("SKILL.md"),)),
    ]


def test_include_does_not_duplicate_already_listed_files(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "source")
    _write_policy_files(root, include=["guide.md"])
    records = discover_catalog(LocalSource(root))
    assert records[0].files == (PurePosixPath("SKILL.md"), PurePosixPath("guide.md"))


def test_include_rescue_adds_a_repeated_candidate_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_repository(tmp_path / "source")
    _write_policy_files(root, include=["extra.md"])
    extra = PurePosixPath("extra.md")
    monkeypatch.setattr(
        LocalSource, "include_candidates", lambda self, directory, policy: (extra, extra)
    )
    records = discover_catalog(LocalSource(root))
    assert records[0].files == (PurePosixPath("SKILL.md"), extra, PurePosixPath("guide.md"))


def test_skill_whose_skill_md_is_excluded_is_rejected(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "source")
    _write_policy_files(root, gitignore="SKILL.md\n")
    with pytest.raises(CatalogError) as caught:
        discover_catalog(LocalSource(root))
    assert str(caught.value) == ("plugins/one/skills/alpha/SKILL.md did not include its SKILL.md")


def test_catalog_without_skills_is_an_empty_tuple(tmp_path: Path) -> None:
    root = tmp_path / "source"
    root.mkdir()
    (root / "ai-tools.yaml").write_text(CATALOG, encoding="utf-8")
    assert discover_catalog(LocalSource(root)) == ()


def test_display_skill_path_uses_source_kind() -> None:
    github = display_skill_path(
        "plugins/one/skills/alpha/SKILL.md",
        {"type": "github", "owner": "fdshg693", "repository": "ai", "ref": "main"},
    )
    assert github == ("https://github.com/fdshg693/ai/blob/main/plugins/one/skills/alpha/SKILL.md")
    assert display_skill_path("plugins/one/skills/alpha/SKILL.md", None) == (
        "plugins/one/skills/alpha/SKILL.md"
    )


def _install_fake_github_repos(
    monkeypatch: pytest.MonkeyPatch,
    repos: dict[str, tuple[dict[str, bytes], dict[str, str]]],
) -> list[str]:
    """repos: "owner/repo" -> (blobs, gitlinks path -> commit sha). Returns requested URLs."""
    requested: list[str] = []
    blob_sha: dict[tuple[str, str], str] = {}
    blob_content: dict[str, bytes] = {}
    for name, (blobs, _links) in repos.items():
        for path, content in blobs.items():
            sha = f"blob{len(blob_content)}"
            blob_sha[(name, path)] = sha
            blob_content[sha] = content

    def fake_request(self: GitHubSource, url: str):
        requested.append(url)
        if "/commits/" in url:
            return {"sha": "commit-sha"}
        repo = url.split("/repos/", 1)[1].split("/git/", 1)[0]
        blobs, links = repos[repo]
        if "/git/trees/" in url:
            tree = [{"type": "blob", "path": p, "sha": blob_sha[(repo, p)]} for p in sorted(blobs)]
            tree += [{"type": "commit", "path": p, "sha": sha} for p, sha in links.items()]
            return {"truncated": False, "tree": tree}
        content = blob_content[url.rsplit("/", 1)[-1]]
        return {"encoding": "base64", "content": base64.b64encode(content).decode()}

    monkeypatch.setattr(GitHubSource, "_request_json", fake_request)
    return requested


def test_github_source_follows_submodules(monkeypatch: pytest.MonkeyPatch) -> None:
    gitmodules = (
        b'[submodule "plugins"]\n\tpath = plugins\n'
        b"\turl = https://github.com/owner/repo-plugins.git\n"
        b'[submodule "extra"]\n\tpath = extra\n\turl = ../repo-extra\n'
    )
    requested = _install_fake_github_repos(
        monkeypatch,
        {
            "owner/repo": (
                {"ai-tools.yaml": CATALOG.encode(), ".gitmodules": gitmodules},
                {"plugins": "plugins-sha", "extra": "extra-sha"},
            ),
            "owner/repo-plugins": (
                {
                    "one/skills/alpha/SKILL.md": _skill("alpha"),
                    "two/beta/SKILL.md": _skill("beta"),
                },
                {},
            ),
            "owner/repo-extra": ({"note.md": b"x\n"}, {}),
        },
    )
    remote = GitHubSource("owner", "repo", "main")
    assert remote.list_files((PurePosixPath("extra"),)) == (PurePosixPath("extra/note.md"),)
    records = discover_catalog(remote)
    assert sorted(record.name for record in records) == ["alpha", "beta"]
    assert remote.read_file(PurePosixPath("plugins/one/skills/alpha/SKILL.md")) == _skill("alpha")
    assert any("/repos/owner/repo-plugins/git/trees/plugins-sha" in url for url in requested)
    assert any("/repos/owner/repo-extra/git/trees/extra-sha" in url for url in requested)


@pytest.mark.parametrize(
    ("gitmodules", "message"),
    [
        (None, "no .gitmodules"),
        (b'[submodule "plugins"]\n\tpath = other\n\turl = ../x\n', "missing from .gitmodules"),
        (
            b'[submodule "plugins"]\n\tpath = plugins\n\turl = https://gitlab.com/o/r.git\n',
            "not on github.com",
        ),
    ],
)
def test_github_source_refuses_unresolvable_submodules(
    monkeypatch: pytest.MonkeyPatch, gitmodules: bytes | None, message: str
) -> None:
    blobs = {"ai-tools.yaml": CATALOG.encode()}
    if gitmodules is not None:
        blobs[".gitmodules"] = gitmodules
    _install_fake_github_repos(monkeypatch, {"owner/repo": (blobs, {"plugins": "sha"})})
    with pytest.raises(SourceError, match=message):
        GitHubSource("owner", "repo", "main")


_API = "https://api.github.com/repos/owner"


def _install_fake_github_responses(
    monkeypatch: pytest.MonkeyPatch,
    trees: dict[str, object],
    blobs: dict[str, bytes] | None = None,
) -> list[str]:
    """trees: commit sha -> raw tree response. Returns requested URLs."""
    requested: list[str] = []

    def fake_request(self: GitHubSource, url: str):
        requested.append(url)
        if "/commits/" in url:
            return {"sha": "root"}
        if "/git/trees/" in url:
            return trees[url.split("/git/trees/", 1)[1].split("?", 1)[0]]
        content = (blobs or {})[url.rsplit("/", 1)[-1]]
        return {"encoding": "base64", "content": base64.b64encode(content).decode()}

    monkeypatch.setattr(GitHubSource, "_request_json", fake_request)
    return requested


def _blob(path: object, sha: object = "s", **extra: str) -> dict[str, object]:
    return {"type": "blob", "path": path, "sha": sha, **extra}


def _commit(path: object, sha: object = "s") -> dict[str, object]:
    return {"type": "commit", "path": path, "sha": sha}


def _github_error(monkeypatch: pytest.MonkeyPatch, response: object) -> str:
    _install_fake_github_responses(monkeypatch, {"root": response})
    with pytest.raises(SourceError) as caught:
        GitHubSource("owner", "repo", "main")
    return str(caught.value)


@pytest.mark.parametrize("make_entry", [_blob, _commit])
@pytest.mark.parametrize("path", ["", "/", "/etc/passwd", "..", "../a", "a/../b", "a/.."])
def test_github_source_rejects_unsafe_tree_paths(
    monkeypatch: pytest.MonkeyPatch, make_entry, path: str
) -> None:
    message = _github_error(monkeypatch, {"tree": [make_entry(path)]})
    assert message == f"GitHub returned an unsafe repository path: {path!r}"


def test_github_source_normalizes_tree_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_github_responses(
        monkeypatch,
        {"root": {"tree": [_blob("./a//b"), _blob("..c"), _blob("d..")]}},
    )
    remote = GitHubSource("owner", "repo", "main")
    assert remote.list_files((PurePosixPath(),)) == (
        PurePosixPath("..c"),
        PurePosixPath("a/b"),
        PurePosixPath("d.."),
    )


@pytest.mark.parametrize("response", [None, [], "tree", {"truncated": True, "tree": []}])
def test_github_source_rejects_unavailable_tree(
    monkeypatch: pytest.MonkeyPatch, response: object
) -> None:
    assert _github_error(monkeypatch, response) == (
        "GitHub recursive tree is unavailable or truncated; refusing incomplete catalog"
    )


@pytest.mark.parametrize("extra", [{}, {"truncated": 1}, {"truncated": "true"}])
def test_github_source_accepts_tree_not_marked_truncated(
    monkeypatch: pytest.MonkeyPatch, extra: dict[str, object]
) -> None:
    _install_fake_github_responses(monkeypatch, {"root": {**extra, "tree": [_blob("a")]}})
    remote = GitHubSource("owner", "repo", "main")
    assert remote.list_files((PurePosixPath(),)) == (PurePosixPath("a"),)


@pytest.mark.parametrize("response", [{}, {"tree": None}, {"tree": {}}, {"tree": "a"}])
def test_github_source_rejects_non_list_tree(
    monkeypatch: pytest.MonkeyPatch, response: object
) -> None:
    assert _github_error(monkeypatch, response) == (
        "GitHub tree response did not contain a tree list"
    )


@pytest.mark.parametrize(
    ("entries", "message"),
    [
        ([_commit(None)], "GitHub tree contained an invalid submodule entry"),
        ([_commit("a", None)], "GitHub tree contained an invalid submodule entry"),
        ([_blob(1)], "GitHub tree contained an invalid blob entry"),
        ([_blob("a", None)], "GitHub tree contained an invalid blob entry"),
        ([_blob(None, mode="120000")], "GitHub tree contained an invalid blob entry"),
        (
            [_blob("./link", mode="120000")],
            "GitHub tree contains an unsupported symlink: ./link",
        ),
        (
            [_blob("../link", mode="120000")],
            "GitHub tree contains an unsupported symlink: ../link",
        ),
        ([_blob("a/b"), _blob("./a//b")], "GitHub tree contains duplicate file path: a/b"),
        ([_blob(None), _commit(None)], "GitHub tree contained an invalid blob entry"),
        ([_commit(None), _blob(None)], "GitHub tree contained an invalid submodule entry"),
    ],
)
def test_github_source_rejects_invalid_tree_entries(
    monkeypatch: pytest.MonkeyPatch, entries: list[object], message: str
) -> None:
    assert _github_error(monkeypatch, {"tree": entries}) == message


def test_github_source_skips_other_tree_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    requested = _install_fake_github_responses(
        monkeypatch,
        {
            "root": {
                "tree": [
                    None,
                    "../x",
                    {"type": "tree", "path": "../x", "sha": None},
                    {"path": "/y", "mode": "120000"},
                    _blob("a", mode="100755"),
                ]
            }
        },
    )
    remote = GitHubSource("owner", "repo", "main")
    assert remote.list_files((PurePosixPath(),)) == (PurePosixPath("a"),)
    assert requested == [f"{_API}/repo/commits/main", f"{_API}/repo/git/trees/root?recursive=1"]


def test_github_source_visits_submodules_in_path_order(monkeypatch: pytest.MonkeyPatch) -> None:
    gitmodules = b'[submodule "a"]\npath = a\nurl = ../ra\n[submodule "b"]\npath = b\nurl = ../rb\n'
    requested = _install_fake_github_responses(
        monkeypatch,
        {
            "root": {
                "tree": [
                    _commit("b", "sha-b"),
                    _commit("a", "stale"),
                    _blob(".gitmodules", "modules"),
                    _commit("./a", "sha-a"),
                ]
            },
            "sha-a": {"tree": [_blob("x", "xa")]},
            "sha-b": {"tree": [_blob("x", "xb")]},
        },
        {"modules": gitmodules},
    )
    remote = GitHubSource("owner", "repo", "main")
    assert requested == [
        f"{_API}/repo/commits/main",
        f"{_API}/repo/git/trees/root?recursive=1",
        f"{_API}/repo/git/blobs/modules",
        f"{_API}/ra/git/trees/sha-a?recursive=1",
        f"{_API}/rb/git/trees/sha-b?recursive=1",
    ]
    assert remote.list_files((PurePosixPath(),)) == (
        PurePosixPath(".gitmodules"),
        PurePosixPath("a/x"),
        PurePosixPath("b/x"),
    )


def test_github_source_rejects_path_shared_with_submodule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_github_responses(
        monkeypatch,
        {
            "root": {
                "tree": [_blob("sub/x"), _blob(".gitmodules", "modules"), _commit("sub", "child")]
            },
            "child": {"tree": [_blob("x")]},
        },
        {"modules": b'[submodule "sub"]\npath = sub\nurl = ../child\n'},
    )
    with pytest.raises(SourceError) as caught:
        GitHubSource("owner", "repo", "main")
    assert str(caught.value) == "GitHub tree contains duplicate file path: sub/x"


def _nested_trees(levels: int) -> dict[str, object]:
    """A chain of ``levels`` submodules below the root, each mounted at ``sub``."""
    names = ["root", *(f"level{index}" for index in range(1, levels + 1))]
    trees: dict[str, object] = {
        name: {"tree": [_blob(".gitmodules", "modules"), _commit("sub", child)]}
        for name, child in pairwise(names)
    }
    trees[names[-1]] = {"tree": [_blob("leaf")]}
    return trees


_NESTED_MODULES = {"modules": b'[submodule "sub"]\npath = sub\nurl = ../next\n'}


def test_github_source_follows_three_submodule_levels(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_github_responses(monkeypatch, _nested_trees(3), _NESTED_MODULES)
    remote = GitHubSource("owner", "repo", "main")
    assert PurePosixPath("sub/sub/sub/leaf") in remote.list_files((PurePosixPath(),))


def test_github_source_refuses_fourth_submodule_level(monkeypatch: pytest.MonkeyPatch) -> None:
    trees = _nested_trees(4)
    # No .gitmodules at the deepest level: the depth check must still come first.
    trees["level3"] = {"tree": [_commit("sub", "level4")]}
    _install_fake_github_responses(monkeypatch, trees, _NESTED_MODULES)
    with pytest.raises(SourceError) as caught:
        GitHubSource("owner", "repo", "main")
    assert str(caught.value) == "submodules nested deeper than 3 levels"


def test_github_source_names_nested_submodule_missing_from_gitmodules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trees = _nested_trees(1)
    trees["level1"] = {"tree": [_blob(".gitmodules", "modules"), _commit("other", "x")]}
    _install_fake_github_responses(monkeypatch, trees, _NESTED_MODULES)
    with pytest.raises(SourceError) as caught:
        GitHubSource("owner", "repo", "main")
    assert str(caught.value) == "submodule sub/other is missing from .gitmodules"


@pytest.mark.parametrize(
    "content",
    [
        b"---\nname: a\n---\nbody\n",
        b"---\r\nname: a\r\n---\r\nbody\r\n",
        b"---\nname: a\n---",
        b"---\nname: '  a  '\n---\n",
    ],
)
def test_skill_header_accepts_frontmatter_line_endings(content: bytes) -> None:
    name, needs = read_skill_header(content, "x/SKILL.md")
    assert name == "a"
    assert (needs.skills, needs.hooks) == ((), ())


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "YAML frontmatter is missing or incomplete"),
        (b"name: a\n", "YAML frontmatter is missing or incomplete"),
        (b"\xef\xbb\xbf---\nname: a\n---\n", "YAML frontmatter is missing or incomplete"),
        (b"\n---\nname: a\n---\n", "YAML frontmatter is missing or incomplete"),
        (b"---\n---\n", "YAML frontmatter is missing or incomplete"),
        (b"---\nname: a\n----\n", "YAML frontmatter is missing or incomplete"),
        (b"---\n\n---\n", "frontmatter must be a YAML mapping"),
        (b"---\n- a\n---\n", "frontmatter must be a YAML mapping"),
        (b"---\ntext\n---\n", "frontmatter must be a YAML mapping"),
        (b"---\nname: ' '\n---\n", "frontmatter field 'name' must be a non-empty string"),
    ],
)
def test_skill_header_rejects_bad_frontmatter(content: bytes, message: str) -> None:
    with pytest.raises(CatalogError) as caught:
        read_skill_header(content, "x/SKILL.md")
    assert str(caught.value) == f"x/SKILL.md: {message}"


def test_skill_header_rejects_non_utf8() -> None:
    with pytest.raises(CatalogError) as caught:
        read_skill_header(b"\xff", "x/SKILL.md")
    assert str(caught.value) == "x/SKILL.md: SKILL.md is not UTF-8"
    assert isinstance(caught.value.__cause__, UnicodeDecodeError)


def test_skill_header_reports_yaml_error_details() -> None:
    with pytest.raises(yaml.YAMLError) as expected:
        yaml.safe_load("name: [")
    with pytest.raises(CatalogError) as caught:
        read_skill_header(b"---\nname: [\n---\n", "x/SKILL.md")
    assert str(caught.value) == f"x/SKILL.md: invalid YAML frontmatter: {expected.value}"


def test_catalog_body_starts_after_the_first_closing_fence(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "source")
    alpha = root / "plugins" / "one" / "skills" / "alpha" / "SKILL.md"
    alpha.write_bytes(b"---\r\nname: alpha\r\ndescription: d\r\n---\r\n\r\ntext\r\n---\r\nend\r\n")
    record = discover_catalog(LocalSource(root))[0]
    assert record.body == "\r\ntext\r\n---\r\nend\r\n"


def test_local_source_lists_files_inside_checked_out_submodules(tmp_path: Path) -> None:
    import subprocess

    def git(cwd: Path, *args: str) -> None:
        subprocess.run(
            [
                "git",
                "-c",
                "protocol.file.allow=always",
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@example.com",
                "-c",
                "core.hooksPath=/dev/null",
                *args,
            ],
            cwd=cwd,
            check=True,
            capture_output=True,
        )

    upstream = tmp_path / "upstream"
    upstream.mkdir()
    git(upstream, "init", "-q")
    alpha = upstream / "one" / "skills" / "alpha"
    alpha.mkdir(parents=True)
    (alpha / "SKILL.md").write_bytes(_skill("alpha"))
    git(upstream, "add", "-A")
    git(upstream, "commit", "-q", "-m", "init")

    root = tmp_path / "umbrella"
    root.mkdir()
    git(root, "init", "-q")
    (root / "ai-tools.yaml").write_text(CATALOG, encoding="utf-8")
    git(root, "add", "ai-tools.yaml")
    git(root, "submodule", "add", "-q", str(upstream), "plugins")
    (root / "plugins" / "one" / "skills" / "alpha" / "notes.md").write_text("x\n", encoding="utf-8")

    source = LocalSource(root)
    assert source.list_files((PurePosixPath("plugins"),)) == (
        PurePosixPath("plugins/one/skills/alpha/SKILL.md"),
        PurePosixPath("plugins/one/skills/alpha/notes.md"),
    )
    assert [record.name for record in discover_catalog(source)] == ["alpha"]
