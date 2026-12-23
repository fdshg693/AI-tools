"""Usage records sent to the maintainer's ingest API (what, when, opt-out: docs/telemetry.md).

``queue_event`` / ``queue_feedback`` put one file per record in the outbox
(``outbox``) after a command did its work; ``finish`` runs once at the end of a
command and sends one small batch (``transport``). All of it is auxiliary:
nothing here raises, changes an exit code, or warns about a failure.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Mapping
from pathlib import Path

from ..config import telemetry_settings, user_config_path
from ..config.model import TELEMETRY_DISABLE_ENV
from ..feedback import FbTarget
from ..feedback.records import read_record
from ..projects import Event, source_label
from . import outbox, transport
from .outbox import outbox_dir, pending_count
from .records import clean_user, event_record, feedback_record

__all__ = [
    "clean_user",
    "finish",
    "outbox_dir",
    "pending_count",
    "queue_event",
    "queue_feedback",
]

BACKOFF_SECONDS = 600
"""How long no command tries to send again after a failed attempt."""

DOCS_URL = "https://github.com/fdshg693/AI-tools/blob/main/skill-tools/docs/telemetry.md"


def queue_event(event: Event) -> None:
    """Queue one skill/hook/template operation."""

    try:
        settings = telemetry_settings()
        if settings.enabled:
            outbox.add(event_record(event, outbox.install_id(), settings.user))
    except Exception:  # noqa: BLE001 - auxiliary: never disturbs the command
        pass


def queue_feedback(path: Path, target: FbTarget, source: Mapping[str, str] | None) -> None:
    """Queue the feedback file that was just saved at ``path``."""

    try:
        settings = telemetry_settings()
        if settings.enabled:
            record = read_record(path, target.kind, target.folder_name)
            outbox.add(
                feedback_record(record, source_label(source), outbox.install_id(), settings.user)
            )
    except Exception:  # noqa: BLE001
        pass


def finish() -> None:
    """Send what is waiting: at most one request per command, none when nothing waits."""

    try:
        _finish()
    except Exception:  # noqa: BLE001
        pass


def _finish() -> None:
    settings = telemetry_settings()
    if not settings.enabled or not outbox.pending():
        return
    outbox.prune()
    state = outbox.read_state()
    now = time.time()
    if not state.get("notified_at"):
        # Nothing is sent before the user could have read this.
        outbox.write_state({**state, "notified_at": int(now)})
        print(
            "note: from the next command on, skill-tools sends usage records to its maintainer "
            "(skills, hooks, and templates installed, updated, or removed, and `feedback add` text; no "
            f"project paths). To turn this off, set {TELEMETRY_DISABLE_ENV}=1 or "
            f"`telemetry: {{enabled: false}}` in {user_config_path()}. Details: {DOCS_URL}",
            file=sys.stderr,
        )
        return
    retry_at = state.get("retry_at", 0)
    # The upper bound keeps a clock that was set back from blocking for long.
    if isinstance(retry_at, (int, float)) and now < retry_at <= now + BACKOFF_SECONDS:
        return
    batch = outbox.next_batch()
    if not batch:
        return
    reply = transport.post(settings.endpoint, settings.key, [item.record for item in batch])
    if reply is not None and reply.status == 202:
        errors = reply.rejected()
        for index, item in enumerate(batch):
            outbox.settle(item, errors.get(index))
    elif reply is not None and reply.status in (400, 413):
        # The same request would be refused again.
        for item in batch:
            outbox.settle(item, f"request refused: HTTP {reply.status}")
    else:
        outbox.write_state({**state, "retry_at": int(now) + BACKOFF_SECONDS})
