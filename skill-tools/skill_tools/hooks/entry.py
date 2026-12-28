"""The shape of a hook's manifest entry (without ``source``).

Both the ``hooks install``/``update`` planning and ``expected_hook_entry`` build
entries from these definitions.
"""

from __future__ import annotations

import hashlib
from typing import Any

from ..models import HookAgent, HookFile


def content_hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def file_record(item: HookFile, content: bytes) -> tuple[str, str]:
    """One item of the entry's ``files`` map."""

    return item.install_path.as_posix(), content_hash(content)


def installed_main_path(spec: HookAgent, install_dir: str) -> str:
    return f"{install_dir}/{spec.main.as_posix()}"


def manifest_entry(
    hook_id: str,
    spec: HookAgent,
    install_dir: str,
    files: dict[str, str],
    registrations: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "hookId": hook_id,
        "agent": spec.agent,
        "installDir": install_dir,
        "files": files,
        "seedFiles": [item.install_path.as_posix() for item in spec.seed_files],
        "registrations": registrations,
    }
