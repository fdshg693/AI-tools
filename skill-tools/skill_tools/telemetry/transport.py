"""One HTTP request to the ingest API, bounded in time as a whole."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from .records import encode

TIMEOUT_SECONDS = 2.0
_MAX_REPLY_BYTES = 64 * 1024


@dataclass(frozen=True)
class Reply:
    status: int
    body: bytes = b""

    def rejected(self) -> dict[int, str]:
        """``index in the request -> error`` for the records the API refused."""

        try:
            items = json.loads(self.body)["rejected"]
            return {item["index"]: str(item["error"]) for item in items}
        except (ValueError, KeyError, TypeError):
            return {}


def _request(endpoint: str, key: str, records: list[dict[str, Any]]) -> Reply:
    request = urllib.request.Request(
        endpoint,
        data=encode({"records": records}),
        headers={
            "content-type": "application/json",
            "x-ingest-key": key,
            "user-agent": "skill-tools",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return Reply(response.status, response.read(_MAX_REPLY_BYTES))
    except urllib.error.HTTPError as exc:
        with exc:
            return Reply(exc.code)


def post(endpoint: str, key: str, records: list[dict[str, Any]]) -> Reply | None:
    """The API's reply, or None when there was none within ``TIMEOUT_SECONDS``.

    The socket timeout covers neither name resolution nor a reply that trickles
    in, so the request runs in a daemon thread that is abandoned when time is up.
    If it got through after all, sending the records again is harmless.
    """

    replies: list[Reply] = []

    def work() -> None:
        try:
            replies.append(_request(endpoint, key, records))
        except Exception:  # noqa: BLE001 - any failure is "no reply"
            pass

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(TIMEOUT_SECONDS)
    return replies[0] if replies else None
