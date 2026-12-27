"""Which http(s) URLs a run looks at, and where they are written."""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from urllib.parse import urlsplit

from .config import Config
from .extract import extract_urls
from .scan import document_paths, is_under
from .scope import Scope
from .snapshot import Snapshot

# Hosts for examples and for the local machine: nobody expects them to answer.
_EXAMPLE_HOSTS = ("example.com", "example.org", "example.net")
_LOCAL_SUFFIXES = (".localhost", ".example", ".test", ".invalid", ".local")
# "127.1" and "0x7f.1" are addresses too, and no top-level domain is a number.
_NUMERIC_LABEL = re.compile(r"\d+|0x[0-9a-f]*")


@dataclass(frozen=True)
class UrlPlace:
    """One place where ``url`` is written."""

    source: str
    line: int
    url: str


def find_urls(scope: Scope, config: Config, under: Sequence[str] = ("",)) -> list[UrlPlace]:
    """The URLs to check in the documents in ``under``, in file order.

    With two points in time, only URLs that no document had before the change:
    moving a document or repeating a known URL adds nothing to check.
    """
    sources = [path for path in document_paths(scope.after, config) if is_under(path, under)]
    places = [
        place
        for place in _places(scope.after, sources)
        if is_checkable(place.url) and not config.ignores_url(place.url)
    ]
    if places and scope.before is not None:
        # All documents, whatever ``under`` is: the URL may come from any of them.
        before = _places(scope.before, document_paths(scope.before, config))
        known = {place.url for place in before}
        places = [place for place in places if place.url not in known]
    return places


def is_checkable(url: str) -> bool:
    """Whether ``url`` leads to a public host and carries no credentials."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".")
        # Reading the port is what rejects a placeholder like "host:PORT".
        _ = parts.port
    except ValueError:
        return False
    if "@" in parts.netloc or "." not in host or _is_address(host):
        return False
    if host.endswith(_LOCAL_SUFFIXES):
        return False
    return not any(host == name or host.endswith(f".{name}") for name in _EXAMPLE_HOSTS)


def with_prefix(place: UrlPlace, prefix: str) -> UrlPlace:
    return replace(place, source=f"{prefix}/{place.source}") if prefix else place


def places_to_json(places: Iterable[UrlPlace]) -> dict[str, object]:
    return {
        "urls": [{"source": place.source, "line": place.line, "url": place.url} for place in places]
    }


def _places(tree: Snapshot, sources: Sequence[str]) -> list[UrlPlace]:
    tree.load(sources)
    places: list[UrlPlace] = []
    for source in sources:
        found = extract_urls(tree.read_text(source) or "")
        # "[https://a.dev](https://a.dev)" is one place.
        places += dict.fromkeys(UrlPlace(source, item.line, item.url) for item in found)
    return places


def _is_address(host: str) -> bool:
    if _NUMERIC_LABEL.fullmatch(host.rsplit(".", 1)[-1]):
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True
