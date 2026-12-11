"""Command line for bringing sales in automatically. Claude runs these while reading your
sale emails ("check my sales"); eBay's order list is read directly.

  uv run python -m app.sales_import known                 ids of sales already recorded (skip these)
  uv run python -m app.sales_import match <site> <price> "<title from the email>"
                                                          Crosslister items it could be, best first
  uv run python -m app.sales_import add '<json>'          record one sale (see below)
  uv run python -m app.sales_import stage '<json>'        same JSON, but put it on the Sales page
                                                          "waiting for your OK" (for the daily check)
  uv run python -m app.sales_import waiting               sales waiting for your OK
  uv run python -m app.sales_import ebay [days]           pull sales from eBay (needs eBay connected)

add JSON: {"platform": "depop", "external_id": "gmail:<message id>", "sold_on": "2026-01-04",
           "price": 80, "shipping_charged": 0, "fees": 11.30, "shipping_cost": 0,
           "title": "Beams distressed sweater", "item_id": 3 or null, "notes": "..."}
Never put buyer names or addresses in it.
"""
import json
import sys
from datetime import date

from .config import PLATFORMS
from .db import PendingSale, Sale, get_session, init_db, select
from .services.sales import match_candidates, record_sale


def _num(v) -> float:
    try:
        return round(float(str(v or 0).replace("$", "").replace(",", "")), 2)
    except ValueError:
        return 0.0


def add(data: dict) -> dict:
    platform = data.get("platform", "other")
    if platform not in [*PLATFORMS, "other"]:
        platform = "other"
    try:
        sold_on = date.fromisoformat(str(data.get("sold_on", ""))[:10])
    except ValueError:
        sold_on = date.today()
    with get_session() as s:
        sale, notes = record_sale(
            s, platform=platform, sold_on=sold_on, item_id=data.get("item_id") or None,
            title=str(data.get("title", ""))[:200], price=_num(data.get("price")),
            shipping_charged=_num(data.get("shipping_charged")), fees=_num(data.get("fees")),
            shipping_cost=_num(data.get("shipping_cost")), item_cost=_num(data.get("item_cost")),
            notes=str(data.get("notes", ""))[:500], source=data.get("source", "email"),
            external_id=str(data.get("external_id", "")))
        if not sale:
            return {"ok": False, "why": notes[0]}
        return {"ok": True, "sale_id": sale.id, "profit": sale.profit, "took_down": notes}


def stage(data: dict) -> dict:
    """Put a sale on the Sales page for the user to approve. Records nothing yet."""
    ext = str(data.get("external_id", ""))
    platform = data.get("platform", "other")
    if platform not in [*PLATFORMS, "other"]:
        platform = "other"
    try:
        sold_on = date.fromisoformat(str(data.get("sold_on", ""))[:10])
    except ValueError:
        sold_on = date.today()
    with get_session() as s:
        if ext and (s.exec(select(Sale).where(Sale.external_id == ext)).first()
                    or s.exec(select(PendingSale).where(PendingSale.external_id == ext)).first()):
            return {"ok": False, "why": "already recorded or already waiting"}
        p = PendingSale(platform=platform, external_id=ext, sold_on=sold_on,
                        price=_num(data.get("price")), shipping_charged=_num(data.get("shipping_charged")),
                        fees=_num(data.get("fees")), shipping_cost=_num(data.get("shipping_cost")),
                        title=str(data.get("title", ""))[:200], item_id=data.get("item_id") or None,
                        notes=str(data.get("notes", ""))[:500])
        s.add(p)
        s.commit()
        return {"ok": True, "waiting_id": p.id}


def main(argv: list[str]) -> None:
    init_db()
    cmd = argv[0] if argv else ""
    if cmd == "known":
        with get_session() as s:
            ids = [x.external_id for x in s.exec(select(Sale)).all() if x.external_id]
            ids += [x.external_id for x in s.exec(select(PendingSale)).all() if x.external_id]
            print(json.dumps(sorted(set(ids))))
    elif cmd == "match" and len(argv) >= 4:
        with get_session() as s:
            print(json.dumps(match_candidates(s, argv[1], argv[3], _num(argv[2])), indent=2))
    elif cmd == "add" and len(argv) >= 2:
        print(json.dumps(add(json.loads(argv[1]))))
    elif cmd == "stage" and len(argv) >= 2:
        print(json.dumps(stage(json.loads(argv[1]))))
    elif cmd == "waiting":
        with get_session() as s:
            print(json.dumps([{"id": p.id, "platform": p.platform, "title": p.title, "price": p.price,
                               "sold_on": p.sold_on.isoformat(), "item_id": p.item_id}
                              for p in s.exec(select(PendingSale).where(PendingSale.status == "waiting")).all()], indent=2))
    elif cmd == "ebay":
        from .services.ebay_orders import import_orders
        print(json.dumps(import_orders(days=int(argv[1]) if len(argv) > 1 else 30), indent=2))
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
