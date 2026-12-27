"""``extract_urls`` and ``urls --dry-run``: which URLs are looked at."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from conftest import write_text
from test_scope import commit, git

from textgraph.cli import main
from textgraph.extract import extract_urls
from textgraph.fetch import BROKEN, OK, UNVERIFIED, Verdict
from textgraph.scope import DiffSpec, open_scopes
from textgraph.urls import LocalRepositories, is_checkable


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "[a](https://a.dev/x) ![b](http://b.dev/y.png)",
            ["https://a.dev/x", "http://b.dev/y.png"],
        ),
        (
            '[a](https://a.dev/x "title")\n\n[r]: https://b.dev/r',
            ["https://a.dev/x", "https://b.dev/r"],
        ),
        ("<https://a.dev/x>, https://b.dev/y.", ["https://a.dev/x", "https://b.dev/y"]),
        ("詳細はhttps://a.dev/xを参照。", ["https://a.dev/x"]),
        ("https://a.dev/x?q=1&r=%20#part", ["https://a.dev/x?q=1&r=%20"]),
        ("[a](https://a.dev/wiki/B_(c))", ["https://a.dev/wiki/B_(c)"]),
        ("(see https://a.dev/x)", ["https://a.dev/x"]),
        ("**https://a.dev/x**, _https://b.dev/y_", ["https://a.dev/x", "https://b.dev/y"]),
        ("~~https://a.dev/x~~", ["https://a.dev/x"]),
        ("https://a.dev/~user/x", ["https://a.dev/~user/x"]),
        ("https://a.dev/hooks.md(生Markdown)", ["https://a.dev/hooks.md"]),
        ("https://a.dev/hooks.md(raw", ["https://a.dev/hooks.md"]),
        (
            "[![b](https://a.dev/i.svg)](https://b.dev/x)",
            ["https://a.dev/i.svg", "https://b.dev/x"],
        ),
        ("[https://a.dev](https://b.dev/x)(note)", ["https://a.dev", "https://b.dev/x"]),
        ("https:// and https://)", ["https://"]),
        ("[a](./b.md) mailto:a@b.dev", []),
    ],
)
def test_extracts_and_trims(text: str, expected: list[str]) -> None:
    assert [found.url for found in extract_urls(text)] == expected


@pytest.mark.parametrize(
    "hidden",
    [
        "---\nresource: https://no.dev\n---\n",
        "```sh\ncurl https://no.dev\n```\n",
        "~~~\nhttps://no.dev\n~~~\n",
        "````md\n```\nhttps://no.dev\n```\nhttps://no.dev\n````\n",
        "- item\n\n    ```\n    https://no.dev\n    ```\n",
        "`https://no.dev` and ``a ` https://no.dev``\n",
        "`a\nhttps://no.dev`\n",
        "```\r\nhttps://no.dev\r\n```\r\n",
    ],
)
def test_skips_code_and_front_matter(hidden: str) -> None:
    line = hidden.count("\n") + 1
    assert [(u.url, u.line) for u in extract_urls(f"{hidden}https://a.dev\n")] == [
        ("https://a.dev", line)
    ]


def test_an_inline_triple_backtick_span_does_not_hide_the_rest() -> None:
    assert [u.url for u in extract_urls("```x``` y\n\nhttps://a.dev\n")] == ["https://a.dev"]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://a.dev/x", True),
        ("https://a.dev:8443/x", True),
        ("https://a.dev/@user/x", True),
        ("https://notexample.com/", True),
        ("https://localhost:3000/", False),
        ("https://app.localhost/", False),
        ("https://intranet/x", False),
        ("https://example.com/x", False),
        ("https://API.Example.com./x", False),
        ("https://example.org/", False),
        ("https://foo.example/", False),
        ("https://foo.test/", False),
        ("https://foo.invalid/", False),
        ("https://printer.local/", False),
        ("http://127.0.0.1:8080/", False),
        ("http://127.1/", False),
        ("http://[::1]/", False),
        ("http://[::ffff:1.2.3.4]/", False),
        ("http://[broken/", False),
        ("https://a.dev:PORT/", False),
        # Put together here: the secret scanner stops a commit with the whole URL.
        ("https://user:" + "made-up@a.dev/", False),
        ("https://token@a.dev/", False),
        ("https://", False),
    ],
)
def test_is_checkable(url: str, expected: bool) -> None:
    assert is_checkable(url) is expected


@pytest.fixture
def urls(capsys: pytest.CaptureFixture[str]):
    """Run ``urls --dry-run --json`` and return [(source, line, url)]."""

    def run(root: Path, *args: str) -> list[tuple[str, int, str]]:
        capsys.readouterr()
        code = main(["--path", str(root), "urls", "--dry-run", "--json", *args])
        captured = capsys.readouterr()
        assert code == 0, captured.err
        return [(u["source"], u["line"], u["url"]) for u in json.loads(captured.out)["urls"]]

    return run


def test_lists_every_document_without_a_diff(git_repo: Path, write, urls) -> None:
    write(
        git_repo, ".textgraph.toml", 'exclude = ["out/**"]\nignore_urls = ["https://skip.dev/**"]\n'
    )
    write(git_repo, "b.md", "https://b.dev\n[https://a.dev](https://a.dev)\n")
    write(git_repo, "a.txt", "https://a.dev https://skip.dev/x https://example.com\n")
    write(git_repo, "out/c.md", "https://c.dev\n")
    write(git_repo, "code.py", "# https://d.dev\n")
    assert urls(git_repo) == [
        ("a.txt", 1, "https://a.dev"),
        ("b.md", 1, "https://b.dev"),
        ("b.md", 2, "https://a.dev"),
    ]
    assert urls(git_repo, str(git_repo / "a.txt")) == [("a.txt", 1, "https://a.dev")]


def test_a_diff_lists_only_urls_no_document_had(git_repo: Path, write, urls) -> None:
    write(git_repo, "old.md", "https://a.dev\nhttps://b.dev#x\n")
    base = commit(git_repo)
    git(git_repo, "mv", "old.md", "moved.md")
    write(git_repo, "new.md", "https://b.dev#y\nhttps://staged.dev\n")
    git(git_repo, "add", "-A")
    write(git_repo, "new.md", "https://staged.dev\nhttps://disk.dev\n")
    assert urls(git_repo, "--staged") == [("new.md", 2, "https://staged.dev")]
    changed = [("new.md", 1, "https://staged.dev"), ("new.md", 2, "https://disk.dev")]
    assert urls(git_repo, "--changed") == changed
    commit(git_repo)
    assert urls(git_repo, "--changed") == []
    assert urls(git_repo, "--diff", f"{base}..HEAD") == changed


def test_first_commit_has_only_new_urls(git_repo: Path, write, urls) -> None:
    write(git_repo, "a.md", "https://a.dev\n")
    git(git_repo, "add", "-A")
    assert urls(git_repo, "--staged") == [("a.md", 1, "https://a.dev")]


def test_a_path_does_not_hide_urls_known_elsewhere(git_repo: Path, write, urls) -> None:
    write(git_repo, "a.md", "https://a.dev\n")
    commit(git_repo)
    write(git_repo, "docs/b.md", "https://a.dev\nhttps://b.dev\n")
    write(git_repo, "c.md", "https://c.dev\n")
    assert urls(git_repo, "--changed", str(git_repo / "docs")) == [
        ("docs/b.md", 2, "https://b.dev")
    ]


def test_lifting_an_exclude_adds_no_new_urls(git_repo: Path, write, urls) -> None:
    write(git_repo, ".textgraph.toml", 'exclude = ["out/**"]\n')
    write(git_repo, "out/a.md", "https://a.dev\n")
    commit(git_repo)
    write(git_repo, ".textgraph.toml", "")
    assert urls(git_repo, "--changed") == []


def test_recurses_into_submodules(tmp_path: Path, git_repo: Path, write, urls) -> None:
    lib = tmp_path / "lib"
    lib.mkdir()
    git(lib, "init", "-q")
    write(lib, "a.md", "https://a.dev\n")
    commit(lib)
    git(git_repo, "submodule", "add", "-q", str(lib), "lib")
    commit(git_repo)
    write(git_repo, "README.md", "https://root.dev\n")
    write(git_repo, "lib/b.md", "https://a.dev\nhttps://b.dev\n")
    assert urls(git_repo, "--changed") == [("README.md", 1, "https://root.dev")]
    assert urls(git_repo, "--changed", "--recurse-submodules") == [
        ("README.md", 1, "https://root.dev"),
        ("lib/b.md", 2, "https://b.dev"),
    ]


def test_text_output_counts_each_url_once(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "a.md", "https://a.dev/#x\n\nhttps://a.dev/#y\n")
    assert main(["--path", str(git_repo), "urls", "--dry-run"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "a.md:1: https://a.dev/",
        "a.md:3: https://a.dev/",
        "1 URL to check",
    ]


GITHUB = "https://github.com/me"


@pytest.fixture(scope="module")
def family_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A repository with the submodules ``lib`` and ``app``, named me/top, me/lib and me/app."""
    base = tmp_path_factory.mktemp("family")
    top = base / "top"
    top.mkdir()
    git(top, "init", "-q")
    git(top, "remote", "add", "origin", f"{GITHUB}/Top.git")
    write_text(top, "docs/a.md", "x\n")
    for name in ("lib", "app"):
        source = base / name
        source.mkdir()
        git(source, "init", "-q")
        write_text(source, "src/a.md", "x\n")
        commit(source)
        git(top, "submodule", "add", "-q", str(source), name)
        git(top, "config", "-f", ".gitmodules", f"submodule.{name}.url", f"{GITHUB}/{name}.git")
        git(top / name, "remote", "set-url", "origin", f"git@github.com:me/{name}.git")
    commit(top)
    return top


@pytest.fixture
def family(family_template: Path, tmp_path: Path) -> Path:
    # Adding submodules is slow, and git keeps their locations relative.
    return shutil.copytree(family_template, tmp_path / "top")


def local(root: Path, spec: DiffSpec | None = None, branch: str = "main") -> LocalRepositories:
    return LocalRepositories(open_scopes(root, spec)[0].after, branch)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (f"{GITHUB}/lib/blob/main/src/a.md", True),
        (f"{GITHUB}/LIB/blob/main/src/a.md?plain=1", True),
        ("https://www.github.com/me/lib/tree/main/src/", True),
        (f"{GITHUB}/lib/tree/main", True),
        (f"{GITHUB}/lib/blob/main/%73rc/a.md", True),
        (f"{GITHUB}/lib/blob/main/src/A.md", False),
        (f"{GITHUB}/lib/blob/main/gone.md", False),
        # The other repositories only ever confirm.
        (f"{GITHUB}/top/blob/main/docs/a.md", True),
        (f"{GITHUB}/top/blob/main/gone.md", None),
        (f"{GITHUB}/app/blob/main/src/a.md", True),
        (f"{GITHUB}/app/blob/main/gone.md", None),
        # Only GitHub knows these.
        (f"{GITHUB}/unknown/blob/main/src/a.md", None),
        (f"{GITHUB}/lib/blob/v1/gone.md", None),
        (f"{GITHUB}/lib/blob/main-2/gone.md", None),
        (f"{GITHUB}/lib/blob/main/src/../gone.md", None),
        (f"{GITHUB}/lib/issues/1", None),
        (f"{GITHUB}/lib", None),
        ("https://a.dev/me/lib/blob/main/gone.md", None),
    ],
)
def test_looks_up_github_urls_in_the_clones(family: Path, url: str, expected: bool | None) -> None:
    assert local(family / "lib").has(url) is expected


def test_the_parent_finds_its_submodules(family: Path) -> None:
    assert local(family).has(f"{GITHUB}/lib/blob/main/src/a.md") is True
    # GitHub does not show a submodule's files under its parent.
    assert local(family).has(f"{GITHUB}/top/blob/main/lib/src/a.md") is False
    assert local(family).has(f"{GITHUB}/top/tree/main/lib") is True


def test_another_default_branch(family: Path) -> None:
    repositories = local(family / "lib", branch="release/1")
    assert repositories.has(f"{GITHUB}/lib/blob/release/1/src/a.md") is True
    assert repositories.has(f"{GITHUB}/lib/blob/release/1/gone.md") is False
    assert repositories.has(f"{GITHUB}/lib/blob/main/gone.md") is None


def test_the_own_repository_is_read_at_the_checked_point_in_time(family: Path, write) -> None:
    url = f"{GITHUB}/lib/blob/main/new.md"
    write(family / "lib", "new.md", "x\n")
    assert local(family / "lib").has(url) is True
    assert local(family / "lib", DiffSpec("staged")).has(url) is False
    # Seen from elsewhere, the index counts.
    assert local(family / "app").has(url) is None
    git(family / "lib", "add", "new.md")
    assert local(family / "app").has(url) is True


def test_a_hooks_index_is_not_used_for_other_repositories(
    family: Path, write, monkeypatch: pytest.MonkeyPatch
) -> None:
    git_dir = Path(git(family / "app", "rev-parse", "--absolute-git-dir"))
    monkeypatch.chdir(family / "app")
    monkeypatch.setenv("GIT_DIR", str(git_dir))
    monkeypatch.setenv("GIT_INDEX_FILE", str(git_dir / "index"))
    repositories = local(family / "app", DiffSpec("staged"))
    assert repositories.has(f"{GITHUB}/top/blob/main/docs/a.md") is True
    assert repositories.has(f"{GITHUB}/lib/blob/main/src/a.md") is True
    assert repositories.has(f"{GITHUB}/app/blob/main/docs/a.md") is False


def test_a_repository_without_a_github_remote_answers_nothing(git_repo: Path) -> None:
    assert local(git_repo).has(f"{GITHUB}/lib/blob/main/gone.md") is None


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> dict[str, Verdict]:
    """Stand in for the network: URLs that are not in here are fine."""
    known: dict[str, Verdict] = {}

    def check(urls, **_: object) -> dict[str, Verdict]:
        return {url: known.get(url, Verdict(OK)) for url in urls}

    monkeypatch.setattr("textgraph.urls.check_urls", check)
    return known


def test_reports_broken_and_unverified_urls(
    git_repo: Path, write, answers: dict[str, Verdict], capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "a.md", "https://ok.dev https://gone.dev\nhttps://busy.dev\n")
    write(git_repo, "b.md", "https://gone.dev\n")
    answers["https://gone.dev"] = Verdict(BROKEN, "HTTP 404")
    answers["https://busy.dev"] = Verdict(UNVERIFIED, "HTTP 429")
    assert main(["--path", str(git_repo), "urls"]) == 1
    captured = capsys.readouterr()
    assert captured.out.splitlines() == [
        "a.md:1: https://gone.dev -> HTTP 404",
        "b.md:1: https://gone.dev -> HTTP 404",
        "1 broken URL",
    ]
    assert captured.err.splitlines() == [
        "a.md:2: https://busy.dev -> HTTP 429",
        "1 URL could not be verified (not counted as broken) - HTTP 429: 1",
    ]
    assert main(["--path", str(git_repo), "urls", "--json"]) == 1
    gone = {"url": "https://gone.dev", "reason": "HTTP 404"}
    assert json.loads(capsys.readouterr().out) == {
        "findings": [{"source": "a.md", "line": 1, **gone}, {"source": "b.md", "line": 1, **gone}],
        "unverified": [
            {"source": "a.md", "line": 2, "url": "https://busy.dev", "reason": "HTTP 429"}
        ],
        "checked": 3,
    }


def test_unverified_urls_alone_exit_zero(
    git_repo: Path, write, answers: dict[str, Verdict], capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "a.md", "https://busy.dev\n")
    answers["https://busy.dev"] = Verdict(UNVERIFIED, "offline")
    assert main(["--path", str(git_repo), "urls"]) == 0
    assert capsys.readouterr().out == "0 broken URLs\n"


def test_a_missing_file_is_broken_only_for_its_own_repository(
    family: Path, write, answers: dict[str, Verdict], capsys: pytest.CaptureFixture[str]
) -> None:
    url = f"{GITHUB}/lib/blob/main/gone.md"
    write(family, "b.md", f"{url}\n")
    write(family / "lib", "b.md", f"{url}\n")
    assert main(["--path", str(family), "urls", "--recurse-submodules"]) == 1
    assert capsys.readouterr().out.splitlines() == [
        f"lib/b.md:1: {url} -> no such file in this repository",
        "1 broken URL",
    ]


@pytest.mark.parametrize("limit", ["0", "-1", "nan", "soon"])
def test_rejects_a_bad_time_limit(git_repo: Path, limit: str) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--path", str(git_repo), "urls", f"--time-limit={limit}"])
    assert exit_info.value.code == 2
