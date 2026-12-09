"""eBay Browse API: finds comparable ACTIVE listings to help price an item.

(Sold-price data lives in eBay's Marketplace Insights API, which is restricted,
so we don't rely on it.)

This uses an "application token": the app logs in as itself with your developer
keys, not as you. That's enough for searching public listings.
"""
import time

import httpx

from ..config import EBAY_CLIENT_ID, EBAY_CLIENT_SECRET, EBAY_ENV, EBAY_MARKETPLACE

_token = ""
_token_expires = 0.0


def ebay_configured() -> bool:
    return bool(EBAY_CLIENT_ID and EBAY_CLIENT_SECRET)


def _base() -> str:
    return "https://api.sandbox.ebay.com" if EBAY_ENV == "sandbox" else "https://api.ebay.com"


def _get_token() -> str:
    global _token, _token_expires
    if _token and time.time() < _token_expires - 60:
        return _token
    r = httpx.post(
        f"{_base()}/identity/v1/oauth2/token",
        auth=(EBAY_CLIENT_ID, EBAY_CLIENT_SECRET),
        data={"grant_type": "client_credentials", "scope": "https://api.ebay.com/oauth/api_scope"},
        timeout=20,
    )
    r.raise_for_status()
    data = r.json()
    _token = data["access_token"]
    _token_expires = time.time() + data.get("expires_in", 7200)
    return _token


def search_comps(query: str, limit: int = 20) -> tuple[list[dict], str]:
    """Return (comps, note). note explains why the list is empty, if it is."""
    if not ebay_configured():
        return [], "eBay keys not set up yet, so this is Claude's estimate only"
    if not query.strip():
        return [], "no search query"
    try:
        r = httpx.get(
            f"{_base()}/buy/browse/v1/item_summary/search",
            params={"q": query, "limit": limit},
            headers={
                "Authorization": f"Bearer {_get_token()}",
                "X-EBAY-C-MARKETPLACE-ID": EBAY_MARKETPLACE,
            },
            timeout=20,
        )
        r.raise_for_status()
    except httpx.HTTPStatusError as e:
        return [], f"eBay search failed ({e.response.status_code}); check your eBay keys"
    except httpx.HTTPError:
        return [], "couldn't reach eBay"

    comps = []
    for it in r.json().get("itemSummaries", []):
        price = (it.get("price") or {}).get("value")
        if price is None:
            continue
        comps.append({
            "title": it.get("title", ""),
            "price": float(price),
            "currency": (it.get("price") or {}).get("currency", "USD"),
            "condition": it.get("condition", ""),
            "url": it.get("itemWebUrl", ""),
            "image": (it.get("image") or {}).get("imageUrl", ""),
        })
    return comps, "" if comps else f'no active eBay listings matched "{query}"'
