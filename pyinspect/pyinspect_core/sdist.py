"""Unpack an sdist for reading. Never build it: that would run the package's code."""

from __future__ import annotations

import gzip
import shutil
import stat
import tarfile
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from typing import IO

TAR_SUFFIX = ".tar.gz"
ZIP_SUFFIX = ".zip"
SDIST_SUFFIXES = (TAR_SUFFIX, ZIP_SUFFIX)  # in order of preference

# Archives made on macOS can carry these next to the real directory.
_APPLE_DOUBLE_PREFIX = "._"

_UNPACK_ERRORS = (
    OSError,  # includes paths that are too long, and names that the disk refuses
    EOFError,
    RuntimeError,  # an encrypted zip, or an unsupported compression method
    ValueError,
    tarfile.TarError,
    zipfile.BadZipFile,
    zlib.error,
)


class SdistError(Exception):
    """The sdist cannot be unpacked."""


class SdistTooLargeError(SdistError):
    """The unpacked files would exceed the limit."""


def unsupported_reason(filename: str) -> str | None:
    """Why this Python cannot unpack ``filename`` safely, or None."""
    if filename.endswith(TAR_SUFFIX) and not hasattr(tarfile, "data_filter"):
        return f"unpacking {filename} needs the tarfile data filter (Python 3.11.4 or later)"
    return None


class _LimitedReader:
    """Stop a gzip bomb that hides its size in headers instead of in the files."""

    def __init__(self, raw: IO[bytes], limit: int) -> None:
        self._raw = raw
        self._left = limit

    def read(self, size: int) -> bytes:
        data = self._raw.read(size)
        self._left -= len(data)
        if self._left < 0:
            raise SdistTooLargeError("the decompressed archive is too large")
        return data


class _Unpacker:
    """Rules shared by both formats: one wrapper directory, a total size, no overwrites."""

    def __init__(self, dest: Path, max_total: int) -> None:
        self.dest = dest
        self.max_total = max_total
        self.total = 0
        self.files = 0
        self.skipped_links = 0
        self._wrapper: str | None = None
        self._written: set[str] = set()

    def inner_name(self, name: str) -> str | None:
        """``name`` without the ``name-version/`` wrapper; None when there is nothing to write."""
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts:
            raise SdistError(f"{name!r} points outside the archive")
        if not path.parts or path.parts[0].startswith(_APPLE_DOUBLE_PREFIX):
            return None
        if self._wrapper is None:
            self._wrapper = path.parts[0]
        if path.parts[0] != self._wrapper:
            raise SdistError("the files are not in a single top-level directory")
        return "/".join(path.parts[1:]) or None

    def add_file(self, inner: str, size: int) -> None:
        """Call before writing a regular file."""
        self.total += size
        if self.total > self.max_total:
            raise SdistTooLargeError(f"unpacked files exceed {self.max_total} bytes")
        # An archive may repeat a name. A different name for an existing file means that
        # this disk ignores case, and writing would lose one of the two.
        if inner not in self._written and (self.dest / inner).exists():
            raise SdistError(f"{inner!r} differs from another file only in case")
        self._written.add(inner)
        self.files += 1


def _unpack_tar(archive: Path, unpacker: _Unpacker) -> None:
    # Headers and padding come on top of the file sizes.
    stream_limit = 2 * unpacker.max_total + 1024 * 1024
    with (
        gzip.open(archive, "rb") as raw,
        # Stream mode reads forward only, so every byte passes the limit once.
        tarfile.open(fileobj=_LimitedReader(raw, stream_limit), mode="r|") as tar,  # type: ignore[call-overload]
    ):
        for member in tar:
            inner = unpacker.inner_name(member.name)
            if inner is None:
                continue
            if member.issym() or member.islnk():
                unpacker.skipped_links += 1
                continue
            if member.isreg():
                unpacker.add_file(inner, member.size)
            tar.extract(
                member.replace(name=inner, deep=False),
                unpacker.dest,
                set_attrs=False,
                filter="data",
            )


def _unpack_zip(archive: Path, unpacker: _Unpacker) -> None:
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            inner = unpacker.inner_name(info.filename)
            if inner is None or info.is_dir():
                continue
            if stat.S_ISLNK(info.external_attr >> 16):
                unpacker.skipped_links += 1
                continue
            unpacker.add_file(inner, info.file_size)
            info.filename = inner  # where to write; the content is found by orig_filename
            zf.extract(info, unpacker.dest)


def extract_sdist(archive: Path, dest: Path, *, max_total: int) -> int:
    """Unpack into ``dest`` and return the number of links left out.

    On failure ``dest`` is removed and ``SdistError`` is raised.
    """
    unpacker = _Unpacker(dest, max_total)
    try:
        dest.mkdir(parents=True, exist_ok=True)
        if archive.name.endswith(ZIP_SUFFIX):
            _unpack_zip(archive, unpacker)
        else:
            _unpack_tar(archive, unpacker)
        if not unpacker.files:
            raise SdistError("the archive has no files")
    except SdistError:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    except _UNPACK_ERRORS as exc:
        shutil.rmtree(dest, ignore_errors=True)
        detail = " ".join(str(exc).split())
        raise SdistError(f"{type(exc).__name__}: {detail}") from exc
    return unpacker.skipped_links
