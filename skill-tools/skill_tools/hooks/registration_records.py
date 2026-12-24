"""How a hook registration recorded in the manifest ({file, event, matcher, sha256}) is read:
its display name and how it is matched for removal.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .registrars import RegistrationDocument


def registration_label(file: str, event: str, matcher: str | None) -> str:
    """How a registration is named in actions, warnings, and status: ``<file> <event> [matcher]``."""

    return f"{file} {event}" + (f" [{matcher}]" if matcher else "")


def remove_recorded(
    document: RegistrationDocument, hook_id: str, record: Mapping[str, Any]
) -> bool:
    """Remove the recorded registration from ``document``; returns whether it was found."""

    return document.remove(hook_id, record["event"], record["matcher"], record["sha256"])
