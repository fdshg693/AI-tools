"""``check_urls`` against a server on this machine; no test uses the real network."""

from __future__ import annotations

import socket
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from textgraph import fetch
from textgraph.fetch import BROKEN, OK, UNVERIFIED, check_urls


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.release = threading.Event()
        self.lock = threading.Lock()
        self.seen: list[tuple[str, str, str]] = []
        self.running: Counter[str] = Counter()
        self.most: Counter[str] = Counter()

    def url(self, path: str, host: str = "a.dev") -> str:
        return f"http://{host}:{self.server_port}{path}"

    def handle_error(self, request: object, client_address: object) -> None:
        pass


class Handler(BaseHTTPRequestHandler):
    """``/200`` answers 200; ``/404-200`` answers 404 to HEAD and 200 to GET."""

    server: Server

    def do_HEAD(self) -> None:
        self._answer()

    def do_GET(self) -> None:
        self._answer()

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _answer(self) -> None:
        host = self.headers["Host"].split(":")[0]
        with self.server.lock:
            self.server.seen.append((self.command, self.path, self.headers["User-Agent"]))
        name = self.path.strip("/").split("/")[0]
        if name == "hang":
            self.server.release.wait(10)
            return
        if name == "count":
            with self.server.lock:
                self.server.running[host] += 1
                self.server.running["all"] += 1
                for key in (host, "all"):
                    self.server.most[key] = max(self.server.most[key], self.server.running[key])
            time.sleep(0.03)
            with self.server.lock:
                self.server.running[host] -= 1
                self.server.running["all"] -= 1
            name = "200"
        targets = {
            "moved": self.server.url("/200"),
            "moved-gone": self.server.url("/404"),
            "moved-away": "http://inside.dev/",
            "moved-dead": "http://dead.dev/",
            "moved-file": "file:///etc/hosts",
            "loop": self.server.url("/loop"),
        }
        if name in targets:
            self.send_response(302)
            self.send_header("Location", targets[name])
            self.end_headers()
            return
        codes = name.split("-")
        code = codes[0] if self.command == "HEAD" else codes[-1]
        if code == "drop":
            return
        self.send_response(int(code))
        self.end_headers()


@pytest.fixture
def server() -> Iterator[Server]:
    with Server() as running:
        thread = threading.Thread(target=running.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        yield running
        running.release.set()
        running.shutdown()


@pytest.fixture(autouse=True)
def names(monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    """Every name leads to this machine, except ``dead*``, ``flaky*`` (once) and ``hang*``."""
    asked: Counter[str] = Counter()
    real = socket.getaddrinfo

    def look_up(host: str, *args: object, **kwargs: object):
        asked[host] += 1
        host.encode("idna")  # The real function refuses impossible names this way.
        if host.startswith("hang"):
            time.sleep(10)
        if host.startswith("dead") or (host.startswith("flaky") and asked[host] == 1):
            raise socket.gaierror(socket.EAI_NONAME, "not known")
        return real("127.0.0.1", *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", look_up)
    monkeypatch.setattr(fetch, "_LOOKUP_RETRIES", (0.01, 0.01))
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    return asked


def run(*urls: str, limit: float | None = None, timeout: float = 5.0) -> list[tuple[str, str]]:
    deadline = None if limit is None else time.monotonic() + limit
    found = check_urls(
        urls, may_follow=lambda url: "inside" not in url, deadline=deadline, timeout=timeout
    )
    assert list(found) == list(dict.fromkeys(urls))
    return [(verdict.status, verdict.reason) for verdict in found.values()]


@pytest.mark.parametrize(
    ("path", "status", "reason"),
    [
        ("/200", OK, ""),
        ("/304", OK, ""),
        ("/moved", OK, ""),
        ("/404-200", OK, ""),
        ("/501-200", OK, ""),
        ("/drop-200", OK, ""),
        ("/405", OK, ""),
        ("/404", BROKEN, "HTTP 404"),
        ("/410", BROKEN, "HTTP 410"),
        ("/405-404", BROKEN, "HTTP 404"),
        ("/moved-gone", BROKEN, "HTTP 404"),
        ("/401", UNVERIFIED, "HTTP 401"),
        ("/403", UNVERIFIED, "HTTP 403"),
        ("/418", UNVERIFIED, "HTTP 418"),
        ("/429", UNVERIFIED, "HTTP 429"),
        ("/503", UNVERIFIED, "HTTP 503"),
        ("/404-503", UNVERIFIED, "HTTP 503"),
        ("/drop", UNVERIFIED, "connection failed"),
        ("/loop", UNVERIFIED, "HTTP 302"),
        ("/moved-file", UNVERIFIED, "HTTP 302"),
        ("/moved-away", UNVERIFIED, "redirects to an address that is not checked"),
        ("/moved-dead", UNVERIFIED, "name lookup failed during the request"),
    ],
)
def test_judges_the_answer(server: Server, path: str, status: str, reason: str) -> None:
    [(found, why)] = run(server.url(path))
    assert found == status
    assert why.startswith(reason) and bool(why) == bool(reason)


def test_asks_with_head_and_does_not_say_who_asks(server: Server) -> None:
    run(server.url("/moved"))
    assert [(method, path) for method, path, _ in server.seen] == [
        ("HEAD", "/moved"),
        ("HEAD", "/200"),
    ]
    assert {agent for _, _, agent in server.seen} == {"Mozilla/5.0 (compatible; link-check/1.0)"}


def test_a_server_that_does_not_answer_times_out(server: Server) -> None:
    assert run(server.url("/hang"), timeout=0.1) == [(UNVERIFIED, "timed out")]


def test_tls_trouble_is_not_a_broken_url(server: Server) -> None:
    [(status, reason)] = run(f"https://a.dev:{server.server_port}/")
    assert status == UNVERIFIED
    assert reason.startswith("TLS error: ")


def test_a_host_that_does_not_resolve_is_broken(server: Server, names: Counter[str]) -> None:
    gone = (BROKEN, "host name does not resolve")
    urls = ["http://dead.dev/x", "http://dead.dev/y", server.url("/200", "flaky.dev")]
    assert run(*urls) == [gone, gone, (OK, "")]
    assert names["dead.dev"] == 3


def test_an_impossible_host_name_is_broken(server: Server) -> None:
    assert run("http://a..dev/", server.url("/200"))[0][0] == BROKEN


def test_one_dead_host_is_not_taken_for_being_offline(names: Counter[str]) -> None:
    assert run("http://dead.dev/") == [(BROKEN, "host name does not resolve")]
    assert names["github.com"] == 1


def test_offline_leaves_everything_unverified(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch, "_PROBE_HOST", "dead-probe.dev")
    assert run("http://dead.dev/", "http://dead2.dev/") == [(UNVERIFIED, "offline")] * 2


def test_keeps_to_the_limits_on_parallel_requests(server: Server) -> None:
    urls = [server.url(f"/count/{n}", f"h{n % 6}.dev") for n in range(36)]
    assert set(run(*urls)) == {(OK, "")}
    assert server.most["all"] <= 8
    assert max(server.most[f"h{n}.dev"] for n in range(6)) <= 2


def test_the_time_limit_keeps_what_was_found(server: Server) -> None:
    late = (UNVERIFIED, "time limit reached")
    slow = [server.url(f"/hang/{n}", "slow.dev") for n in range(10)]
    urls = [*slow, "http://hang.dev/", server.url("/404", "b.dev"), "http://dead.dev/"]
    started = time.monotonic()
    assert run(*urls, limit=0.6) == [
        *[late] * 11,
        (BROKEN, "HTTP 404"),
        (BROKEN, "host name does not resolve"),
    ]
    assert time.monotonic() - started < 2


def test_a_hanging_lookup_does_not_keep_the_process_alive() -> None:
    code = (
        "import socket, time\n"
        "socket.getaddrinfo = lambda *a, **k: time.sleep(30)\n"
        "from textgraph.fetch import check_urls\n"
        "end = time.monotonic() + 0.1\n"
        "print(check_urls(['http://a.dev/'], may_follow=bool, deadline=end))\n"
    )
    root = Path(fetch.__file__).resolve().parent.parent
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=root, capture_output=True, text=True, timeout=10
    )
    assert "time limit reached" in done.stdout, done.stderr


def test_no_urls_need_no_network(names: Counter[str]) -> None:
    assert run() == []
    assert not names
