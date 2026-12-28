"""Reading a GitHub source from commit archives, and falling back to the blob API."""

from __future__ import annotations

import gzip
import io
import tarfile
import threading
import urllib.error
import urllib.request
from email.message import Message
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import PurePosixPath

import pytest

from skill_tools.source import GitHubSource, github_archive
from skill_tools.source.github_archive import RepoCommit, git_blob_sha

FILES = {"a.md": b"a\r\n", "dir/b.bin": bytes(range(256)), "empty": b""}
ARCHIVE_URL = "https://github.com/owner/repo/archive/commit-sha.tar.gz"


def _read_all(source: GitHubSource) -> dict[str, bytes]:
    return {p.as_posix(): source.read_file(p) for p in source.list_files((PurePosixPath(),))}


def _tar(*members: tuple[tarfile.TarInfo, bytes]) -> bytes:
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as archive:
        for member, content in members:
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    return packed.getvalue()


def test_blob_sha_is_the_one_git_computes() -> None:
    assert git_blob_sha(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
    assert git_blob_sha(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


def test_files_come_from_one_archive_without_blob_requests(fake_github, capsys) -> None:
    fake_github.add("owner/repo", FILES)
    source = GitHubSource("owner", "repo")
    assert fake_github.archives == []  # nothing is downloaded before the first read

    assert _read_all(source) == FILES
    assert _read_all(source) == FILES
    assert fake_github.blobs == []
    assert fake_github.archives == [ARCHIVE_URL]
    assert capsys.readouterr().err == ""


def test_each_repository_is_downloaded_once_when_it_is_read(fake_github) -> None:
    gitmodules = b"".join(
        b'[submodule "%s"]\npath = %s\nurl = ../%s\n' % (name, name, name)
        for name in (b"one", b"two")
    )
    links = {"one": "sha-one", "two": "sha-two"}
    fake_github.add("owner/repo", {".gitmodules": gitmodules, "x": b"x"}, links)
    fake_github.add("owner/one", {"x": b"one", "y": b"y"})
    fake_github.add("owner/two", {"x": b"two"})
    source = GitHubSource("owner", "repo")
    for path, content in (("x", b"x"), ("one/x", b"one"), ("one/y", b"y")):
        assert source.read_file(PurePosixPath(path)) == content
    assert fake_github.archives == [
        ARCHIVE_URL,
        "https://github.com/owner/one/archive/sha-one.tar.gz",
    ]
    assert fake_github.blobs == []


def test_token_selects_the_api_archive(fake_github, monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "secret")
    fake_github.add("owner/repo", FILES)
    assert _read_all(GitHubSource("owner", "repo")) == FILES
    assert fake_github.archives == ["https://api.github.com/repos/owner/repo/tarball/commit-sha"]
    assert fake_github.blobs == []


def test_changed_and_missing_files_are_read_from_the_blob_api(fake_github, capsys) -> None:
    fake_github.add("owner/repo", FILES)
    link = tarfile.TarInfo("top/empty")
    link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
    fake_github.archive_bodies["owner/repo"] = _tar(
        (tarfile.TarInfo("top/a.md"), b"a\n"),  # line ending converted
        (tarfile.TarInfo("top/dir/b.bin"), FILES["dir/b.bin"]),
        (tarfile.TarInfo("top/../../evil"), b"evil"),
        (tarfile.TarInfo("top/not-in-tree"), b"x"),
        (link, b""),
    )
    assert _read_all(GitHubSource("owner", "repo")) == FILES
    base = "https://api.github.com/repos/owner/repo/git/blobs"
    assert fake_github.blobs == [f"{base}/{git_blob_sha(FILES[p])}" for p in ("a.md", "empty")]
    assert len(fake_github.archives) == 1
    assert capsys.readouterr().err == ""


def _truncated() -> bytes:
    content = bytes(range(256)) * 400
    whole = _tar((tarfile.TarInfo("top/a.md"), content))
    return whole[: len(whole) // 2]


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (b"", ""),
        (b"<html>not an archive</html>", ""),
        (gzip.compress(b"not a tar" * 200), ""),
        (_truncated(), ""),
        (urllib.error.HTTPError(ARCHIVE_URL, 404, "x", Message(), io.BytesIO()), "(HTTP 404)"),
        (urllib.error.URLError("refused"), "refused"),
        (TimeoutError("timed out"), "timed out"),
    ],
    # Fixed names: gzip output holds the time it was made, so an id built from it changes every run.
    ids=["empty", "html", "not-a-tar", "truncated", "http-404", "url-error", "timeout"],
)
def test_unusable_archive_falls_back_once_with_one_warning(
    fake_github, capsys, body: bytes | Exception, reason: str
) -> None:
    fake_github.add("owner/repo", FILES)
    fake_github.archive_bodies["owner/repo"] = body
    assert _read_all(GitHubSource("owner", "repo")) == FILES
    assert len(fake_github.blobs) == len(FILES)
    assert len(fake_github.archives) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    [line] = captured.err.splitlines()
    assert line.startswith("warning: could not use the archive of owner/repo (")
    assert reason in line


@pytest.mark.parametrize(
    ("name", "label"),
    [("_MAX_COMPRESSED_BYTES", "compressed"), ("_MAX_EXPANDED_BYTES", "uncompressed")],
)
def test_archive_over_a_size_limit_falls_back(
    fake_github, monkeypatch, capsys, name: str, label: str
) -> None:
    monkeypatch.setattr(github_archive, name, 100)
    fake_github.add("owner/repo", FILES)
    assert _read_all(GitHubSource("owner", "repo")) == FILES
    assert len(fake_github.blobs) == len(FILES)
    assert f"MB {label})" in capsys.readouterr().err


def test_token_is_not_sent_to_the_redirect_target(monkeypatch) -> None:
    monkeypatch.setenv("no_proxy", "*")
    seen: list[tuple[str, str | None]] = []
    body = _tar((tarfile.TarInfo("top/a.md"), b"a"))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append((self.path.split("/")[-1], self.headers.get("Authorization")))
            if self.path == "/moved":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(302)
                self.send_header("Location", "/moved")
                self.end_headers()

        def log_message(self, *_) -> None:
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(
            RepoCommit, "api", property(lambda self: f"http://127.0.0.1:{httpd.server_port}")
        )
        sha = git_blob_sha(b"a")
        repo = RepoCommit("owner", "repo", "c1")
        contents = github_archive.read_archive(repo, {PurePosixPath("a.md"): sha}, "secret")
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert contents == {sha: b"a"}
    assert seen == [("c1", "Bearer secret"), ("moved", None)]
