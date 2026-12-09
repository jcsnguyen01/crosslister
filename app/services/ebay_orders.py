"""Phase 6: record eBay sales automatically from eBay's own order list.

Each order line carries the SKU we gave the listing (CL-<item id>), so the sale is matched
to the right item without guessing. Fees come from eBay (totalMarketplaceFee)."""
from datetime import date

from ..config import EBAY_POST_TO
from ..db import get_session
from ..platforms import ebay
from .sales import record_sale


def _amount(x) -> float:
    try:
        return round(float((x or {}).get("value", 0)), 2)
    except (TypeError, ValueError):
        return 0.0


def import_orders(days: int = 30, env: str = EBAY_POST_TO) -> dict:
    if not ebay.is_connected(env):
        return {"ok": False, "why": "eBay isn't connected yet (Settings → eBay)."}
    try:
        found = ebay.orders(env, days)
    except ebay.EbayError as e:
        return {"ok": False, "why": str(e)}
    added, skipped = [], []
    with get_session() as s:
        for o in found:
            if o.get("cancelStatus", {}).get("cancelState") == "CANCELED":
                continue
            lines = o.get("lineItems", [])
            fee_total = _amount(o.get("totalMarketplaceFee"))
            ship = _amount(o.get("pricingSummary", {}).get("deliveryCost"))
            for i, li in enumerate(lines):
                sku = li.get("sku", "")
                item_id = int(sku[3:]) if sku.startswith("CL-") and sku[3:].isdigit() else None
                sale, notes = record_sale(
                    s, platform="ebay", item_id=item_id, title=li.get("title", "")[:200],
                    sold_on=date.fromisoformat(o.get("creationDate", date.today().isoformat())[:10]),
                    price=_amount(li.get("lineItemCost")),
                    shipping_charged=ship if i == 0 else 0.0,
                    fees=fee_total if i == 0 else 0.0,  # eBay gives fees per order: put them on the first line
                    source="ebay", external_id=f"ebay:{o.get('orderId')}:{li.get('lineItemId')}",
                    notes="Shipping label cost: add it once you've bought the label.")
                (added if sale else skipped).append({"title": li.get("title"), "item_id": item_id,
                                                     "price": _amount(li.get("lineItemCost")),
                                                     **({"took_down": notes} if sale else {"why": notes[0]})})
    return {"ok": True, "added": added, "skipped": len(skipped)}
