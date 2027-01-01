"""RFC 9309 robots.txt parsing and path matching.

The standard library's parser has no `*` or `$`, takes the first matching rule
instead of the longest, and loses stacked `User-agent` lines. Patterns are
matched with plain string searches, never a regular expression, so a hostile
file cannot make a check run away.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from functools import lru_cache
from urllib.parse import quote

_PRODUCT_TOKEN_RE = re.compile(r"[A-Za-z_-]+")
_ESCAPE_RE = re.compile(r"%([0-9A-Fa-f]{2})")
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
# Left as written: reserved characters, and "%" of an existing escape.
_KEEP = ":/?#[]@!$&'()*+,;=%"


@dataclass
class Group:
    agents: list[str] = field(default_factory=list)  # lower case, or "*"
    rules: list[tuple[bool, str]] = field(default_factory=list)  # (allow, pattern)
    crawl_delays: list[float] = field(default_factory=list)


def _normalise(text: str) -> str:
    """One spelling for each URL: unreserved characters literal, everything
    else that needs it percent-encoded as UTF-8, hex in upper case."""

    def escape(match: re.Match) -> str:
        char = chr(int(match.group(1), 16))
        return char if char in _UNRESERVED else f"%{match.group(1).upper()}"

    return _ESCAPE_RE.sub(escape, quote(text, safe=_KEEP, errors="replace"))


def _remove_dot_segments(path: str) -> str:
    """The path the HTTP client really sends."""
    kept: list[str] = []
    segments = path.split("/")
    for segment in segments:
        if segment == "..":
            if len(kept) > 1:
                kept.pop()
        elif segment != ".":
            kept.append(segment)
    if segments[-1] in (".", ".."):
        kept.append("")
    return "/".join(kept)


def normalise_path(path_and_query: str) -> str:
    path, mark, query = path_and_query.split("#", 1)[0].partition("?")
    # Decoded first: the client reads "%2e" as "." and then removes dot segments.
    path = _remove_dot_segments(_normalise(path or "/"))
    # A literal "*" or "$" in a URL is matched by "%2A" or "%24" in a rule.
    full = path + mark + _normalise(query)
    return full.replace("*", "%2A").replace("$", "%24")


def _normalise_pattern(value: str) -> str:
    anchored = value.endswith("$")
    body = value[:-1] if anchored else value
    if not body.startswith(("/", "*")):
        body = "/" + body  # a slip in the file: read it the stricter way
    parts = [_normalise(part).replace("$", "%24") for part in body.split("*")]
    return re.sub(r"\*{2,}", "*", "*".join(parts)) + ("$" if anchored else "")


def _matches(pattern: str, path: str) -> bool:
    anchored = pattern.endswith("$")
    parts = (pattern[:-1] if anchored else pattern).split("*")
    if not path.startswith(parts[0]):
        return False
    at = len(parts[0])
    if len(parts) == 1:
        return not anchored or at == len(path)
    for part in parts[1:-1]:
        found = path.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    last = parts[-1]
    if anchored:
        return len(path) - len(last) >= at and path.endswith(last)
    return path.find(last, at) >= 0


def is_blanket(pattern: str) -> bool:
    """A rule that matches every path. Every path starts with "/", so an open
    rule matching "/" matches them all; an anchored one must also end in "*"."""
    if pattern.endswith("$"):
        return pattern[:-1].endswith("*") and _matches(pattern[:-1], "/")
    return _matches(pattern, "/")


@lru_cache(maxsize=64)
def parse(text: str) -> tuple[Group, ...]:
    groups: list[Group] = []
    naming = False  # the last member line was a User-agent line
    for raw in text.lstrip("\ufeff").splitlines():
        key, colon, value = raw.split("#", 1)[0].partition(":")
        if not colon:
            continue
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if not naming:
                groups.append(Group())
                naming = True
            token = _PRODUCT_TOKEN_RE.match(value)
            if value.startswith("*"):
                groups[-1].agents.append("*")
            elif token:
                groups[-1].agents.append(token.group().lower())
        elif key in ("allow", "disallow", "crawl-delay"):
            # Only a rule ends a list of names: Crawl-delay is not one (RFC 9309).
            naming = naming and key == "crawl-delay"
            if not groups or not value:
                continue
            if key != "crawl-delay":
                groups[-1].rules.append((key == "allow", _normalise_pattern(value)))
                continue
            try:
                delay = float(value)
            except ValueError:
                continue
            if delay >= 0 and not math.isnan(delay):
                groups[-1].crawl_delays.append(delay)
    return tuple(groups)


def groups_for(text: str, token: str) -> list[Group]:
    """Every group naming `token` ("*" for the default group). They count as one."""
    return [g for g in parse(text) if token.lower() in g.agents]


def is_allowed(groups: list[Group], path_and_query: str) -> bool:
    """The longest matching rule wins, Allow on a tie, and no match allows."""
    path = normalise_path(path_and_query)
    if path == "/robots.txt":
        return True
    best_length, allowed = -1, True
    for group in groups:
        for allow, pattern in group.rules:
            length = len(pattern)
            if (length > best_length or (length == best_length and allow)) and _matches(pattern, path):
                best_length, allowed = length, allow
    return allowed
