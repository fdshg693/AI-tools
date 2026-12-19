"""Read ``device-setup.yaml`` from the source.

The source repository validates the file strictly before it is committed. Here
only the parts needed to judge an item are required, and additions made by a
newer file (keys, check kinds, conditions) must not stop an older skill-tools:
they are ignored or end up as an ``unknown`` item.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import yaml

from ..models import CatalogError, SourceError
from ..registry import registry_file
from ..source import CatalogSource

DEVICE_SETUP_FILENAME = "device-setup.yaml"
REQUIRED = "required"
_TEXT_KEYS = ("id", "title", "level")


@dataclass(frozen=True)
class Item:
    id: str
    title: str
    level: str
    checks: tuple[Any, ...]
    why: str = ""
    scope: str = "device"
    profile: str | None = None
    when: dict[str, Any] = field(default_factory=dict)
    fix: str = ""
    doc: str = ""
    by_user: bool = False
    covers: dict[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def required(self) -> bool:
        return self.level == REQUIRED

    @property
    def note(self) -> str | None:
        """The condition no program can judge (``when.note``)."""

        note = self.when.get("note")
        return None if note is None else str(note)

    def conditions(self) -> list[dict[str, Any]]:
        conditions = self.when.get("any")
        if not isinstance(conditions, list):
            return []
        return [condition for condition in conditions if isinstance(condition, dict)]


@dataclass(frozen=True)
class DeviceSetup:
    path: str
    """Repository-relative path the file was read from."""
    items: tuple[Item, ...]


def _parse_item(raw: Any, index: int) -> Item:
    label = f"{DEVICE_SETUP_FILENAME}: items[{index}]"
    if not isinstance(raw, dict):
        raise CatalogError(f"{label} must be a mapping")
    for key in _TEXT_KEYS:
        if not isinstance(raw.get(key), str) or not raw[key].strip():
            raise CatalogError(f"{label}.{key} must be a non-empty string")
    checks = raw.get("checks")
    if not isinstance(checks, list) or not checks:
        raise CatalogError(f"{label}.checks must be a non-empty list")
    when = raw.get("when") or {}
    covers = raw.get("covers") or {}
    if not isinstance(when, dict) or not isinstance(covers, dict):
        raise CatalogError(f"{label}: when and covers must be mappings")
    profile = raw.get("profile")
    return Item(
        id=raw["id"],
        title=raw["title"],
        level=raw["level"],
        checks=tuple(checks),
        why=str(raw.get("why") or ""),
        scope=str(raw.get("scope") or "device"),
        profile=None if profile is None else str(profile),
        when=when,
        fix=str(raw.get("fix") or ""),
        doc=str(raw.get("doc") or ""),
        by_user=raw.get("by_user") is True,
        covers={
            str(kind): tuple(str(name) for name in names)
            for kind, names in covers.items()
            if isinstance(names, list)
        },
    )


def load_device_setup(source: CatalogSource) -> DeviceSetup | None:
    """The source's device-setup.yaml, or None when the source has none (an older clone)."""

    path = registry_file(source, DEVICE_SETUP_FILENAME)
    if not source.list_files((path,)):
        return None
    try:
        data = yaml.safe_load(source.read_file(path))
    except SourceError as exc:
        raise CatalogError(f"could not read {DEVICE_SETUP_FILENAME}: {exc}") from exc
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        raise CatalogError(f"{DEVICE_SETUP_FILENAME} is invalid YAML: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise CatalogError(f"{DEVICE_SETUP_FILENAME} must contain an items list")
    if data.get("version") != 1:
        raise CatalogError(
            f"{DEVICE_SETUP_FILENAME} has a version this skill-tools does not know; "
            "update skill-tools"
        )
    items = tuple(_parse_item(raw, index) for index, raw in enumerate(data["items"]))
    if len({item.id for item in items}) != len(items):
        raise CatalogError(f"{DEVICE_SETUP_FILENAME} has duplicate item ids")
    return DeviceSetup(path.as_posix(), items)
