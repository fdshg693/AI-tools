"""Read agent-tooling's ``sourcemap.json``: where each line of a generated hook file came from.

The file sits next to the hook catalog (``catalog.json``). A generated file
is built from several sources, so a fix made to an installed hook can only
go back to the source files through this map. Its shape is agent-tooling's
contract (``generated/README.md``); a missing map or another
``schemaVersion`` means the catalog does not support writing back, and only
``hooks upstream --patch`` can be used (with the generated paths).

A segment with ``sourceStart``..``sourceEnd`` copies those source lines one
for one into ``start``..``end``; segments without them (``imports``,
``build``, ``formatted``) were written by the builder and have no single
place to go back to.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from ..models import CatalogError, InstallError, SourceError
from ..source import CatalogSource
from .catalog import _safe_path, hook_catalog_path

SOURCEMAP_FILENAME = "sourcemap.json"
SOURCEMAP_SCHEMA_VERSION = 1


class SourcemapUnavailable(InstallError):
    """The catalog has no usable sourcemap.json: nothing can be written back (exit 4)."""


@dataclass(frozen=True)
class Segment:
    start: int
    end: int
    kind: str
    source: PurePosixPath
    source_start: int | None = None
    source_end: int | None = None

    @property
    def mapped(self) -> bool:
        return self.source_start is not None

    def source_line(self, line: int) -> int:
        """The source line (1-based) for generated ``line`` inside this segment."""

        assert self.source_start is not None
        return self.source_start + (line - self.start)


@dataclass(frozen=True)
class FileMap:
    path: PurePosixPath
    """Source-root relative path of the generated file."""
    segments: tuple[Segment, ...]

    def segment_at(self, line: int) -> Segment | None:
        for segment in self.segments:
            if segment.start <= line <= segment.end:
                return segment
        return None


@dataclass(frozen=True)
class Sourcemap:
    build: str
    check: str | None
    files: dict[PurePosixPath, FileMap]
    """Keyed by the source-root relative path of the generated file (as the catalog's)."""


def _int(value: Any, label: str) -> int:
    if type(value) is not int or value < 1:
        raise CatalogError(f"{label} must be a positive integer")
    return value


def _segment(raw: Any, label: str) -> Segment:
    if not isinstance(raw, dict):
        raise CatalogError(f"{label} must be a mapping")
    start = _int(raw.get("start"), f"{label}.start")
    end = _int(raw.get("end"), f"{label}.end")
    kind = raw.get("kind")
    if not isinstance(kind, str) or not kind:
        raise CatalogError(f"{label}.kind must be a non-empty string")
    source = _safe_path(raw.get("source"), f"{label}.source")
    source_start = raw.get("sourceStart")
    source_end = raw.get("sourceEnd")
    if (source_start is None) != (source_end is None):
        raise CatalogError(f"{label}: sourceStart and sourceEnd go together")
    if source_start is not None:
        source_start = _int(source_start, f"{label}.sourceStart")
        source_end = _int(source_end, f"{label}.sourceEnd")
        if source_end - source_start != end - start:
            raise CatalogError(
                f"{label}: source lines do not match the generated lines one for one"
            )
    if end < start:
        raise CatalogError(f"{label}: end is before start")
    return Segment(start, end, kind, source, source_start, source_end)


def parse_sourcemap(data: Any, directory: PurePosixPath) -> Sourcemap:
    """Validate a parsed sourcemap.json; ``files[].path`` resolves against ``directory``."""

    label = SOURCEMAP_FILENAME
    if not isinstance(data, dict):
        raise SourcemapUnavailable(f"{label} must be a JSON object")
    version = data.get("schemaVersion")
    if type(version) is not int or version != SOURCEMAP_SCHEMA_VERSION:
        raise SourcemapUnavailable(
            f"{label}: unsupported schemaVersion {version!r} "
            f"(this skill-tools reads {SOURCEMAP_SCHEMA_VERSION})"
        )
    build = data.get("build")
    if not isinstance(build, str) or not build.strip():
        raise CatalogError(f"{label}.build must be a non-empty command")
    check = data.get("check")
    if check is not None and (not isinstance(check, str) or not check.strip()):
        raise CatalogError(f"{label}.check must be a non-empty command when given")
    raw_files = data.get("files")
    if not isinstance(raw_files, list):
        raise CatalogError(f"{label}.files must be a list")
    files: dict[PurePosixPath, FileMap] = {}
    for index, raw in enumerate(raw_files):
        item_label = f"{label}.files[{index}]"
        if not isinstance(raw, dict) or not isinstance(raw.get("segments"), list):
            raise CatalogError(f"{item_label} must have path and segments")
        path = directory / _safe_path(raw.get("path"), f"{item_label}.path")
        segments = tuple(
            _segment(segment, f"{item_label}.segments[{position}]")
            for position, segment in enumerate(raw["segments"])
        )
        expected = 1
        for segment in segments:
            if segment.start != expected:
                raise CatalogError(f"{item_label}: segments leave a gap or overlap at {expected}")
            expected = segment.end + 1
        files[path] = FileMap(path, segments)
    return Sourcemap(build.strip(), None if check is None else check.strip(), files)


def load_sourcemap(source: CatalogSource) -> Sourcemap:
    """The sourcemap next to the source's hook catalog; SourcemapUnavailable when there is none."""

    catalog = hook_catalog_path(source)
    if catalog is None:
        raise SourcemapUnavailable("the source has no hook catalog (repo-hooks.yaml)")
    path = catalog.parent / SOURCEMAP_FILENAME
    if not source.list_files((path,)):
        raise SourcemapUnavailable(
            f"the hook catalog has no {SOURCEMAP_FILENAME}; it does not support writing back"
        )
    try:
        raw = source.read_file(path)
    except SourceError as exc:
        raise SourcemapUnavailable(f"could not read {path}: {exc}") from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SourcemapUnavailable(f"{path} is not valid UTF-8 JSON: {exc}") from exc
    return parse_sourcemap(data, catalog.parent)
