"""What happens when an item sells (or you take it down): pull it from every other site.

eBay has an API, so its listing is ended right away. Depop, Grailed and Facebook
have none, so their live listings are marked "to_delist" and Claude removes them
from your Chrome when you say "post my listings" / "remove sold listings".
"""
from ..config import EBAY_POST_TO
from ..db import Item, Listing, now
from ..platforms import ebay


def take_down(s, item: Item, listings: dict[str, Listing], sold_on: str = "") -> list[str]:
    """Take the item off every site except `sold_on` (the site it sold on, if any).

    Returns short notes about what happened, for the message on the page."""
    notes = []
    for platform, l in listings.items():
        if platform == sold_on:
            l.status, l.post_note = "sold", ""
        elif l.status in ("draft", "approved"):
            # Never went online: just take it out of the posting queue
            l.status = "delisted"
        elif l.status == "posting":
            # Claude might be posting it right now; to be safe, treat it as live
            l.status, l.post_note = "to_delist", ""
            notes.append(f"{_name(platform)}: queued to be removed (it was being posted)")
        elif l.status == "listed" and platform == "ebay":
            try:
                ebay.end(l.posted_env or EBAY_POST_TO, l.offer_id)
                l.status, l.post_error = "delisted", ""
                notes.append("eBay listing ended")
            except ebay.EbayError as e:
                l.status, l.post_error = "to_delist", str(e)
                notes.append("eBay listing NOT ended, end it on eBay or press End on the item page")
        elif l.status == "listed":
            l.status, l.post_error = "to_delist", ""
            notes.append(f"{_name(platform)}: queued for Claude to remove")
        else:
            continue  # already delisted / sold / to_delist
        l.updated_at = now()
        s.add(l)
    return notes


def _name(platform: str) -> str:
    from ..config import PLATFORM_NAMES
    return PLATFORM_NAMES.get(platform, platform).split(" ")[0]


def record_sale(s, *, platform: str, price: float, sold_on, item_id=None, title: str = "",
                shipping_charged: float = 0.0, fees: float = 0.0, shipping_cost: float = 0.0,
                item_cost: float = 0.0, notes: str = "", source: str = "manual", external_id: str = ""):
    """Add a sale to your records. If it's a Crosslister item, mark it sold and take it down
    everywhere else. Returns (sale, notes). Returns (None, [reason]) if it's already recorded."""
    from ..db import Item, Listing, Sale, select
    if external_id and s.exec(select(Sale).where(Sale.external_id == external_id)).first():
        return None, ["already recorded"]
    notes_out = []
    item = s.get(Item, item_id) if item_id else None
    if item_id and not item:
        return None, [f"no item #{item_id}"]
    if item and item.status == "sold":
        return None, [f"item #{item.id} is already marked sold"]
    sale = Sale(item_id=item.id if item else None, title=title, platform=platform, sold_on=sold_on,
                price=price, shipping_charged=shipping_charged, fees=fees, shipping_cost=shipping_cost,
                item_cost=item_cost, notes=notes, source=source, external_id=external_id)
    s.add(sale)
    if item:
        listings = {l.platform: l for l in s.exec(select(Listing).where(Listing.item_id == item.id)).all()}
        notes_out = take_down(s, item, listings, sold_on=platform)
        item.status = "sold"
        s.add(item)
    s.commit()
    s.refresh(sale)
    return sale, notes_out


def match_candidates(s, platform: str, title: str, price: float = 0.0, limit: int = 5) -> list[dict]:
    """Items for sale that a sale email could be about, best guess first.
    Scored by shared words in the title, whether it's listed on that site, and how close the price is."""
    import re
    from ..config import PLATFORMS
    from ..db import Item, Listing, select
    words = lambda x: {w for w in re.findall(r"[a-z0-9]+", (x or "").lower()) if len(w) > 1}
    want = words(title)
    out = []
    for item in s.exec(select(Item).where(Item.status.in_(["approved", "removed"]))).all():
        ls = {l.platform: l for l in s.exec(select(Listing).where(Listing.item_id == item.id)).all()}
        a = item.analysis
        t = next((ls[p].title for p in PLATFORMS if ls.get(p) and ls[p].title), "") or " ".join(
            x for x in [a.get("brand"), a.get("item_type")] if x)
        have = words(" ".join([t, a.get("brand") or "", a.get("item_type") or "", ls.get(platform).description if ls.get(platform) else ""]))
        overlap = len(want & have) / max(len(want), 1)
        l = ls.get(platform)
        site_price = l.price if l and l.price else 0
        bonus = 0.3 if l and l.status in ("listed", "to_delist") else 0
        if price and site_price:
            bonus += 0.3 * max(0.0, 1 - abs(price - site_price) / max(site_price, 1))
        score = overlap * (1 + bonus)  # being live / same price only counts if the names match
        out.append({"item_id": item.id, "title": t, "status_on_site": l.status if l else "not on this site",
                    "price_on_site": site_price, "score": round(score, 2)})
    return sorted(out, key=lambda r: -r["score"])[:limit]
