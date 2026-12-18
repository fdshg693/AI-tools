"""Helpers for lazy package exports."""

from __future__ import annotations

import importlib
from collections.abc import Callable, Mapping
from typing import Any


def lazy_exports(
    package: str, exports: Mapping[str, tuple[str, ...]], namespace: dict[str, Any]
) -> tuple[Callable[[str], Any], Callable[[], list[str]]]:
    """Create attribute lookup and directory functions for lazy exports."""
    by_name = {name: module for module, names in exports.items() for name in names}

    def get_export(name: str) -> Any:
        module_name = by_name.get(name)
        if module_name is None:
            raise AttributeError(f"module {package!r} has no attribute {name!r}")
        module = importlib.import_module(f"{package}.{module_name}")
        value = getattr(module, name)
        namespace[name] = value
        return value

    def list_exports() -> list[str]:
        return sorted(set(namespace) | set(by_name))

    return get_export, list_exports
