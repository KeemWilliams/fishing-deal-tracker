"""The stores that block automated access, and the URL checks for their captures.
Stdlib only: `fpt/capture/validate.py` imports it.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Store:
    slug: str
    name: str
    domain: str  # the domain itself and any subdomain of it


STORES: tuple[Store, ...] = (
    Store("tackle_warehouse", "Tackle Warehouse", "tacklewarehouse.com"),
    Store("academy", "Academy Sports + Outdoors", "academy.com"),
    Store("dicks", "Dick's Sporting Goods", "dickssportinggoods.com"),
    Store("basspro", "Bass Pro Shops", "basspro.com"),
    Store("cabelas", "Cabela's", "cabelas.com"),
    Store("scheels", "Scheels", "scheels.com"),
    Store("west_marine", "West Marine", "westmarine.com"),
    Store("rei", "REI", "rei.com"),
    Store("llbean", "L.L.Bean", "llbean.com"),
    Store("defender", "Defender", "defender.com"),
    Store("big5", "Big 5 Sporting Goods", "big5sportinggoods.com"),
    Store("sierra", "Sierra", "sierra.com"),
    Store("public_lands", "Public Lands", "publiclands.com"),
)


def _on_domain(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def store_for_host(host: str) -> Store | None:
    host = (host or "").lower()
    return next((s for s in STORES if _on_domain(host, s.domain)), None)


def safe_url(url: object, domain: str) -> str | None:
    """`url` if it is plain https on `domain` or a subdomain of it, else None."""
    if not isinstance(url, str) or len(url) > 2048:
        return None
    # A browser reads "\" as "/", and urlsplit does not: refuse rather than disagree.
    if "\\" in url or any(ch <= " " for ch in url):
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
        return None
    return url if _on_domain((parts.hostname or "").lower(), domain) else None


def clean_raw_urls(raw: dict[str, str], host: str) -> dict[str, str]:
    """`raw` without an `image_url` or `listing_url` that is not on the captured store."""
    store = store_for_host(host)
    domain = store.domain if store else host.removeprefix("www.")
    return {
        key: value
        for key, value in raw.items()
        if key not in ("image_url", "listing_url") or safe_url(value, domain)
    }
