import io
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from agent_mailbox import client, config

TOKEN = "mac." + "A" * 43


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No real home, settings, git configuration or agent."""

    home = tmp_path / "home"
    home.mkdir()
    for name in list(os.environ):
        if name.startswith(("AGENT_MAILBOX_", "GIT_")) or name.lower().endswith("_proxy"):
            monkeypatch.delenv(name)
    for name in ("XDG_CONFIG_HOME", "CLAUDECODE", "CODEX_THREAD_ID"):
        monkeypatch.delenv(name, raising=False)
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setattr(client, "RETRY_WAITS", (0, 0))
    return work


@pytest.fixture
def stdin(monkeypatch):
    def give(data=b"", tty=False):
        stream = io.TextIOWrapper(io.BytesIO(data), encoding="utf-8")
        stream.isatty = lambda: tty
        monkeypatch.setattr(sys, "stdin", stream)

    give()
    return give


class Server:
    """Answers with what the test queued and records what it received."""

    def __init__(self):
        self.answers, self.calls = {}, []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                path = self.path.removeprefix("/api/device")
                body = json.loads(raw) if raw else None
                server.calls.append((self.command, path, body, dict(self.headers)))
                queue = server.answers[self.command, path.partition("?")[0]]
                status, payload, headers = queue.pop(0) if len(queue) > 1 else queue[0]
                if status is None:
                    self.close_connection = True  # the answer is lost
                    return
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = answer

            def log_message(self, *args):
                pass

        self.http = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"

    def on(self, method, path, payload, status=200, headers=None):
        self.answers.setdefault((method, path), []).append((status, payload, headers or {}))

    def refuse(self, method, path, status, code, **extra):
        self.on(method, path, {"error": {"code": code, "message": "because"}, **extra}, status)

    def bodies(self, path):
        return [body for _, called, body, _ in self.calls if called == path]


@pytest.fixture
def server(monkeypatch, stdin):
    server = Server()
    thread = threading.Thread(target=server.http.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    # Only the tests may talk http; test_config.py covers the real check.
    monkeypatch.setattr(config, "check_url", lambda value: value)
    monkeypatch.setenv("AGENT_MAILBOX_DEVICE", "mac")
    monkeypatch.setenv("AGENT_MAILBOX_URL", server.url)
    monkeypatch.setenv("AGENT_MAILBOX_TOKEN", TOKEN)
    yield server
    server.http.shutdown()
    thread.join()
    server.http.server_close()
