"""HTTP fetch layer built on scrapling's plain `Fetcher`.

Per architecture doc A4 / 7.2: plain HTTP only, identified user agent, no
stealth or bypass tooling by default. `HttpFetcher` accepts a
`use_stealth` flag (default False) so a future, explicitly-approved
per-retailer escalation (Q3/Q4 owner decision) is a config change, not a
code change -- but nothing in this codebase turns it on today. The proxy
slot (`EgressConfig.proxy_url_env`) is likewise wired through and left
unset; DIRECT is the only mode exercised by tackle_warehouse.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from urllib.parse import urlsplit

from fpt.core.models import FetchRequest, FetchResponse
from fpt.fetch.fetcher import EgressConfig, FetchTransportError
from fpt.fetch.redact import redact
from fpt.fetch.snapshots import snapshot_ref_for, write_snapshot

logger = logging.getLogger(__name__)

# Security review M3: cap how many bytes a single response body may carry.
# The cap is enforced WHILE downloading (`_CappedBody`), on decompressed
# bytes, so an oversized, hostile or compression-bomb response is aborted
# instead of being buffered first.
#
# The original cap was 5 MB for every response: no product or listing page
# needs more, and a small container cannot afford a large one. It stopped
# fitting one endpoint only: a full Shopify `products.json?limit=250` page was
# measured at 8.65 MB, and a store with many variants per product can be
# larger. So the default stays low and only that endpoint gets more room.
MAX_BODY_BYTES = 8 * 1024 * 1024
MAX_SHOPIFY_LISTING_BYTES = 24 * 1024 * 1024

# Attempts per request on a transport error (an over-cap body is never retried).
TRANSPORT_ATTEMPTS = 3
RETRY_DELAY_S = 1.0

# Security review M3: cap redirect hops scrapling's underlying HTTP client
# will follow for one request.
MAX_REDIRECTS = 5


def max_body_bytes_for(url: str) -> int:
    """The download cap for a request URL."""
    if urlsplit(url).path.endswith("/products.json"):
        return MAX_SHOPIFY_LISTING_BYTES
    return MAX_BODY_BYTES


def _too_large(cap: int) -> FetchTransportError:
    return FetchTransportError("connection", f"response body exceeds the cap of {cap} bytes (MAX_BODY_BYTES)")


class _CappedBody:
    """curl write callback that keeps at most `cap` bytes."""

    def __init__(self, cap: int):
        self.cap = cap
        self.size = 0
        self.overflowed = False
        self._chunks: list[bytes] = []

    def write(self, chunk: bytes) -> int:
        self.size += len(chunk)
        if self.size > self.cap:
            self.overflowed = True
            self._chunks.clear()
            return 0  # fewer bytes than offered: curl aborts the transfer
        self._chunks.append(bytes(chunk))
        return len(chunk)

    def take(self) -> bytes:
        body = b"".join(self._chunks)
        self._chunks.clear()
        return body


class HttpFetcher:
    """Fetcher implementation for page_scraper adapters (architecture doc 3.2).

    `use_stealth` and `proxy_url_env` are read from EgressConfig at call
    time so the same instance serves every retailer with per-retailer
    policy; neither is exercised in the MVP admission set (tackle_warehouse
    is DIRECT, no stealth -- see architecture doc 7.1/7.3).

    Security review M2: `use_stealth=True` on this constructor is
    necessary but never sufficient on its own -- the CLI (`--use-stealth`)
    must ALSO be combined with the target retailer's own
    `stealth_approved: true` config flag (default false for every
    retailer) before a stealth-capable instance is ever constructed for
    that retailer. This class does not read config itself (it has no
    retailer context); `fpt/cli.py` is the single place that computes the
    AND of both conditions before instantiating one of these per retailer.
    """

    def __init__(self, *, use_stealth: bool = False, snapshot_dir=None):
        self.use_stealth = use_stealth
        self.snapshot_dir = snapshot_dir

    def fetch(
        self,
        request: FetchRequest,
        egress: EgressConfig,
        user_agent: str,
        timeout_s: float,
    ) -> FetchResponse:
        if egress.mode == "API":
            raise FetchTransportError(
                "connection", "HttpFetcher does not handle API egress mode"
            )

        proxy_url = None
        if egress.mode == "PROXY":
            if not egress.proxy_url_env:
                raise FetchTransportError(
                    "proxy", "PROXY egress mode requires proxy_url_env"
                )
            proxy_url = os.environ.get(egress.proxy_url_env)
            if not proxy_url:
                raise FetchTransportError(
                    "proxy", f"proxy env var {egress.proxy_url_env} is unset"
                )

        headers = {"User-Agent": user_agent}

        try:
            response = self._do_fetch(request, headers, proxy_url, timeout_s)
        except FetchTransportError:
            raise
        except Exception as exc:  # noqa: BLE001 - classify anything else as connection
            raise FetchTransportError("connection", redact(str(exc))) from exc

        fetched_at = datetime.now(timezone.utc)
        body = bytes(getattr(response, "body", None) or b"")
        status = int(getattr(response, "status", 0))
        final_url = str(getattr(response, "url", request.url) or request.url)
        raw_headers = dict(getattr(response, "headers", {}) or {})
        elapsed_ms = int(getattr(response, "elapsed_ms", 0) or 0)

        # Security review M3: backstop for the browser path, which has no
        # streaming cap. The plain path already aborted during download.
        cap = max_body_bytes_for(request.url)
        if len(body) > cap:
            raise _too_large(cap)

        # Security review M5 originally treated any snapshot write failure as
        # a FAILED FETCH (raising here) specifically to avoid the OLD
        # behavior of swallowing the error to snapshot_ref="" -- an empty
        # ref meant every write failure silently produced the SAME ref, and
        # fpt/store/observations.py dedupes new observations against an
        # existing one with the same (offer_id, snapshot_ref), so a second,
        # unrelated write-failed fetch would look like a replay of the first
        # and get silently dropped.
        #
        # Bug fix 2026-09-13: that "raise on write failure" rule turned out
        # to be too strong in practice -- on the GitHub Actions runner
        # `/var/lib/fpt` is not writable at all, so EVERY fetch failed with
        # FetchTransportError, robots.py's admission check caught it and
        # reported `robots_txt_unreachable`, and the daily crawl wrote zero
        # rows. A snapshot is an audit artifact, not the fetch itself: a
        # write failure is now non-fatal and only logged, and the fetched
        # response is still returned so callers (robots check, discovery,
        # adapter parsing) can use it.
        #
        # The dedupe-safety concern above is still fully addressed: the ref
        # is a pure function of (task_id, fetched_at, content hash) via
        # `snapshot_ref_for`, computed unconditionally BEFORE the write is
        # even attempted, so it is never empty and two different
        # write-failed fetches (different content and/or timestamp) never
        # collide on the same ref.
        snapshot_ref = snapshot_ref_for(request.task_id, fetched_at, body)
        try:
            written_ref = write_snapshot(
                body,
                task_id=request.task_id,
                fetched_at=fetched_at,
                snapshot_dir=self.snapshot_dir,
            )
            snapshot_ref = written_ref or snapshot_ref
        except Exception as exc:  # noqa: BLE001 - never let an audit-artifact write abort the fetch
            logger.warning(
                "snapshot write failed for task_id=%s (continuing without a "
                "persisted snapshot; using content-hash ref %s): %s",
                request.task_id,
                snapshot_ref,
                redact(str(exc)),
            )

        return FetchResponse(
            request=request,
            status=status,
            final_url=final_url,
            headers=raw_headers,
            body=body,
            elapsed_ms=elapsed_ms,
            fetched_at=fetched_at,
            egress_mode=egress.mode,
            snapshot_ref=snapshot_ref,
        )

    def _do_fetch(self, request: FetchRequest, headers: dict, proxy_url: str | None, timeout_s: float):
        """Isolated for testability: tests monkeypatch this rather than the
        network. Uses scrapling's plain `Fetcher` (never StealthyFetcher)
        unless `use_stealth` was explicitly set on this instance.

        The crawler is identified and honest: only our own headers (plus
        curl's Host/Accept/Accept-Encoding) go out. Scrapling's defaults add a
        fake Google referer (`stealthy_headers`) and a Chrome header and TLS
        fingerprint (`impersonate`), so both are switched off here."""
        if self.use_stealth:
            from scrapling.fetchers import StealthyFetcher

            kwargs = {
                "useragent": headers["User-Agent"],
                "google_search": False,
                "timeout": timeout_s * 1000,  # the browser fetcher counts milliseconds
            }
            if proxy_url:
                kwargs["proxy"] = proxy_url
            return StealthyFetcher.fetch(request.url, **kwargs)

        from scrapling.fetchers import Fetcher

        # Security review M3: cap redirect hops. Combined with
        # fpt/fetch/url_safety.py's post-fetch check of `final_url`, a
        # malicious or misconfigured redirect chain can neither run away
        # indefinitely nor land somewhere off the retailer's allowlist.
        kwargs = {
            "headers": headers,
            "timeout": timeout_s,
            "max_redirects": MAX_REDIRECTS,
            "stealthy_headers": False,
            "impersonate": None,
            # Retried below: a retry inside scrapling would reuse the buffer.
            "retries": 1,
        }
        if proxy_url:
            kwargs["proxy"] = proxy_url

        cap = max_body_bytes_for(request.url)
        for attempt in range(1, TRANSPORT_ATTEMPTS + 1):
            body = _CappedBody(cap)
            try:
                response = Fetcher.get(request.url, content_callback=body.write, **kwargs)
            except Exception:
                if body.overflowed:
                    raise _too_large(cap) from None
                if attempt == TRANSPORT_ATTEMPTS:
                    raise
                time.sleep(RETRY_DELAY_S)
                continue
            if body.overflowed:
                raise _too_large(cap)
            return SimpleNamespace(
                body=body.take(), status=response.status, url=response.url, headers=response.headers
            )
