"""Public re-exports for the interactive-cli-wrapper core driver."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from icw_core.screen import TerminalScreen

if TYPE_CHECKING:
    from icw_core.session import InteractiveSession, ReadyResult

__all__ = ["InteractiveSession", "ReadyResult", "TerminalScreen"]


def __getattr__(name: str) -> Any:
    # icw_core.session imports winpty (Windows only) at module level. Load it
    # on first use so the platform-independent submodules (screen, registry,
    # ipc) stay importable on Linux/macOS, e.g. for test_screen.py.
    if name in ("InteractiveSession", "ReadyResult"):
        from icw_core import session

        return getattr(session, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
