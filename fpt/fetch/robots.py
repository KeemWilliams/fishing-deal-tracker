"""robots.txt checking and the retailer admission rule (architecture doc 7.1).

A retailer (or a single page type) is crawled only if all hold:
1. robots.txt allows the target paths for our UA token AND for `*`.
2. robots.txt does not disallow the whole site for any named AI/automated
   agent group (checked by the caller against a known-disallowed-group
   list; this module only evaluates path allow/disallow).
3. No challenge or block observed in the admission probe (fetch-layer
   concern, not this module's).
4. Pages are reachable by plain HTTP (data API retailers are exempt).

This module implements checks 1 and the mechanics for 2 (scanning group
names); checks 3/4 are enforced elsewhere (fetch layer / config).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from fpt.fetch import robots_rules
from fpt.fetch.identity import BOT_TOKEN

# RFC 9309 asks for at least 500 KiB to be read. A larger file is not cut,
# which could drop a Disallow: nothing on that host is crawled.
MAX_ROBOTS_BYTES = 500 * 1024
# A store asking for more than this between requests cannot be crawled in a run.
MAX_CRAWL_DELAY_S = 600

# A blanket disallow ("/") for any of these token groups is treated as the
# site stating its position toward automated agents -- we do not argue our
# token is technically different (architecture doc 7.1, item 2).
NAMED_AGENT_GROUPS_TO_RESPECT = (
    "GPTBot",
    "ClaudeBot",
    "Claude-Web",
    "anthropic-ai",
    "CCBot",
    "Google-Extended",
    "*",
)


@dataclass(frozen=True)
class RobotsCheck:
    allowed: bool
    reason: str | None
    robots_txt_sha256: str | None


def _fetch_robots_text(base_url: str, fetch_text) -> str | None:
    """`fetch_text` is a callable(url) -> str | None, injected so this
    module has no direct HTTP dependency (keeps it unit-testable without
    network access)."""
    robots_url = urljoin(base_url, "/robots.txt")
    return fetch_text(robots_url)


def check_admission(
    *,
    base_url: str,
    path: str,
    fetch_text,
    identified_user_agent: str = BOT_TOKEN,
) -> RobotsCheck:
    """Evaluate admission rule items 1 and 2 for a single path.

    Returns allowed=False with a reason string the moment either check
    fails -- callers should treat that retailer/page-type as permanently
    excluded until config is changed by a human, not retried.
    """
    text = _fetch_robots_text(base_url, fetch_text)
    if text is None:
        # No robots.txt at all is conventionally "allow everything", but
        # for this project's politeness posture we require a resolvable
        # robots.txt before crawling anything -- fail closed.
        return RobotsCheck(allowed=False, reason="robots_txt_unreachable", robots_txt_sha256=None)

    size = len(text.encode("utf-8", errors="replace"))
    if size > MAX_ROBOTS_BYTES:
        return RobotsCheck(allowed=False, reason="robots_txt_too_large", robots_txt_sha256=None)
    digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()

    def refused(reason: str) -> RobotsCheck:
        return RobotsCheck(allowed=False, reason=reason, robots_txt_sha256=digest)

    for group_name in NAMED_AGENT_GROUPS_TO_RESPECT:
        if _group_disallows_everything(text, group_name):
            return refused(f"whole_site_disallowed_for_group:{group_name}")

    for ua in (identified_user_agent, "*"):
        # The product token only: the full string carries the contact email,
        # and reasons are printed to run logs.
        token = ua.split("/")[0]
        groups = robots_rules.groups_for(text, token) or robots_rules.groups_for(text, "*")
        if not robots_rules.is_allowed(groups, path):
            return refused(f"disallowed_for_ua:{token}")

    delay = crawl_delay_seconds(text, identified_user_agent)
    if delay is not None and delay > MAX_CRAWL_DELAY_S:
        return refused("crawl_delay_too_long")

    return RobotsCheck(allowed=True, reason=None, robots_txt_sha256=digest)


def _group_disallows_everything(robots_text: str, group_name: str) -> bool:
    """True if a group naming `group_name` disallows every path."""
    return any(
        not allow and robots_rules.is_blanket(pattern)
        for group in robots_rules.groups_for(robots_text, group_name)
        for allow, pattern in group.rules
    )


class RobotsGate:
    """Per-retailer robots.txt admission, cached for one `fpt tick` run
    (security review M2: "every fetch ... must pass robots.txt admission").

    robots.txt is fetched at most ONCE per retailer per gate instance
    (cheap re-checks of `check_admission`/`crawl_delay_seconds` against the
    cached text for every subsequent path this tick), through the SAME
    SSRF-guarded fetch path every other request uses
    (`fpt.fetch.url_safety.fetch_safely`) -- robots.txt is fetched from the
    retailer's own allowlisted host, never an arbitrary URL.
    """

    def __init__(self) -> None:
        self._text_cache: dict[str, str | None] = {}

    def _robots_text(
        self,
        *,
        retailer_slug: str,
        base_url: str,
        fetcher,
        egress,
        user_agent: str,
        timeout_s: float,
        allowed_hosts,
        resolver=None,
    ) -> str | None:
        robots_url = urljoin(base_url, "/robots.txt")
        key = f"{retailer_slug} {robots_url}"
        if key in self._text_cache:
            return self._text_cache[key]

        # Local import: avoids a hard import-time dependency from this
        # module (unit-tested with no fetch layer at all) on the fetch
        # package's URL-safety module.
        from fpt.core.models import FetchRequest, PageType
        from fpt.fetch.url_safety import UnsafeUrlError, fetch_safely

        text: str | None
        try:
            request = FetchRequest(task_id=0, page_type=PageType.PRODUCT, url=robots_url)
            response = fetch_safely(
                fetcher, request, egress, user_agent, timeout_s,
                allowed_hosts=allowed_hosts, resolver=resolver,
            )
            text = response.body.decode("utf-8", errors="replace") if response.status == 200 else None
        except UnsafeUrlError:
            text = None
        except Exception:  # noqa: BLE001 - any transport failure -> fail closed (no text -> not admitted)
            text = None

        self._text_cache[key] = text
        return text

    def admits(
        self,
        *,
        retailer_slug: str,
        base_url: str,
        path: str,
        fetcher,
        egress,
        user_agent: str,
        timeout_s: float,
        allowed_hosts,
        resolver=None,
    ) -> RobotsCheck:
        text = self._robots_text(
            retailer_slug=retailer_slug, base_url=base_url, fetcher=fetcher, egress=egress,
            user_agent=user_agent, timeout_s=timeout_s, allowed_hosts=allowed_hosts, resolver=resolver,
        )
        return check_admission(base_url=base_url, path=path, fetch_text=lambda _url: text, identified_user_agent=user_agent)

    def admits_url(self, url: str, **kwargs) -> RobotsCheck:
        """`admits` for a full URL, under the robots.txt of its own host."""
        parts = urlsplit(url)
        path = parts.path or "/"
        # An empty query is still sent with its "?".
        if "?" in url.split("#", 1)[0]:
            path += f"?{parts.query}"
        return self.admits(base_url=f"{parts.scheme}://{parts.netloc}", path=path, **kwargs)

    def crawl_delay(
        self,
        *,
        retailer_slug: str,
        base_url: str,
        fetcher,
        egress,
        user_agent: str,
        timeout_s: float,
        allowed_hosts,
        resolver=None,
    ) -> float | None:
        text = self._robots_text(
            retailer_slug=retailer_slug, base_url=base_url, fetcher=fetcher, egress=egress,
            user_agent=user_agent, timeout_s=timeout_s, allowed_hosts=allowed_hosts, resolver=resolver,
        )
        if text is None:
            return None
        return crawl_delay_seconds(text, user_agent)


def crawl_delay_seconds(robots_text: str, user_agent: str) -> float | None:
    """The Crawl-delay of the group naming us, else of the "*" group."""
    for token in (user_agent.split("/")[0], "*"):
        delays = [d for g in robots_rules.groups_for(robots_text, token) for d in g.crawl_delays]
        if delays:
            return max(delays)
    return None
