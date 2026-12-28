"""The name sent with feedback: ``telemetry.user``, else the ``user.name`` of the global Git config.

The name of the current repository is never used: it may be one the user keeps for
work, and one machine would send several. Call ``sender_name`` only with consent.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from ..config import user_config_path
from ..config.model import TelemetrySettings
from . import outbox
from .records import clean_user

GIT_TIMEOUT_SECONDS = 2
_TOLD = "git_name_told_at"
_GIT_LOCATION = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")


@dataclass(frozen=True)
class SenderName:
    name: str | None
    """None: the feedback is anonymous."""
    from_git: bool = False


def sender_name(settings: TelemetrySettings) -> SenderName:
    """``telemetry.user: ""`` (or blank) means anonymous; only a missing one asks Git."""

    if settings.user is not None:
        return SenderName(clean_user(settings.user))
    name = _global_git_name()
    return SenderName(name, from_git=name is not None)


def name_for_feedback(settings: TelemetrySettings) -> str | None:
    """The name to send now. A Git name is announced first, and that one feedback goes without it.

    Users who agreed before 0.48.0 were told that no name is sent unless they set one.
    """

    sender = sender_name(settings)
    if not sender.from_git or outbox.read_state().get(_TOLD):
        return sender.name
    try:
        print(
            f'note: from the next feedback on, skill-tools sends your Git name "{sender.name}" with '
            "it, so that its maintainer can tell senders apart (this one goes without a name). To "
            "send another name, set `telemetry: {user: <name>}` in "
            f'{user_config_path()}; `user: ""` sends none.',
            file=sys.stderr,
        )
        # After the notice: a name must not go out when the notice could not be shown.
        outbox.write_state({**outbox.read_state(), _TOLD: int(time.time())})
    except (OSError, ValueError):
        pass
    return None


def _global_git_name() -> str | None:
    """None when Git is missing, fails, does not answer in time, or has no name."""

    # --global alone does not follow [include]. It runs in the home folder so that a
    # conditional include for the current repository does not change the answer.
    env = {key: value for key, value in os.environ.items() if key not in _GIT_LOCATION}
    try:
        done = subprocess.run(
            ["git", "config", "--global", "--includes", "--get", "user.name"],
            cwd=Path.home(),
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return None
    return clean_user(done.stdout) if done.returncode == 0 else None
