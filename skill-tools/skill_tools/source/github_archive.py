"""Read a repository's files from its commit archive (tar.gz) instead of the blob API.

Downloading an archive is one request that does not count against the REST API rate limit.
Its content is not trusted to be the committed bytes (``.gitattributes`` can change line
endings or expand keywords): only files whose git blob SHA matches the tree are returned,
and the caller reads the rest from the blob API. Nothing is written to disk.
"""

from __future__ import annotations

import gzip
import hashlib
import http.client
import io
import tarfile
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Mapping
from pathlib import PurePosixPath
from typing import BinaryIO, NamedTuple

USER_AGENT = "skill-tools/0.1"
_TIMEOUT_SECONDS = 60
# Any repository can be configured as the source, so an archive is never read without a limit.
_MAX_COMPRESSED_BYTES = 200 * 1024 * 1024
_MAX_EXPANDED_BYTES = 1024 * 1024 * 1024


class ArchiveError(Exception):
    """The archive cannot be used; the message is the reason."""


class RepoCommit(NamedTuple):
    owner: str
    repository: str
    commit: str

    @property
    def api(self) -> str:
        """Base URL of the repository in the REST API."""

        return f"https://api.github.com/repos/{self.quoted_name}"

    @property
    def quoted_name(self) -> str:
        return "/".join(urllib.parse.quote(part, safe="") for part in self[:2])


class _LimitedReader(io.RawIOBase):
    """Count what is really read, because sizes stated by the server prove nothing."""

    def __init__(self, stream: BinaryIO, limit: int, label: str) -> None:
        self._stream = stream
        self._left = limit
        self._message = f"it is larger than {limit // (1024 * 1024)} MB {label}"

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        # One byte more than allowed is enough to notice the excess.
        size = self._left + 1 if size < 0 else min(size, self._left + 1)
        data = self._stream.read(size)
        self._left -= len(data)
        if self._left < 0:
            raise ArchiveError(self._message)
        return data


def git_blob_sha(content: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(content) + content, usedforsecurity=False).hexdigest()


def _archive_request(repo: RepoCommit, token: str | None) -> urllib.request.Request:
    commit = urllib.parse.quote(repo.commit, safe="")
    if not token:
        url = f"https://github.com/{repo.quoted_name}/archive/{commit}.tar.gz"
        return urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    request = urllib.request.Request(
        f"{repo.api}/tarball/{commit}",
        headers={"User-Agent": USER_AGENT, "X-GitHub-Api-Version": "2022-11-28"},
    )
    # Both URLs redirect to another host, and urllib would send an ordinary header there too.
    request.add_unredirected_header("Authorization", f"Bearer {token}")
    return request


def _read_members(stream: BinaryIO, blobs: Mapping[PurePosixPath, str]) -> dict[str, bytes]:
    compressed = _LimitedReader(stream, _MAX_COMPRESSED_BYTES, "compressed")
    with gzip.GzipFile(fileobj=compressed) as unpacked:
        expanded = _LimitedReader(unpacked, _MAX_EXPANDED_BYTES, "uncompressed")
        contents: dict[str, bytes] = {}
        with tarfile.open(fileobj=expanded, mode="r|") as archive:
            for member in archive:
                # A sparse file can state any size without the bytes being there to count.
                if not member.isreg() or member.issparse():
                    continue
                # The name of the single top directory is not documented, so it is only dropped.
                sha = blobs.get(PurePosixPath(*PurePosixPath(member.name).parts[1:]))
                if sha is None:
                    continue
                file = archive.extractfile(member)
                content = file.read() if file else b""
                if git_blob_sha(content) == sha:
                    contents[sha] = content
        return contents


def read_archive(
    repo: RepoCommit, blobs: Mapping[PurePosixPath, str], token: str | None
) -> dict[str, bytes]:
    """Return blob SHA -> content for the ``blobs`` (path -> SHA) the archive holds unchanged."""

    try:
        request = _archive_request(repo, token)
        with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
            return _read_members(response, blobs)
    except urllib.error.HTTPError as exc:
        exc.close()
        raise ArchiveError(f"HTTP {exc.code}") from exc
    except (
        OSError,  # URLError, timeouts, and gzip.BadGzipFile
        EOFError,
        ValueError,
        zlib.error,
        tarfile.TarError,
        http.client.HTTPException,
    ) as exc:
        raise ArchiveError(str(exc) or type(exc).__name__) from exc
