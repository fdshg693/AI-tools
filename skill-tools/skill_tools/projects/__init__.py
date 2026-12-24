"""Per-machine record of where skill-tools works and what it did there.

``ledger`` keeps ``projects.json`` (managed project roots and the global
scope); ``events`` keeps ``events.jsonl`` (one line per skill/hook/template operation).
Both live in the state directory beside ``global/`` and ``store/``.
"""

from .events import (
    Event,
    EventsError,
    append_event,
    read_events,
    record_event,
    source_label,
)
from .ledger import (
    GLOBAL_SCOPE,
    PROJECT_SCOPE,
    LedgerEntry,
    LedgerError,
    forget_scopes,
    load_ledger,
    normalize_root,
    record_scope,
    touch_scope,
    touch_scopes,
)

__all__ = [
    "GLOBAL_SCOPE",
    "PROJECT_SCOPE",
    "Event",
    "EventsError",
    "LedgerEntry",
    "LedgerError",
    "append_event",
    "forget_scopes",
    "load_ledger",
    "normalize_root",
    "read_events",
    "record_event",
    "record_scope",
    "source_label",
    "touch_scope",
    "touch_scopes",
]
