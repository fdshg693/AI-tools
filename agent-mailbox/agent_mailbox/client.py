"""Calls to the device API. The token goes to the configured origin only."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from http.client import HTTPException
from urllib.parse import urlencode

from agent_mailbox.config import Settings

TIMEOUT_SECONDS = 15
# The caller makes the IDs, so sending the same body again never acts twice.
RETRY_STATUSES = (429, 500, 502, 503, 504)
RETRY_WAITS = (1.0, 3.0)


class ApiError(Exception):
    """The server refused. ``payload`` holds the fields next to ``error``."""

    def __init__(self, status: int, code: str, message: str, payload: dict) -> None:
        super().__init__(message)
        self.status, self.code, self.payload = status, code, payload


class ConnectionFailed(Exception):
    """No usable answer. A write may still have reached the server."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None  # urllib would send the Authorization header along


class Client:
    def __init__(
        self, settings: Settings, version: str, on_retry: Callable[[str], None] = lambda _: None
    ) -> None:
        self._base = settings.url + "/api/device"
        self._headers = {
            "Authorization": f"Bearer {settings.token}",
            "X-Agent-Mailbox-Device": settings.device,
            "User-Agent": f"agent-mailbox/{version}",
            "Accept": "application/json",
        }
        self._opener = urllib.request.build_opener(_NoRedirect)
        self._on_retry = on_retry

    def get(self, path: str, **query: object) -> dict:
        given = {key: value for key, value in query.items() if value is not None}
        return self._call("GET", path + (f"?{urlencode(given)}" if given else ""), None)

    def post(self, path: str, session: dict, **fields: object) -> dict:
        return self._call("POST", path, {"session": session, **fields})

    def _call(self, method: str, path: str, body: dict | None) -> dict:
        data = None if body is None else json.dumps(body).encode("utf-8")
        for wait in (*RETRY_WAITS, None):
            try:
                status, payload = self._once(method, path, data)
            except ConnectionFailed as error:
                if wait is None:
                    raise
                reason = str(error)
            else:
                if status == 200 and payload is not None:
                    return payload
                if status not in RETRY_STATUSES or wait is None:
                    raise _refusal(status, payload)
                reason = f"HTTP {status}"
            self._on_retry(f"{reason}。{wait:.0f} 秒後に送り直します")
            time.sleep(wait)
        raise AssertionError("unreachable")

    def _once(self, method: str, path: str, data: bytes | None) -> tuple[int, dict | None]:
        headers = self._headers | ({"Content-Type": "application/json"} if data else {})
        request = urllib.request.Request(
            self._base + path, data=data, headers=headers, method=method
        )
        try:
            with self._opener.open(request, timeout=TIMEOUT_SECONDS) as response:
                return response.status, _json(response.read())
        except urllib.error.HTTPError as error:
            with error:
                try:
                    return error.code, _json(error.read())
                except (OSError, HTTPException):
                    return error.code, None
        except urllib.error.URLError as error:
            raise ConnectionFailed(f"サーバーにつながりません: {error.reason}") from None
        except (OSError, HTTPException) as error:
            raise ConnectionFailed(f"通信が途中で切れました: {type(error).__name__}") from None


def _json(raw: bytes) -> dict | None:
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _refusal(status: int, payload: dict | None) -> Exception:
    error = (payload or {}).get("error")
    if isinstance(error, dict) and isinstance(error.get("code"), str):
        rest = {key: value for key, value in payload.items() if key != "error"}
        return ApiError(status, error["code"], str(error.get("message", "")), rest)
    if 300 <= status < 400:
        return ConnectionFailed(
            f"サーバーが別の場所へ転送しようとしました（HTTP {status}）。設定の URL を確かめてください"
        )
    return ConnectionFailed(f"サーバーから想定外の応答が返りました（HTTP {status}）")
