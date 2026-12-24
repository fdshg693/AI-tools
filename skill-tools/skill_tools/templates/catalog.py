"""Read the templates announced by repo-templates.yaml.

``repo-templates.yaml`` only names the folder that holds the templates; each
``<root>/<name>/template.toml`` declares one template. The format is defined in
that repository's ``core/VERSIONING.md`` (AI-templates), whose own checker is a
separate distribution and is deliberately not imported: the glob rules and the
"never distributed" files below must stay the same as there, or a file that
passed the check would not be delivered.

Only problems that would make an install wrong are errors here. An unknown
top-level key is a warning, so a later release can add one without stopping this
one; a change that older releases must not ignore raises ``schema`` instead.
Authoring checks (a typo in a key, a glob that matches nothing, CHANGELOG,
section headings) stay in that checker.
Listing reads one file per template; the distributed files come from the file
listing alone, so a GitHub source needs no extra request for them.
"""

from __future__ import annotations

import re
import sys
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

import yaml

from ..models import (
    CatalogError,
    SourceError,
    TemplateBundle,
    TemplateFile,
    TemplateInclude,
    TemplateRecord,
)
from ..registry import registry_file
from ..source import CatalogSource

REPO_TEMPLATES_FILENAME = "repo-templates.yaml"
DECLARATION_FILENAME = "template.toml"
DECLARATION_SCHEMA = 1
KIND_MANAGED = "managed"
KIND_SECTIONED = "sectioned"
KIND_SEED = "seed"

_NEVER_DISTRIBUTED = {"README.md", "CHANGELOG.md", DECLARATION_FILENAME}
_REQUIRED_KEYS = ("schema", "version", "description", "install_to")
_STRING_KEYS = ("version", "description", "install_to", "source", "after_install")
_GLOB_KEYS = ("exclude", "sectioned", "seed")
_TABLE_KEYS = {"extra": ("from", "to"), "includes": ("template", "to")}
_BUNDLE_KEYS = ("skills", "hooks", "tools")
_KNOWN_KEYS = {"schema", *_STRING_KEYS, *_GLOB_KEYS, *_TABLE_KEYS, "bundle"}
_VERSION = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", re.ASCII)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise CatalogError(message)


def parse_version(value: str) -> tuple[int, int, int] | None:
    """``X.Y.Z`` as numbers, or None for anything else."""

    match = _VERSION.fullmatch(value)
    return None if match is None else (int(match[1]), int(match[2]), int(match[3]))


def _relative_path(value: object, label: str, *, allow_root: bool = False) -> PurePosixPath:
    _require(isinstance(value, str), f"{label} must be a relative path")
    if allow_root and value == ".":
        return PurePosixPath()
    _require(
        not re.search(r"[\\:]", value)
        and all(part not in ("", ".", "..") for part in value.split("/")),
        f"{label} is not a safe relative path: {value!r}",
    )
    return PurePosixPath(value)


def compile_glob(pattern: str) -> re.Pattern[str]:
    """``*`` / ``?`` stay within one level; a ``**`` segment spans zero or more levels."""

    segments = pattern.split("/")
    regex = ""
    for index, segment in enumerate(segments):
        last = index == len(segments) - 1
        if segment == "**":
            regex += ".+" if last else "(?:[^/]+/)*"
            continue
        regex += re.escape(segment).replace(r"\*", "[^/]*").replace(r"\?", "[^/]")
        if not last:
            regex += "/"
    return re.compile(regex)


def matches(path: str, patterns: Iterable[str]) -> bool:
    return any(compile_glob(pattern).fullmatch(path) for pattern in patterns)


def _warn_unknown(keys: Iterable[str], label: str) -> None:
    unknown = sorted(keys)
    if unknown:
        print(
            f"warning: {label}: ignoring unknown keys: {', '.join(unknown)}; "
            "a newer skill-tools may support them",
            file=sys.stderr,
        )


def _check_declaration(data: Mapping[str, Any], label: str) -> None:
    _warn_unknown(data.keys() - _KNOWN_KEYS, label)
    missing = [key for key in _REQUIRED_KEYS if key not in data]
    _require(not missing, f"{label} is missing keys: {', '.join(missing)}")
    for key in _STRING_KEYS:
        value = data.get(key, "x")
        _require(
            isinstance(value, str) and bool(value.strip()),
            f"{label}: {key} must be a non-empty string",
        )
    _require(
        parse_version(data["version"]) is not None,
        f"{label}: version must be X.Y.Z, not {data['version']!r}",
    )
    for key in _GLOB_KEYS:
        value = data.get(key, [])
        _require(
            isinstance(value, list) and all(isinstance(item, str) for item in value),
            f"{label}: {key} must be a list of strings",
        )
        for pattern in value:
            _require(
                all("**" not in part or part == "**" for part in pattern.split("/")),
                f"{label}: `**` must be a whole path segment in {key}: {pattern!r}",
            )
    for key, fields in _TABLE_KEYS.items():
        value = data.get(key, [])
        _require(
            isinstance(value, list)
            and all(isinstance(item, dict) and item.keys() == set(fields) for item in value),
            f"{label}: each [[{key}]] must have exactly {' and '.join(fields)}",
        )


def _parse_bundle(value: object, label: str) -> TemplateBundle:
    """``[bundle]``: whether the names exist is not checked here (the umbrella's check does)."""

    _require(isinstance(value, dict), f"{label}: bundle must be a table")
    _warn_unknown((f"bundle.{key}" for key in value.keys() - set(_BUNDLE_KEYS)), label)
    names: dict[str, tuple[str, ...]] = {}
    for key in _BUNDLE_KEYS:
        items = value.get(key, [])
        _require(
            isinstance(items, list)
            and all(isinstance(item, str) and bool(item.strip()) for item in items),
            f"{label}: bundle.{key} must be a list of names",
        )
        names[key] = tuple(dict.fromkeys(item.strip() for item in items))
    return TemplateBundle(**names)


def _expand_files(
    data: Mapping[str, Any],
    directory: PurePosixPath,
    listing: Sequence[PurePosixPath],
    label: str,
) -> tuple[TemplateFile, ...]:
    base = directory
    if "source" in data:
        base = directory / _relative_path(data["source"], f"{label}: source", allow_root=True)
    never = {directory / name for name in _NEVER_DISTRIBUTED}
    kinds: dict[str, str] = {}
    for path in listing:
        if not path.is_relative_to(base) or path in never:
            continue
        relative = path.relative_to(base).as_posix()
        if matches(relative, data.get("exclude", [])):
            continue
        sectioned = matches(relative, data.get("sectioned", []))
        seed = matches(relative, data.get("seed", []))
        _require(not (sectioned and seed), f"{label}: {relative} is both sectioned and seed")
        kinds[relative] = KIND_SECTIONED if sectioned else KIND_SEED if seed else KIND_MANAGED
    _require(bool(kinds), f"{label}: no file to distribute under {base.as_posix()}")

    files = [
        TemplateFile(source_path=base / relative, install_path=PurePosixPath(relative), kind=kind)
        for relative, kind in kinds.items()
    ]
    for item in data.get("extra", []):
        origin = _relative_path(item["from"], f"{label}: extra.from")
        _require(
            origin.as_posix() in kinds, f"{label}: extra.from is not a distributed file: {origin}"
        )
        target = _relative_path(item["to"], f"{label}: extra.to")
        files.append(TemplateFile(source_path=base / origin, install_path=target, kind=KIND_SEED))
    targets = [item.install_path for item in files]
    duplicates = sorted({str(path) for path in targets if targets.count(path) > 1})
    _require(not duplicates, f"{label}: several files go to {', '.join(duplicates)}")
    return tuple(files)


def parse_template(
    raw: bytes, directory: PurePosixPath, listing: Sequence[PurePosixPath]
) -> TemplateRecord:
    """Validate one template.toml; ``listing`` holds the source's files under ``directory``."""

    label = (directory / DECLARATION_FILENAME).as_posix()
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise CatalogError(f"{label} is not valid UTF-8 TOML: {exc}") from exc
    # Before the other keys: a newer schema may use keys this release does not know.
    schema = data.get("schema", DECLARATION_SCHEMA)
    _require(
        type(schema) is int and schema == DECLARATION_SCHEMA,
        f"{label}: unsupported schema {schema!r} (expected {DECLARATION_SCHEMA}); "
        "a newer skill-tools may be needed",
    )
    _check_declaration(data, label)
    return TemplateRecord(
        name=directory.name,
        version=data["version"],
        description=data["description"].strip(),
        directory=directory,
        install_to=_relative_path(data["install_to"], f"{label}: install_to", allow_root=True),
        files=_expand_files(data, directory, listing, label),
        includes=tuple(
            TemplateInclude(
                template=item["template"],
                install_to=_relative_path(item["to"], f"{label}: includes.to"),
            )
            for item in data.get("includes", [])
        ),
        after_install=data.get("after_install", "").strip() or None,
        bundle=_parse_bundle(data.get("bundle", {}), label),
    )


def _read_templates_root(source: CatalogSource) -> PurePosixPath | None:
    # Probe first so "no repo-templates.yaml" (no templates) differs from "cannot read it".
    path = registry_file(source, REPO_TEMPLATES_FILENAME)
    if not source.list_files((path,)):
        return None
    try:
        data = yaml.safe_load(source.read_file(path))
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        raise CatalogError(f"{REPO_TEMPLATES_FILENAME} is invalid YAML: {exc}") from exc
    _require(
        isinstance(data, dict) and data.keys() == {"version", "root"},
        f"{REPO_TEMPLATES_FILENAME} must have exactly version and root",
    )
    _require(
        type(data["version"]) is int and data["version"] == 1,
        f"{REPO_TEMPLATES_FILENAME}.version must be 1",
    )
    return _relative_path(data["root"], f"{REPO_TEMPLATES_FILENAME}.root")


def load_template_catalog(source: CatalogSource) -> tuple[TemplateRecord, ...]:
    """Load every template, by name; a source without repo-templates.yaml has none."""

    root = _read_templates_root(source)
    if root is None:
        return ()
    listing = source.list_files((root,))
    directories = sorted(
        path.parent
        for path in listing
        if path.name == DECLARATION_FILENAME and path.parent.parent == root
    )
    _require(
        bool(directories),
        f"no {DECLARATION_FILENAME} under {root.as_posix()} ({REPO_TEMPLATES_FILENAME}); if "
        f"{root.parts[0]} is a submodule that is not checked out, run "
        f"`git submodule update --init {root.parts[0]}` in the source repository",
    )
    templates = []
    for directory in directories:
        declaration = directory / DECLARATION_FILENAME
        try:
            raw = source.read_file(declaration)
        except SourceError as exc:
            raise CatalogError(f"could not read {declaration.as_posix()}: {exc}") from exc
        files = [path for path in listing if path.is_relative_to(directory)]
        templates.append(parse_template(raw, directory, files))
    names = {template.name for template in templates}
    for template in templates:
        for item in template.includes:
            _require(
                item.template in names - {template.name},
                f"{template.name}: includes an unknown template: {item.template!r}",
            )
    return tuple(templates)


def bundle_payload(bundle: TemplateBundle) -> dict[str, list[str]]:
    return {key: list(getattr(bundle, key)) for key in _BUNDLE_KEYS}


def template_payload(template: TemplateRecord) -> dict[str, Any]:
    """Serialize a template for ``--json``; ``path`` is left to the caller."""

    return {
        "name": template.name,
        "version": template.version,
        "installTo": template.install_to.as_posix(),
        "description": template.description,
        "includes": [
            {"template": item.template, "installTo": item.install_to.as_posix()}
            for item in template.includes
        ],
        "bundle": bundle_payload(template.bundle),
        "afterInstall": template.after_install,
    }
