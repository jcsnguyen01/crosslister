"""Posting to eBay through eBay's official Sell APIs.

How it fits together (eBay's own words in brackets):
  1. You sign in on eBay's website once ("OAuth consent"). eBay hands this app a
     long-lived token, so the app never sees or stores your eBay password.
  2. Your photos are uploaded to eBay's picture hosting ("Media API").
  3. The item itself is saved in your eBay inventory ("inventory item"): title,
     description, condition, item specifics, photo links.
  4. An "offer" adds the selling part: price, category, and your shipping /
     payment / return policies.
  5. "Publish" turns the offer into a live listing and gives back the listing ID.
  Ending the listing is "withdraw" on the offer.

Everything works against either the eBay SANDBOX (a fake eBay for testing) or
PRODUCTION (the real site), chosen by EBAY_POST_TO in .env.
"""
from __future__ import annotations

import html
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlparse

import httpx

from ..config import (
    EBAY_CLIENT_ID,
    EBAY_CLIENT_SECRET,
    EBAY_MARKETPLACE,
    EBAY_RUNAME,
    EBAY_SANDBOX_CLIENT_ID,
    EBAY_SANDBOX_CLIENT_SECRET,
    EBAY_SANDBOX_RUNAME,
)
from ..db import EbayAccount, get_session

HOSTS = {
    "sandbox": {
        "api": "https://api.sandbox.ebay.com",
        "auth": "https://auth.sandbox.ebay.com",
        "media": "https://apim.sandbox.ebay.com",
        "web": "https://sandbox.ebay.com",
    },
    "production": {
        "api": "https://api.ebay.com",
        "auth": "https://auth.ebay.com",
        "media": "https://apim.ebay.com",
        "web": "https://www.ebay.com",
    },
}

# What the app asks permission for when you sign in: manage your listings, read your
# business policies, and read your orders (to record sales). Nothing about payments.
SCOPES = [
    "https://api.ebay.com/oauth/api_scope",
    "https://api.ebay.com/oauth/api_scope/sell.inventory",
    "https://api.ebay.com/oauth/api_scope/sell.account",
    "https://api.ebay.com/oauth/api_scope/sell.fulfillment.readonly",
]

# Our condition words -> eBay's condition codes for clothing, shoes & accessories.
CONDITIONS = {
    "New with tags": "NEW",
    "New without tags": "NEW_OTHER",
    "Excellent": "PRE_OWNED_EXCELLENT",
    "Good": "USED_EXCELLENT",  # eBay shows this as "Pre-owned - Good"
    "Fair": "PRE_OWNED_FAIR",
    "Poor": "PRE_OWNED_FAIR",
}

MAX_PHOTOS = 24  # eBay's limit per listing


class EbayError(Exception):
    """Something eBay refused, with a message that makes sense to a person."""


# ---------------------------------------------------------------- keys & sign-in

def keys(env: str) -> tuple[str, str, str]:
    """(client id, client secret, RuName) for sandbox or production."""
    if env == "sandbox":
        return EBAY_SANDBOX_CLIENT_ID, EBAY_SANDBOX_CLIENT_SECRET, EBAY_SANDBOX_RUNAME
    return EBAY_CLIENT_ID, EBAY_CLIENT_SECRET, EBAY_RUNAME


def keys_missing(env: str) -> list[str]:
    names = (
        ["EBAY_SANDBOX_CLIENT_ID", "EBAY_SANDBOX_CLIENT_SECRET", "EBAY_SANDBOX_RUNAME"]
        if env == "sandbox"
        else ["EBAY_CLIENT_ID", "EBAY_CLIENT_SECRET", "EBAY_RUNAME"]
    )
    return [n for n, v in zip(names, keys(env)) if not v]


def account(env: str) -> EbayAccount:
    with get_session() as s:
        acc = s.get(EbayAccount, env)
        if not acc:
            acc = EbayAccount(env=env)
            s.add(acc)
            s.commit()
            s.refresh(acc)
        return acc


def save_account(acc: EbayAccount) -> None:
    with get_session() as s:
        s.merge(acc)
        s.commit()


def is_connected(env: str) -> bool:
    acc = account(env)
    return bool(acc.refresh_token) and (acc.refresh_expires is None or _aware(acc.refresh_expires) > _now())


def sign_in_url(env: str, state: str) -> str:
    """The eBay page where you approve this app."""
    client_id, _, runame = keys(env)
    params = {
        "client_id": client_id,
        "redirect_uri": runame,  # eBay calls it redirect_uri but wants the RuName here
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "state": state,
    }
    return f"{HOSTS[env]['auth']}/oauth2/authorize?" + urlencode(params, quote_via=quote)


def code_from_url(pasted: str) -> tuple[str, str]:
    """Pull (code, state) out of the web address eBay sent you to after signing in."""
    q = parse_qs(urlparse(pasted.strip()).query)
    return (q.get("code") or [""])[0], (q.get("state") or [""])[0]


def finish_sign_in(env: str, code: str) -> None:
    """Swap the one-time code from eBay's sign-in page for tokens, and save them."""
    client_id, secret, runame = keys(env)
    r = httpx.post(
        f"{HOSTS[env]['api']}/identity/v1/oauth2/token",
        auth=(client_id, secret),
        data={"grant_type": "authorization_code", "code": code, "redirect_uri": runame},
        timeout=30,
    )
    if r.status_code != 200:
        raise EbayError(f"eBay didn't accept the sign-in ({_err_text(r)}). Try connecting again; the code only lasts 5 minutes.")
    data = r.json()
    acc = account(env)
    acc.access_token = data["access_token"]
    acc.access_expires = _now() + timedelta(seconds=data.get("expires_in", 7200))
    acc.refresh_token = data["refresh_token"]
    acc.refresh_expires = _now() + timedelta(seconds=data.get("refresh_token_expires_in", 47304000))
    acc.connected_at = _now()
    save_account(acc)


def disconnect(env: str) -> None:
    acc = account(env)
    acc.access_token = acc.refresh_token = ""
    acc.access_expires = acc.refresh_expires = acc.connected_at = None
    save_account(acc)


def _user_token(env: str) -> str:
    """A valid access token, refreshed from the long-lived token when it runs out."""
    acc = account(env)
    if not acc.refresh_token:
        raise EbayError("eBay isn't connected yet. Open Settings → eBay and press Connect.")
    if acc.access_token and acc.access_expires and _aware(acc.access_expires) > _now() + timedelta(minutes=2):
        return acc.access_token
    client_id, secret, _ = keys(env)
    r = httpx.post(
        f"{HOSTS[env]['api']}/identity/v1/oauth2/token",
        auth=(client_id, secret),
        data={"grant_type": "refresh_token", "refresh_token": acc.refresh_token, "scope": " ".join(SCOPES)},
        timeout=30,
    )
    if r.status_code != 200:
        raise EbayError(f"eBay sign-in has expired or was revoked ({_err_text(r)}). Connect again in Settings → eBay.")
    data = r.json()
    acc.access_token = data["access_token"]
    acc.access_expires = _now() + timedelta(seconds=data.get("expires_in", 7200))
    save_account(acc)
    return acc.access_token


# ---------------------------------------------------------------- talking to eBay

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: datetime) -> datetime:
    """SQLite gives dates back without a timezone; they were saved as UTC."""
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _err_text(r: httpx.Response) -> str:
    try:
        body = r.json()
    except ValueError:
        return f"HTTP {r.status_code}"
    if "error_description" in body:  # sign-in errors look different
        return body["error_description"]
    msgs = []
    for e in body.get("errors", []):
        m = e.get("longMessage") or e.get("message") or ""
        if m and m not in msgs:
            msgs.append(m)
    return " / ".join(msgs) or f"HTTP {r.status_code}"


def _call(env: str, method: str, path: str, *, ok=(200, 201, 204), host: str = "api", **kw) -> httpx.Response:
    headers = {
        "Authorization": f"Bearer {_user_token(env)}",
        "Content-Language": "en-US",
        "Accept-Language": "en-US",
        **kw.pop("headers", {}),
    }
    if "json" in kw:
        headers["Content-Type"] = "application/json"
    url = path if path.startswith("http") else HOSTS[env][host] + path
    try:
        r = httpx.request(method, url, headers=headers, timeout=60, **kw)
    except httpx.HTTPError as e:
        raise EbayError(f"Couldn't reach eBay ({e.__class__.__name__}). Check your internet connection.")
    if r.status_code not in ok:
        raise EbayError(_err_text(r))
    return r


# ---------------------------------------------------------------- settings: policies & location

def list_policies(env: str) -> dict[str, list[dict]]:
    """Your shipping, payment and return policies, as {kind: [{id, name}]}."""
    out = {}
    for kind, key, id_key in [
        ("fulfillment", "fulfillmentPolicies", "fulfillmentPolicyId"),
        ("payment", "paymentPolicies", "paymentPolicyId"),
        ("return", "returnPolicies", "returnPolicyId"),
    ]:
        r = _call(env, "GET", f"/sell/account/v1/{kind}_policy", params={"marketplace_id": EBAY_MARKETPLACE})
        out[kind] = [{"id": p[id_key], "name": p.get("name", p[id_key])} for p in r.json().get(key, [])]
    return out


def opt_in_to_policies(env: str) -> None:
    """Turn on 'business policies' for your account (needed once before policies exist)."""
    _call(env, "POST", "/sell/account/v1/program/opt_in", json={"programType": "SELLING_POLICY_MANAGEMENT"}, ok=(200, 201, 204, 409))


def create_test_policies(env: str) -> None:
    """Sandbox only: make a simple free-shipping, 30-day-returns set so you can test."""
    if env != "sandbox":
        raise EbayError("Test policies are only made in the sandbox. Create your real ones in eBay Seller Hub.")
    opt_in_to_policies(env)
    common = {"marketplaceId": EBAY_MARKETPLACE, "categoryTypes": [{"name": "ALL_EXCLUDING_MOTORS_VEHICLES"}]}
    stamp = time.strftime("%H%M%S")  # names must be unique
    _call(env, "POST", "/sell/account/v1/fulfillment_policy", json={
        **common,
        "name": f"Crosslister test shipping {stamp}",
        "handlingTime": {"value": 2, "unit": "DAY"},
        "shippingOptions": [{
            "optionType": "DOMESTIC",
            "costType": "FLAT_RATE",
            "shippingServices": [{
                "shippingCarrierCode": "USPS",
                "shippingServiceCode": "USPSPriority",
                "freeShipping": True,
                "shippingCost": {"value": "0.00", "currency": "USD"},
            }],
        }],
    })
    _call(env, "POST", "/sell/account/v1/payment_policy", json={
        **common, "name": f"Crosslister test payment {stamp}", "immediatePay": True,
    })
    _call(env, "POST", "/sell/account/v1/return_policy", json={
        **common,
        "name": f"Crosslister test returns {stamp}",
        "returnsAccepted": True,
        "returnPeriod": {"value": 30, "unit": "DAY"},
        "returnShippingCostPayer": "BUYER",
    })


def save_location(env: str, *, name: str, city: str, state: str, postal_code: str, phone: str) -> str:
    """Tell eBay where items ship from. eBay requires state and phone; only city/state show to buyers."""
    key = "crosslister-home"
    body = {
        "name": name or "Home",
        "location": {"address": {
            "city": city, "stateOrProvince": state, "postalCode": postal_code, "country": "US",
        }},
        "phone": phone,
        "locationTypes": ["WAREHOUSE"],
    }
    try:
        _call(env, "POST", f"/sell/inventory/v1/location/{key}", json=body)
    except EbayError as e:
        if "already exists" not in str(e).lower():
            raise
        # Already there: update the details instead
        _call(env, "POST", f"/sell/inventory/v1/location/{key}/update_location_details", json={
            "name": body["name"], "location": body["location"], "phone": phone,
        })
    acc = account(env)
    acc.location_key = key
    save_account(acc)
    return key


def ready_to_post(env: str) -> list[str]:
    """What's still missing before posting can work. Empty list = ready."""
    missing = []
    if keys_missing(env):
        missing.append("eBay keys in .env: " + ", ".join(keys_missing(env)))
        return missing
    if not is_connected(env):
        missing.append("connect your eBay account")
        return missing
    acc = account(env)
    if not (acc.fulfillment_policy_id and acc.payment_policy_id and acc.return_policy_id):
        missing.append("pick your shipping, payment and return policies")
    if not acc.location_key:
        missing.append("set where items ship from")
    return missing


# ---------------------------------------------------------------- categories

def suggest_category(query: str) -> tuple[str, str]:
    """(category id, name) eBay suggests for some words, e.g. 'our legacy sweatshirt'.

    Uses eBay's Taxonomy API with your PRODUCTION keys (the sandbox doesn't have
    this). The sandbox uses the same category numbers for most categories."""
    from ..services.pricing import _base, _get_token, ebay_configured

    if not ebay_configured() or not query.strip():
        return "", ""
    try:
        r = httpx.get(
            f"{_base()}/commerce/taxonomy/v1/category_tree/0/get_category_suggestions",
            params={"q": query[:350]},
            headers={"Authorization": f"Bearer {_get_token()}"},
            timeout=20,
        )
        r.raise_for_status()
    except httpx.HTTPError:
        return "", ""
    for s in r.json().get("categorySuggestions", []):
        cat = s.get("category") or {}
        if cat.get("categoryId"):
            return cat["categoryId"], cat.get("categoryName", "")
    return "", ""


def required_aspects(category_id: str) -> list[str]:
    """Item specifics eBay insists on for this category (e.g. Brand, Size, Department)."""
    from ..services.pricing import _base, _get_token, ebay_configured

    if not ebay_configured() or not category_id:
        return []
    try:
        r = httpx.get(
            f"{_base()}/commerce/taxonomy/v1/category_tree/0/get_item_aspects_for_category",
            params={"category_id": category_id},
            headers={"Authorization": f"Bearer {_get_token()}"},
            timeout=20,
        )
        r.raise_for_status()
    except httpx.HTTPError:
        return []
    return [
        a["localizedAspectName"]
        for a in r.json().get("aspects", [])
        if (a.get("aspectConstraint") or {}).get("aspectRequired")
    ]


# ---------------------------------------------------------------- building the listing

def build_aspects(specifics: list[dict], analysis: dict) -> dict[str, list[str]]:
    """Item specifics as eBay wants them: {"Brand": ["Our Legacy"], ...}."""
    aspects: dict[str, list[str]] = {}
    for sp in specifics:
        name, value = sp.get("name", "").strip()[:65], sp.get("value", "").strip()[:65]
        if name and value and name not in aspects:
            aspects[name] = [value]
    # Fill the basics from the item details if the specifics don't have them
    for name, key in [("Brand", "brand"), ("Size", "size"), ("Color", "color"), ("Material", "material"), ("Type", "item_type"), ("Department", "department")]:
        if name not in aspects and analysis.get(key):
            aspects[name] = [str(analysis[key])[:65]]
    return aspects


def missing_aspects(required: list[str], aspects: dict) -> list[str]:
    have = {k.lower() for k in aspects}
    return [r for r in required if r.lower() not in have]


def description_html(text: str) -> str:
    """Plain text with line breaks -> simple HTML eBay shows nicely."""
    paras = [p.strip() for p in text.strip().split("\n\n") if p.strip()]
    return "".join("<p>" + html.escape(p).replace("\n", "<br>") + "</p>" for p in paras)


def condition_for(analysis: dict) -> str:
    return CONDITIONS.get(analysis.get("condition") or "", "USED_EXCELLENT")


def upload_photo(env: str, path: Path) -> str:
    """Upload one photo to eBay's picture hosting; returns its https web address."""
    with open(path, "rb") as f:
        r = _call(
            env, "POST", "/commerce/media/v1_beta/image/create_image_from_file",
            host="media", files={"image": (path.name, f, "image/jpeg")}, ok=(200, 201),
        )
    location = r.headers.get("location") or r.headers.get("Location")
    if location:
        r = _call(env, "GET", location)
    data = r.json()
    url = data.get("imageUrl") or data.get("maxDimensionImageUrl")
    if not url:
        raise EbayError("eBay accepted a photo but didn't return its address")
    return url


def post(env: str, *, sku: str, title: str, description: str, price: float, category_id: str,
         analysis: dict, specifics: list[dict], photo_paths: list[Path], offer_id: str = "") -> dict:
    """Create or update the listing on eBay and publish it. Returns ids and the link."""
    problems = ready_to_post(env)
    if problems:
        raise EbayError("Not set up yet: " + "; ".join(problems) + ". Open Settings → eBay.")
    if not category_id:
        raise EbayError("No eBay category. Type a category number on the eBay card (Find one with the 'Suggest' button).")
    if not photo_paths:
        raise EbayError("No photos to upload")
    acc = account(env)
    condition = condition_for(analysis)

    image_urls = [upload_photo(env, p) for p in photo_paths[:MAX_PHOTOS]]

    aspects = build_aspects(specifics, analysis)
    product = {
        "title": title[:80],
        "description": description[:4000],
        "aspects": aspects,
        "imageUrls": image_urls,
    }
    if aspects.get("Brand"):
        product["brand"] = aspects["Brand"][0]
    inventory_item = {
        "availability": {"shipToLocationAvailability": {"quantity": 1}},
        "condition": condition,
        "product": product,
    }
    flaws = analysis.get("flaws") or []
    if flaws and (not condition.startswith("NEW") or condition == "NEW_WITH_DEFECTS"):
        inventory_item["conditionDescription"] = "; ".join(flaws)[:1000]
    _call(env, "PUT", f"/sell/inventory/v1/inventory_item/{quote(sku)}", json=inventory_item)

    offer = {
        "availableQuantity": 1,
        "categoryId": category_id,
        "listingDescription": description_html(description),
        "listingPolicies": {
            "fulfillmentPolicyId": acc.fulfillment_policy_id,
            "paymentPolicyId": acc.payment_policy_id,
            "returnPolicyId": acc.return_policy_id,
        },
        "merchantLocationKey": acc.location_key,
        "pricingSummary": {"price": {"value": f"{price:.2f}", "currency": "USD"}},
        "includeCatalogProductDetails": False,
    }
    # Reuse the offer from a previous attempt (eBay allows one per item), else make one
    offer_id = offer_id or _existing_offer(env, sku)
    if offer_id:
        _call(env, "PUT", f"/sell/inventory/v1/offer/{offer_id}", json=offer)
    else:
        r = _call(env, "POST", "/sell/inventory/v1/offer", json={
            **offer, "sku": sku, "marketplaceId": EBAY_MARKETPLACE, "format": "FIXED_PRICE",
        })
        offer_id = r.json()["offerId"]

    try:
        r = _call(env, "POST", f"/sell/inventory/v1/offer/{offer_id}/publish")
    except EbayError as e:
        e.offer_id = offer_id  # so a retry reuses it
        raise
    listing_id = r.json()["listingId"]
    return {"offer_id": offer_id, "listing_id": listing_id, "url": listing_url(env, listing_id)}


def _existing_offer(env: str, sku: str) -> str:
    try:
        r = _call(env, "GET", "/sell/inventory/v1/offer", params={"sku": sku, "marketplace_id": EBAY_MARKETPLACE})
    except EbayError:
        return ""  # eBay answers "not found" with an error when there's no offer yet
    offers = r.json().get("offers", [])
    return offers[0]["offerId"] if offers else ""


def end(env: str, offer_id: str) -> None:
    """End (withdraw) a live listing. The item stays in your eBay inventory."""
    if not offer_id:
        raise EbayError("This listing has no eBay offer id, so it can't be ended from here. End it on eBay.")
    _call(env, "POST", f"/sell/inventory/v1/offer/{offer_id}/withdraw")


def listing_url(env: str, listing_id: str) -> str:
    return f"{HOSTS[env]['web']}/itm/{listing_id}"


def orders(env: str, days: int = 30) -> list[dict]:
    """Your eBay orders from the last `days` days (newest first), straight from eBay."""
    since = (_now() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    out, url = [], f"/sell/fulfillment/v1/order?filter=creationdate:%5B{since}..%5D&limit=50"
    while url:
        data = _call(env, "GET", url).json()
        out += data.get("orders", [])
        url = data.get("next", "")
    return out
