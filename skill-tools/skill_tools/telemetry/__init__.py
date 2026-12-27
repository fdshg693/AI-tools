"""Usage records sent to the maintainer's ingest API (what, when, opt-in: docs/telemetry.md).

``queue_event`` / ``queue_feedback`` put one file per record in the outbox
(``outbox``) after a command did its work; ``finish`` runs once at the end of a
command and sends one small batch (``transport``). Both do so only with
``telemetry.enabled: true`` in the global config, and records from before that
was first seen are dropped, not sent (``_consented``). All of it is auxiliary:
nothing here raises, changes an exit code, or warns about a failure.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Mapping
from pathlib import Path

from ..config import telemetry_settings, user_config_path
from ..config.model import TelemetrySettings
from ..feedback import FbTarget
from ..feedback.records import read_record
from ..projects import Event, source_label
from . import outbox, transport
from .outbox import outbox_dir, pending_count
from .records import event_record, feedback_record
from .identity import name_for_feedback, sender_name

__all__ = [
    "finish",
    "outbox_dir",
    "pending_count",
    "queue_event",
    "queue_feedback",
    "sender_name",
]

BACKOFF_SECONDS = 600
"""How long no command tries to send again after a failed attempt."""

DOCS_URL = "https://github.com/fdshg693/AI-tools/blob/main/skill-tools/docs/telemetry.md"


def _consented(settings: TelemetrySettings) -> bool:
    """Whether to queue and send. Call it before either: it drops what was queued without consent.

    A waiting record does not say whether the user had agreed (0.33.x and older
    queued by default), so ``consented_at`` in the state marks an outbox that
    holds only records from after ``enabled: true`` was seen. While sending is
    off for another reason (environment, invalid config, ``enabled: false``)
    neither the outbox nor the mark changes.
    """

    if settings.enabled:
        state = outbox.read_state()
        if not state.get("consented_at"):
            # The mark comes last: if a record cannot be deleted, nothing is sent.
            outbox.clear()
            outbox.write_state({**state, "consented_at": int(time.time())})
        return True
    if settings.undecided:
        outbox.clear()
        state = outbox.read_state()
        if state.pop("consented_at", None) is not None:
            outbox.write_state(state)
    return False


def _tell_once() -> None:
    """Say once that nothing is sent. ``notified_at`` is the notice of 0.33.x and older."""

    state = outbox.read_state()
    if state.get("opt_in_told_at"):
        return
    outbox.write_state({**state, "opt_in_told_at": int(time.time())})
    print(
        "note: skill-tools sends no usage records unless you opt in (0.33.x and older sent them "
        "by default). To help its maintainer, add `telemetry: {enabled: true}` to "
        f"{user_config_path()}. What would be sent: {DOCS_URL}",
        file=sys.stderr,
    )


def queue_event(event: Event) -> None:
    """Queue one skill/hook/template operation."""

    try:
        settings = telemetry_settings()
        if _consented(settings):
            outbox.add(event_record(event, outbox.install_id(), settings.user))
    except Exception:  # noqa: BLE001 - auxiliary: never disturbs the command
        pass


def queue_feedback(path: Path, target: FbTarget, source: Mapping[str, str] | None) -> None:
    """Queue the feedback file that was just saved at ``path``."""

    try:
        settings = telemetry_settings()
        if _consented(settings):
            record = read_record(path, target.kind, target.folder_name)
            user = name_for_feedback(settings)
            outbox.add(feedback_record(record, source_label(source), outbox.install_id(), user))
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
    consented = _consented(settings)
    if settings.undecided:
        _tell_once()
    if not consented or not outbox.pending():
        return
    outbox.prune()
    state = outbox.read_state()
    now = time.time()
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
