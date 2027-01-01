from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import tarfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping, Sequence
from email.message import Message
from pathlib import Path

import pytest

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

REPO_TOOLS = """\
tools:
  alpha-tool:
    path: tools/alpha-tool
    install: "uv tool install --editable tools/alpha-tool"
    release: true
    description: tools/alpha-tool/pyproject.toml#project.description
  beta-tool:
    path: tools/beta-tool
    install: "uv tool install --editable tools/beta-tool"
  gamma-tool:
    path: tools/gamma-tool
    install: "uv tool install --editable tools/gamma-tool"
    release: false
    description: tools/gamma-tool/pyproject.toml#project.description
"""


HOOK_CATALOG_DIR = "hooks/generated"

HOOK_CATALOG = {
    "schemaVersion": 1,
    "generatedBy": "fixture",
    "hooks": [
        {
            "id": "nested_rules",
            "description": "Inject nested rules",
            "distributable": True,
            "requiresTools": [],
            "agents": {
                "claude": {
                    "runner": "python",
                    "main": "nested_rules.py",
                    "files": [{"path": "claude/nested_rules.py", "installPath": "nested_rules.py"}],
                    "seedFiles": [],
                    "dependencies": [],
                    "registrations": [
                        {"event": "PreToolUse", "matcher": "Read"},
                        {"event": "CwdChanged"},
                    ],
                },
                "kilo": {
                    "runner": "python",
                    "main": "nested_rules.ts",
                    "files": [
                        {"path": "kilo/nested_rules.py", "installPath": "nested_rules.py"},
                        {"path": "kilo/nested_rules.ts", "installPath": "nested_rules.ts"},
                    ],
                    "seedFiles": [],
                    "dependencies": [],
                    "registrations": [],
                },
            },
        },
        {
            "id": "repo_only",
            "description": "Needs this repository",
            "distributable": False,
            "requiresTools": ["aim"],
            "agents": {
                "claude": {
                    "runner": "uv-script",
                    "main": "repo_only.py",
                    "files": [{"path": "claude/repo_only.py", "installPath": "repo_only.py"}],
                    "seedFiles": [
                        {
                            "path": "claude/seed/repo_only/config/repo_only.yaml",
                            "installPath": "config/repo_only.yaml",
                        }
                    ],
                    "dependencies": ["pyyaml"],
                    "registrations": [{"event": "Stop", "timeout": 10}],
                }
            },
        },
    ],
}


def write_hook_repo(root: Path, catalog: dict | None = None) -> Path:
    """Write registry/repo-hooks.yaml, the catalog, and every file it references under ``root``."""

    catalog = HOOK_CATALOG if catalog is None else catalog
    (root / "registry").mkdir(parents=True, exist_ok=True)
    (root / "registry" / "repo-hooks.yaml").write_text(
        f"version: 1\ncatalog: {HOOK_CATALOG_DIR}/catalog.json\n", encoding="utf-8"
    )
    generated = root / HOOK_CATALOG_DIR
    generated.mkdir(parents=True, exist_ok=True)
    (generated / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    for hook in catalog["hooks"]:
        for agent in hook["agents"].values():
            for item in (*agent["files"], *agent["seedFiles"]):
                target = generated / item["path"]
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("# fixture\n", encoding="utf-8")
    return root


def skill_document(name: str) -> bytes:
    return f"---\nname: {name}\ndescription: Description for {name}\n---\n\n# {name}\n".encode()


def make_repository(root: Path) -> Path:
    root.mkdir()
    (root / "registry").mkdir(exist_ok=True)
    (root / "registry" / "ai-tools.yaml").write_text(CATALOG, encoding="utf-8")
    (root / "registry" / "repo-tools.yaml").write_text(REPO_TOOLS, encoding="utf-8")
    tool_summaries = {
        "alpha-tool": "Alpha tool summary",
        "beta-tool": "Beta tool summary",
        "gamma-tool": "Gamma tool summary",
    }
    for tool, summary in tool_summaries.items():
        tool_dir = root / "tools" / tool
        tool_dir.mkdir(parents=True)
        (tool_dir / "pyproject.toml").write_text(
            f'[project]\nname = "{tool}"\nversion = "0.1.0"\ndescription = "{summary}"\n',
            encoding="utf-8",
        )
    alpha = root / "plugins" / "one" / "skills" / "alpha"
    alpha.mkdir(parents=True)
    (alpha / "SKILL.md").write_bytes(skill_document("alpha"))
    (alpha / "references").mkdir()
    (alpha / "references" / "guide.md").write_text("alpha guide\n", encoding="utf-8")
    beta = root / "plugins" / "two" / "beta"
    beta.mkdir(parents=True)
    (beta / "SKILL.md").write_bytes(skill_document("beta"))
    (root / "meta-plugins" / "skills" / "private").mkdir(parents=True)
    (root / "meta-plugins" / "skills" / "private" / "SKILL.md").write_bytes(
        skill_document("private")
    )
    return root


def write_local_config(path: Path, source: Path, index: Path) -> Path:
    path.write_text(
        "source:\n"
        "  type: local\n"
        f"  path: {source.as_posix()}\n"
        "index:\n"
        f"  path: {index.as_posix()}\n",
        encoding="utf-8",
    )
    return path


def make_unit_vector(first: float) -> list[float]:
    values = [0.0] * 1536
    values[0] = first
    return values


MULTI_AGENT_HOOK_SPECS = {
    "codex": {"event": "PreToolUse", "matcher": "^Bash$", "statusMessage": "Checking"},
    "cursor": {"event": "postToolUse", "matcher": "Read"},
    "antigravity": {"event": "PreInvocation"},
    "copilot": {"event": "notification", "matcher": "permission_prompt", "timeout": 5},
}


def _multi_agent_hook_catalog(hook_catalog: dict) -> dict:
    """The shared fixture catalog, with nested_rules also offered to codex/cursor/antigravity/copilot."""

    catalog = copy.deepcopy(hook_catalog)
    agents = catalog["hooks"][0]["agents"]
    for agent, registration in MULTI_AGENT_HOOK_SPECS.items():
        agents[agent] = {
            "runner": "python",
            "main": "nested_rules.py",
            "files": [{"path": f"{agent}/nested_rules.py", "installPath": "nested_rules.py"}],
            "seedFiles": [],
            "dependencies": [],
            "registrations": [registration],
        }
    return catalog


def git_blob_sha(content: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(content) + content).hexdigest()


class FakeGitHub:
    """``urlopen`` of a GitHub holding ``repos``: real blob SHAs, submodules, and archives.

    ``api`` and ``archives`` keep the requested URLs apart, because only the API counts
    against the rate limit. ``archive_bodies`` replaces the archive of a repository with
    other bytes, or with an exception to raise. The tree of a repository in
    ``limited_trees`` is refused as if the rate limit were used up.
    """

    def __init__(self) -> None:
        self.repos: dict[str, tuple[dict[str, bytes], dict[str, str]]] = {}
        self.archive_bodies: dict[str, bytes | Exception] = {}
        self.limited_trees: set[str] = set()
        self.api: list[str] = []
        self.archives: list[str] = []

    def add(
        self, name: str, files: Mapping[str, bytes], links: Mapping[str, str] | None = None
    ) -> None:
        """Hold ``owner/repo`` with ``files`` and ``links`` (submodule path -> commit)."""

        self.repos[name] = (dict(files), dict(links or {}))

    def add_directory(self, root: Path, submodules: Sequence[str]) -> tuple[str, ...]:
        """Hold ``root`` as ``o/r``, with each of its ``submodules`` as the repository ``o/<name>``.

        Returns the arguments that make it the source of a command.
        """

        files = {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*")
            if path.is_file()
        }
        for name in submodules:
            inside = [path for path in files if path.startswith(f"{name}/")]
            self.add(
                f"o/{name}", {path.removeprefix(f"{name}/"): files.pop(path) for path in inside}
            )
        files[".gitmodules"] = "".join(
            f'[submodule "{name}"]\n\tpath = {name}\n\turl = ../{name}\n' for name in submodules
        ).encode()
        self.add("o/r", files, {name: f"{name}-sha" for name in submodules})
        return ("--source", "github", "--github-owner", "o", "--github-repo", "r")

    @property
    def blobs(self) -> list[str]:
        return [url for url in self.api if "/git/blobs/" in url]

    @property
    def trees(self) -> list[str]:
        """The ``owner/repo`` of every tree request, in order."""

        found = [url for url in self.api if "/git/trees/" in url]
        return ["/".join(url.split("/repos/")[1].split("/")[:2]) for url in found]

    def archive(self, name: str) -> bytes:
        """The tar.gz of ``owner/repo``, below one top directory as on GitHub."""

        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode="w:gz") as archive:
            for path, content in self.repos[name][0].items():
                member = tarfile.TarInfo(f"{name.replace('/', '-')}-commit/{path}")
                member.size = len(content)
                archive.addfile(member, io.BytesIO(content))
        return packed.getvalue()

    def clear(self) -> None:
        self.api.clear()
        self.archives.clear()

    def urlopen(self, request, timeout=None):
        url = request.full_url
        if "/tarball/" in url or url.startswith("https://github.com/"):
            self.archives.append(url)
            path = urllib.parse.urlsplit(url).path.removeprefix("/repos")
            name = "/".join(path.split("/")[1:3])
            body = self.archive_bodies.get(name)
            if isinstance(body, Exception):
                raise body
            return io.BytesIO(self.archive(name) if body is None else body)
        self.api.append(url)
        owner, repo, rest = url.removeprefix("https://api.github.com/repos/").split("/", 2)
        return io.BytesIO(json.dumps(self._api(f"{owner}/{repo}", rest)).encode())

    def _api(self, name: str, rest: str) -> dict:
        if rest.startswith("commits/"):
            return {"sha": "commit-sha"}
        files, links = self.repos[name]
        if rest.startswith("git/trees/"):
            if name in self.limited_trees:
                headers = Message()
                headers["X-RateLimit-Remaining"] = "0"
                raise urllib.error.HTTPError(rest, 403, "x", headers, io.BytesIO(b"{}"))
            tree = [
                {"type": "blob", "path": path, "mode": "100644", "sha": git_blob_sha(content)}
                for path, content in sorted(files.items())
            ]
            tree += [{"type": "commit", "path": path, "sha": sha} for path, sha in links.items()]
            return {"truncated": False, "tree": tree}
        wanted = rest.removeprefix("git/blobs/")
        content = next(item for item in files.values() if git_blob_sha(item) == wanted)
        return {"encoding": "base64", "content": base64.b64encode(content).decode()}


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """A request no test replaced fails with an error the code under test does not handle.

    Only a server the test itself runs on 127.0.0.1 can be reached.
    """

    real = urllib.request.urlopen

    def refuse(request, *args, **kwargs):
        url = getattr(request, "full_url", request)
        if urllib.parse.urlsplit(url).hostname == "127.0.0.1":
            return real(request, *args, **kwargs)
        raise AssertionError(f"unexpected network request: {url}")

    monkeypatch.setattr("urllib.request.urlopen", refuse)


@pytest.fixture
def fake_github(no_network, monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    fake = FakeGitHub()
    monkeypatch.setattr("urllib.request.urlopen", fake.urlopen)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    return fake


@pytest.fixture(autouse=True)
def isolated_run_logs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SKILL_TOOLS_LOG_DIR", str(tmp_path / "run-logs"))


@pytest.fixture(autouse=True)
def isolated_user_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the developer's real global skill-tools.yaml out of every test.

    Windows reads %APPDATA%; elsewhere XDG_CONFIG_HOME (else ~/.config). Tests
    that only set APPDATA would otherwise read ~/.config/skill-tools on macOS/Linux.
    """

    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.delenv("SKILL_TOOLS_CONFIG", raising=False)


@pytest.fixture(autouse=True)
def isolated_git_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """No test sees the developer's real Git name; one that needs a name writes this file."""

    path = tmp_path / "gitconfig"
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(path))
    return path


@pytest.fixture(autouse=True)
def isolated_state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the projects ledger, event record, store, and global state out of the real home.

    Every managed command records into ``SKILL_TOOLS_HOME``; without this a test
    run would fill the developer's real ``projects.json`` / ``events.jsonl``.
    ``isolated_home`` (and individual tests) may point it elsewhere afterwards.
    """

    monkeypatch.setenv("SKILL_TOOLS_HOME", str(tmp_path / "skill-tools-home"))
    monkeypatch.delenv("SKILL_TOOLS_PROJECTS_DISABLE", raising=False)


@pytest.fixture(autouse=True)
def telemetry_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may send usage records; test_telemetry.py turns it on with a fake transport."""

    monkeypatch.setenv("SKILL_TOOLS_TELEMETRY_DISABLE", "1")
    for name in ("ENDPOINT", "KEY"):
        monkeypatch.delenv(f"SKILL_TOOLS_TELEMETRY_{name}", raising=False)


@pytest.fixture(autouse=True)
def no_aws(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may run the real AWS CLI (``no_network`` does not see child processes)."""

    def refuse(*args, **kwargs):
        raise AssertionError("unexpected AWS CLI call")

    monkeypatch.setattr("skill_tools.feedback.cloud.run", refuse)


@pytest.fixture
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """Point home, config, cache, and state locations at tmp directories.

    ``SKILL_TOOLS_HOME`` is deliberately *outside* the fake home so code that
    assumes the global state directory lives under the install root fails here
    (the Windows default %LOCALAPPDATA% is inside home and would hide it).
    """

    home = tmp_path / "home"
    state_home = tmp_path / "skill-tools-home"
    home.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg-cache"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg-state"))
    monkeypatch.setenv("SKILL_TOOLS_HOME", str(state_home))
    monkeypatch.delenv("SKILL_TOOLS_CONFIG", raising=False)
    return {"home": home.resolve(), "state": (state_home / "global").resolve()}


@pytest.fixture
def make_repo():
    return make_repository


@pytest.fixture
def make_hook_repo():
    return write_hook_repo


@pytest.fixture
def hook_catalog() -> dict:
    return HOOK_CATALOG


@pytest.fixture
def multi_agent_hook_catalog(hook_catalog) -> dict:
    return _multi_agent_hook_catalog(hook_catalog)


@pytest.fixture
def write_config():
    return write_local_config


@pytest.fixture
def unit_vector():
    return make_unit_vector


@pytest.fixture
def embedder(unit_vector):
    def _embedder(texts):
        return [unit_vector(1.0) for _ in texts]

    return _embedder


TEMPLATE_AGENTS = "# {name}\n\nrules {version}\n\n## 導入先固有の運用\n\nwrite here\n"


class TemplateProject:
    """A source with two templates (``threads`` includes ``plans``) and a project."""

    def __init__(self, tmp_path: Path, capsys) -> None:
        self.tmp_path = tmp_path
        self.source = tmp_path / "source"
        self.root = (tmp_path / "project").resolve()
        self.root.mkdir()
        self.config = write_local_config(
            tmp_path / "templates-cfg.yaml", self.source, tmp_path / "index.json"
        )
        self._capsys = capsys
        self.write_source("registry/repo-templates.yaml", "version: 1\nroot: core\n")
        self.release("plans", "1.0.0")
        self.write_source("core/plans/guides/a.md", "one\ntwo\nthree\n")
        self.write_source("core/plans/guides/b.md", "b\n")
        self.write_source("core/plans/status.md", "sample\n")
        self.release("threads", "1.0.0")
        self.write_source("core/threads/guide.md", "threads\n")

    def write_source(self, path: str, text: str) -> None:
        self._write(self.source / path, text)

    def write(self, path: str, text: str) -> None:
        self._write(self.root / path, text)

    @staticmethod
    def _write(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def read(self, path: str) -> str:
        return (self.root / path).read_bytes().decode("utf-8")

    def release(self, name: str, version: str, notes: str = "- change") -> None:
        """Set the version, the CHANGELOG, and the version line of AGENTS.md."""

        includes = '[[includes]]\ntemplate = "plans"\nto = "planning"\n'
        self.write_source(
            f"core/{name}/template.toml",
            f'schema = 1\nversion = "{version}"\ndescription = "{name}"\n'
            f'install_to = "{name}"\nsectioned = ["AGENTS.md"]\n'
            f'after_install = "link {name}"\n'
            + ('seed = ["status.md", "new-status.md"]\n' if name == "plans" else includes),
        )
        self.write_source(
            f"core/{name}/AGENTS.md", TEMPLATE_AGENTS.format(name=name, version=version)
        )
        path = self.source / f"core/{name}/CHANGELOG.md"
        old = path.read_text(encoding="utf-8").removeprefix("# Log\n") if path.exists() else ""
        self.write_source(
            f"core/{name}/CHANGELOG.md", f"# Log\n\n## {version} - 2026-01-01\n\n{notes}\n{old}"
        )

    def run(self, *argv: str, cwd: Path | None = None) -> tuple[int, str, str]:
        from skill_tools.cli import main

        needs_config = argv[1:2] not in {("installed",), ("remove",)}
        extra = ["--config", str(self.config)] if needs_config and argv[0] != "projects" else []
        code = main([*argv, *extra], cwd=cwd or self.root)
        captured = self._capsys.readouterr()
        return code, captured.out, captured.err

    def templates(self, *argv: str) -> tuple[int, str, str]:
        return self.run("templates", *argv)

    def lock(self) -> dict:
        from skill_tools.templates.lock import load_template_lock

        return load_template_lock(self.root)

    def states(self, *argv: str, cwd: Path | None = None) -> dict[str, dict]:
        _, out, _ = self.run("status", "--json", *argv, cwd=cwd)
        rows = json.loads(out)["scopes"][0]["templates"]
        return {row["installTo"]: row for row in rows}


@pytest.fixture
def template_project(tmp_path: Path, capsys) -> TemplateProject:
    return TemplateProject(tmp_path, capsys)
