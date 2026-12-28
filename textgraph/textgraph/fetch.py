"""Asking the network whether URLs still lead somewhere.

Only an answer that means "gone" makes a URL broken: 404, 410, or a host name
that does not resolve. Everything else that goes wrong may be the site's or the
network's own trouble, and is reported as unverified.
"""

from __future__ import annotations

import http.client
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections import Counter, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from urllib.parse import urlsplit

OK = "ok"
BROKEN = "broken"
UNVERIFIED = "unverified"

# Says nothing about who runs the check. The default "Python-urllib" is often refused.
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; link-check/1.0)",
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
}
_REQUEST_TIMEOUT = 15.0
# More requests at once bring 429 answers and failing name lookups.
_REQUEST_WORKERS = 8
_REQUESTS_PER_HOST = 2
_LOOKUP_WORKERS = 4
# Waits before looking a name up again: resolvers fail for existing hosts too.
_LOOKUP_RETRIES = (1.0, 2.0)
# Resolves whenever there is a network at all.
_PROBE_HOST = "github.com"
# Answers to HEAD that servers also give when they only support GET.
_ASK_AGAIN = frozenset({404, 405, 410, 501})


@dataclass(frozen=True)
class Verdict:
    status: str
    reason: str = ""


def check_urls(
    urls: Iterable[str],
    *,
    may_follow: Callable[[str], bool],
    deadline: float | None = None,
    timeout: float = _REQUEST_TIMEOUT,
) -> dict[str, Verdict]:
    """A verdict for every URL.

    ``may_follow`` decides about redirect targets. ``deadline`` is a
    ``time.monotonic()`` value; what has not finished by then is unverified.
    """
    return _Run(urls, may_follow, timeout).finish(deadline)


class _Run:
    """The state that the threads share; ``_state`` guards all of it.

    The threads are daemons, and nothing waits for them after the deadline:
    neither a name lookup nor a slow server can be interrupted.
    """

    def __init__(
        self, urls: Iterable[str], may_follow: Callable[[str], bool], timeout: float
    ) -> None:
        self._urls = list(dict.fromkeys(urls))
        self._timeout = timeout
        self._opener = urllib.request.build_opener(_Redirects(may_follow))
        self._state = threading.Condition()
        self._by_host: dict[str, deque[str]] = {}
        for url in self._urls:
            self._by_host.setdefault(urlsplit(url).hostname or "", deque()).append(url)
        self._to_look_up = deque(self._by_host)
        self._looking_up = len(self._by_host)
        self._ready: dict[str, deque[str]] = {}
        self._busy: Counter[str] = Counter()
        self._requests = 0
        self._found_a_host = False
        self._unresolved: list[str] = []
        self._probe_lock = threading.Lock()
        self._online: bool | None = None
        self._verdicts: dict[str, Verdict] = {}

    def finish(self, deadline: float | None) -> dict[str, Verdict]:
        self._start(self._look_up_hosts, min(_LOOKUP_WORKERS, len(self._by_host)))
        self._start(self._request_urls, min(_REQUEST_WORKERS, len(self._urls)))
        with self._state:
            while self._looking_up or self._ready or self._requests:
                left = 1.0 if deadline is None else deadline - time.monotonic()
                if left <= 0:
                    break
                # Short waits, so that Ctrl+C also works on Windows.
                self._state.wait(min(left, 1.0))
            return self._collect()

    def _collect(self) -> dict[str, Verdict]:
        verdicts = dict(self._verdicts)
        if self._found_a_host or self._online:
            unresolved = Verdict(BROKEN, "host name does not resolve")
        else:
            unresolved = Verdict(UNVERIFIED, "offline")
        for host in self._unresolved:
            verdicts.update(dict.fromkeys(self._by_host[host], unresolved))
        late = Verdict(UNVERIFIED, "time limit reached")
        return {url: verdicts.get(url, late) for url in self._urls}

    @staticmethod
    def _start(work: Callable[[], None], count: int) -> None:
        for _ in range(count):
            threading.Thread(target=work, daemon=True).start()

    def _look_up_hosts(self) -> None:
        while True:
            with self._state:
                if not self._to_look_up:
                    return
                host = self._to_look_up.popleft()
            found = _resolves(host)
            if not found:
                self._probe()
            with self._state:
                if found:
                    self._found_a_host = True
                    self._ready[host] = self._by_host[host].copy()
                else:
                    self._unresolved.append(host)
                self._looking_up -= 1
                self._state.notify_all()

    def _probe(self) -> None:
        """Find out, once, whether a failed lookup only means that we are offline."""
        with self._probe_lock:
            if self._found_a_host or self._online is not None:
                return
            online = _resolves(_PROBE_HOST)
            with self._state:
                self._online = online

    def _request_urls(self) -> None:
        while (item := self._next_url()) is not None:
            host, url = item
            verdict = self._request(url)
            with self._state:
                self._verdicts[url] = verdict
                self._busy[host] -= 1
                self._requests -= 1
                self._state.notify_all()

    def _next_url(self) -> tuple[str, str] | None:
        with self._state:
            while True:
                # The least busy host first: one slow site must not hold up the others.
                host = min(self._ready, key=self._busy.__getitem__, default=None)
                if host is not None and self._busy[host] < _REQUESTS_PER_HOST:
                    url = self._ready[host].popleft()
                    if not self._ready[host]:
                        del self._ready[host]
                    self._busy[host] += 1
                    self._requests += 1
                    return host, url
                if host is None and not self._looking_up:
                    return None
                self._state.wait()

    def _request(self, url: str) -> Verdict:
        try:
            try:
                verdict = self._ask(url, "HEAD")
            except (http.client.HTTPException, ConnectionError):
                verdict = None
            return verdict or self._ask(url, "GET") or Verdict(OK)
        except _NotFollowedError:
            return Verdict(UNVERIFIED, "redirects to an address that is not checked")
        except Exception as exc:  # A thread that dies would leave the run waiting.
            return Verdict(UNVERIFIED, _describe(exc))

    def _ask(self, url: str, method: str) -> Verdict | None:
        """The verdict, or ``None`` when HEAD does not settle it."""
        request = urllib.request.Request(url, method=method, headers=_HEADERS)
        try:
            # The body is not read.
            with self._opener.open(request, timeout=self._timeout):
                return Verdict(OK)
        except urllib.error.HTTPError as exc:
            exc.close()
            status, location = exc.code, exc.headers.get("Location")
        except urllib.error.URLError as exc:
            # urllib wraps what fails before the answer; the cause is what matters.
            raise exc.reason if isinstance(exc.reason, OSError) else exc from None
        if method == "HEAD" and status in _ASK_AGAIN:
            return None
        if status in (404, 410):
            return Verdict(BROKEN, f"HTTP {status}")
        if status == 405:
            # An API endpoint, for example: it is there, but not for GET.
            return Verdict(OK)
        if 300 <= status < 400:
            if location is None:
                return Verdict(OK)
            return Verdict(UNVERIFIED, f"HTTP {status}, redirect not followed to an end")
        return Verdict(UNVERIFIED, f"HTTP {status}")


class _NotFollowedError(Exception):
    pass


class _Redirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, may_follow: Callable[[str], bool]) -> None:
        self._may_follow = may_follow

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        if not self._may_follow(newurl):
            fp.close()
            raise _NotFollowedError
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            # Before Python 3.13 a redirected HEAD turns into a GET.
            new.method = req.get_method()
        return new


def _resolves(host: str) -> bool:
    for wait in (*_LOOKUP_RETRIES, None):
        try:
            socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        except UnicodeError:
            # An empty or overlong label: no such name can exist.
            return False
        except OSError:
            if wait is not None:
                time.sleep(wait)
        else:
            return True
    return False


def _describe(exc: Exception) -> str:
    if isinstance(exc, TimeoutError):
        return "timed out"
    if isinstance(exc, ssl.SSLError):
        return f"TLS error: {exc.reason or exc}"
    if isinstance(exc, socket.gaierror):
        # The URL's own host did resolve before the request.
        return "name lookup failed during the request"
    detail = getattr(exc, "strerror", None) or str(exc) or type(exc).__name__
    return f"connection failed: {detail}"
