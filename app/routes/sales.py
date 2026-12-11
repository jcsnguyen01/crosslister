"""Selling: "Sold it" (records the sale and pulls the item everywhere else),
"Take it down everywhere", and the Sales page with your totals."""
import csv
import io
from datetime import date
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from ..config import PLATFORMS, PLATFORM_NAMES
from ..db import Item, Listing, PendingSale, Sale, get_session, now, select
from ..platforms.sites import SITES
from ..services.sales import record_sale, take_down
from .templating import templates

router = APIRouter()


def _go(item_id: int, msg: str, anchor: str = "sold") -> RedirectResponse:
    return RedirectResponse(f"/items/{item_id}?msg={quote(msg)}#{anchor}", status_code=303)


def _money(v: str) -> float:
    try:
        return round(float(str(v).replace("$", "").replace(",", "").strip() or 0), 2)
    except ValueError:
        return 0.0


def _day(v: str) -> date:
    try:
        return date.fromisoformat(v)
    except ValueError:
        return date.today()


def _item(s, item_id: int):
    item = s.get(Item, item_id)
    if not item:
        raise HTTPException(404, "Item not found")
    listings = {l.platform: l for l in s.exec(select(Listing).where(Listing.item_id == item_id)).all()}
    return item, listings


def _title(item: Item, listings: dict) -> str:
    for p in PLATFORMS:
        if listings.get(p) and listings[p].title:
            return listings[p].title
    a = item.analysis
    return " ".join(x for x in [a.get("brand"), a.get("item_type")] if x) or f"Item #{item.id}"


@router.post("/items/{item_id}/sold")
def sold(
    item_id: int,
    platform: str = Form(...),
    price: str = Form(""),
    shipping_charged: str = Form(""),
    fees: str = Form(""),
    shipping_cost: str = Form(""),
    item_cost: str = Form(""),
    sold_on: str = Form(""),
    notes: str = Form(""),
):
    if platform not in [*PLATFORMS, "other"]:
        raise HTTPException(400, "Unknown platform")
    with get_session() as s:
        sale, done = record_sale(s, item_id=item_id, platform=platform, sold_on=_day(sold_on), price=_money(price),
                                 shipping_charged=_money(shipping_charged), fees=_money(fees),
                                 shipping_cost=_money(shipping_cost), item_cost=_money(item_cost), notes=notes.strip())
    if not sale:
        return _go(item_id, "Already marked as sold")
    return _go(item_id, "Sold! Recorded in your sales." + (" " + "; ".join(done) + "." if done else ""))


@router.post("/items/{item_id}/take-down")
def take_down_everywhere(item_id: int):
    """Not selling it any more (kept it, lost it...): pull it from every site, no sale recorded."""
    with get_session() as s:
        item, listings = _item(s, item_id)
        done = take_down(s, item, listings)
        item.status = "removed"
        s.add(item)
        s.commit()
    return _go(item_id, "Taken down." + (" " + "; ".join(done) + "." if done else ""))


@router.post("/items/{item_id}/back-on-sale")
def back_on_sale(item_id: int):
    """After "Take it down", make the item sellable again. Listings stay down until you relist each."""
    with get_session() as s:
        item, _ = _item(s, item_id)
        if item.status == "removed":
            item.status = "approved"
            s.add(item)
            s.commit()
    return _go(item_id, "Back on sale. Relist it on each site from the Post section.", "post")


@router.post("/items/{item_id}/sale")
def edit_sale(
    item_id: int,
    price: str = Form(""),
    shipping_charged: str = Form(""),
    fees: str = Form(""),
    shipping_cost: str = Form(""),
    item_cost: str = Form(""),
    sold_on: str = Form(""),
    notes: str = Form(""),
):
    """Fix the numbers later (fees and shipping are often only known after the sale)."""
    with get_session() as s:
        sale = s.exec(select(Sale).where(Sale.item_id == item_id)).first()
        if not sale:
            return _go(item_id, "No sale recorded for this item")
        sale.price, sale.shipping_charged, sale.fees = _money(price), _money(shipping_charged), _money(fees)
        sale.shipping_cost, sale.item_cost = _money(shipping_cost), _money(item_cost)
        sale.sold_on, sale.notes = _day(sold_on), notes.strip()
        s.add(sale)
        s.commit()
    return _go(item_id, "Sale updated")


@router.post("/items/{item_id}/sale/undo")
def undo_sale(item_id: int):
    """Tapped Sold by mistake, or the buyer cancelled. The other sites stay taken down."""
    with get_session() as s:
        item, listings = _item(s, item_id)
        sale = s.exec(select(Sale).where(Sale.item_id == item_id)).first()
        if sale:
            l = listings.get(sale.platform)
            if l and l.status == "sold":
                l.status = "listed"
                s.add(l)
            s.delete(sale)
        item.status = "approved"
        s.add(item)
        s.commit()
    return _go(item_id, "Sale removed and the item is for sale again. Sites it was taken down from stay down: relist them from the Post section.", "post")


# ------------------------------------------------ Depop / Grailed / Facebook removal

@router.post("/items/{item_id}/listing/{site}/removed")
def mark_removed(item_id: int, site: str, next: str = Form("")):
    """The listing was deleted on the site (by Claude or by you), or ended on eBay by you."""
    if site not in SITES and site != "ebay":
        raise HTTPException(404)
    with get_session() as s:
        _, listings = _item(s, item_id)
        l = listings.get(site)
        if l and l.status in ("to_delist", "listed"):
            l.status, l.post_error, l.updated_at = "delisted", "", now()
            s.add(l)
            s.commit()
    if next == "/post":
        return RedirectResponse(f"/post?msg={quote('Marked as removed')}", status_code=303)
    return _go(item_id, f"{PLATFORM_NAMES[site].split(' ')[0]} listing marked as removed", "post")


@router.post("/items/{item_id}/listing/{site}/relist")
def relist(item_id: int, site: str):
    """Put a taken-down listing back in the posting queue."""
    if site not in SITES:
        raise HTTPException(404)
    with get_session() as s:
        item, listings = _item(s, item_id)
        l = listings.get(site)
        if item.status != "approved":
            return _go(item_id, "Couldn't relist: the item isn't for sale (put it back on sale first)", "post")
        if l and l.status == "delisted":
            l.status, l.url, l.updated_at = "approved", "", now()
            s.add(l)
            s.commit()
    return _go(item_id, f"Back in the {SITES[site]['name']} posting queue", "post")


# ------------------------------------------------------------------ Sales page

def _sales_rows(s) -> list[dict]:
    rows = []
    for sale in s.exec(select(Sale).order_by(Sale.sold_on.desc(), Sale.id.desc())).all():
        if sale.item_id and s.get(Item, sale.item_id):
            item, listings = _item(s, sale.item_id)
            rows.append({"sale": sale, "item": item, "title": sale.title or _title(item, listings)})
        else:
            rows.append({"sale": sale, "item": None, "title": sale.title or "Sale"})
    return rows


def _totals(sales: list[Sale]) -> dict:
    return {
        "count": len(sales),
        "revenue": round(sum(x.price + x.shipping_charged for x in sales), 2),
        "fees": round(sum(x.fees for x in sales), 2),
        "shipping": round(sum(x.shipping_cost for x in sales), 2),
        "cost": round(sum(x.item_cost for x in sales), 2),
        "profit": round(sum(x.profit for x in sales), 2),
    }


@router.get("/sales/{sale_id:int}")
def sale_page(request: Request, sale_id: int, msg: str = ""):
    """Edit any sale, including ones that aren't linked to an item (imported past sales)."""
    with get_session() as s:
        sale = s.get(Sale, sale_id)
        if not sale:
            raise HTTPException(404, "Sale not found")
        if sale.item_id and s.get(Item, sale.item_id):
            return RedirectResponse(f"/items/{sale.item_id}#sold", status_code=303)
    return templates.TemplateResponse(request, "sale_edit.html", {
        "sale": sale, "names": {**PLATFORM_NAMES, "other": "Other"}, "msg": msg})


@router.post("/sales/{sale_id:int}")
def sale_save(
    sale_id: int,
    title: str = Form(""),
    price: str = Form(""),
    shipping_charged: str = Form(""),
    fees: str = Form(""),
    shipping_cost: str = Form(""),
    item_cost: str = Form(""),
    sold_on: str = Form(""),
    notes: str = Form(""),
):
    with get_session() as s:
        sale = s.get(Sale, sale_id)
        if not sale:
            raise HTTPException(404, "Sale not found")
        sale.title = title.strip()[:200] or sale.title
        sale.price, sale.shipping_charged, sale.fees = _money(price), _money(shipping_charged), _money(fees)
        sale.shipping_cost, sale.item_cost = _money(shipping_cost), _money(item_cost)
        sale.sold_on, sale.notes = _day(sold_on), notes.strip()
        s.add(sale)
        s.commit()
    return RedirectResponse(f"/sales?msg={quote('Sale updated')}", status_code=303)


@router.post("/sales/{sale_id:int}/delete")
def sale_delete(sale_id: int):
    """Remove a sale that isn't linked to an item (e.g. imported by mistake)."""
    with get_session() as s:
        sale = s.get(Sale, sale_id)
        if sale and not sale.item_id:
            s.delete(sale)
            s.commit()
    return RedirectResponse(f"/sales?msg={quote('Sale removed')}", status_code=303)


@router.post("/sales/import-ebay")
def import_ebay():
    """The "Check eBay for sales" button: records eBay orders from the last 30 days."""
    from ..services.ebay_orders import import_orders
    r = import_orders(days=30)
    if not r["ok"]:
        msg = "Couldn't check eBay: " + r["why"]
    elif r["added"]:
        msg = f"Added {len(r['added'])} eBay sale{'s' if len(r['added']) != 1 else ''}: " + ", ".join(a["title"] or "?" for a in r["added"])
    else:
        msg = "No new eBay sales in the last 30 days."
    return RedirectResponse(f"/sales?msg={quote(msg)}", status_code=303)


def _waiting(s) -> list[dict]:
    """Sales the daily check found, waiting for your OK, with the item each one would mark sold."""
    out = []
    for p in s.exec(select(PendingSale).where(PendingSale.status == "waiting").order_by(PendingSale.sold_on.desc())).all():
        item = s.get(Item, p.item_id) if p.item_id else None
        title = ""
        if item:
            _, listings = _item(s, item.id)
            title = _title(item, listings)
            live = [PLATFORM_NAMES.get(k, k) for k, l in listings.items()
                    if k != p.platform and l.status in ("listed", "posting", "to_delist")]
        out.append({"p": p, "item": item, "item_title": title, "takes_down": live if item else []})
    return out


def _unsold_items(s) -> list[tuple[int, str]]:
    rows = []
    for item in s.exec(select(Item).where(Item.status.not_in(["sold", "removed"])).order_by(Item.id.desc())).all():
        _, listings = _item(s, item.id)
        rows.append((item.id, _title(item, listings)))
    return rows


@router.post("/sales/waiting/{wid}/approve")
def approve_waiting(wid: int, price: str = Form(""), fees: str = Form(""), item_id: str = Form("")):
    """You pressed Approve: record the sale (marks the item sold and queues take-downs)."""
    with get_session() as s:
        p = s.get(PendingSale, wid)
        if not p or p.status != "waiting":
            return RedirectResponse("/sales?msg=" + quote("That sale was already handled."), status_code=303)
        iid = int(item_id) if item_id.isdigit() else None
        sale, notes = record_sale(
            s, platform=p.platform, sold_on=p.sold_on, item_id=iid, title=p.title,
            price=_money(price) if price.strip() else p.price, shipping_charged=p.shipping_charged,
            fees=_money(fees) if fees.strip() else p.fees, shipping_cost=p.shipping_cost, item_cost=0,
            notes=p.notes, source="email", external_id=p.external_id)
        if not sale:
            msg = "Couldn't record it: " + notes[0]
        else:
            p.status = "approved"
            s.add(p)
            s.commit()
            msg = f"Recorded: {p.title or 'sale'} (${sale.price:,.2f})."
            if notes:
                msg += " " + "; ".join(notes) + "."
    return RedirectResponse("/sales?msg=" + quote(msg), status_code=303)


@router.post("/sales/waiting/{wid}/dismiss")
def dismiss_waiting(wid: int):
    """Not a real sale (or already handled): hide it. It won't be found again."""
    with get_session() as s:
        p = s.get(PendingSale, wid)
        if p and p.status == "waiting":
            p.status = "dismissed"
            s.add(p)
            s.commit()
    return RedirectResponse("/sales?msg=" + quote("Dismissed. Nothing was recorded."), status_code=303)


@router.get("/sales")
def sales_page(request: Request, year: Optional[int] = None, msg: str = ""):
    with get_session() as s:
        rows = _sales_rows(s)
        waiting = _waiting(s)
        items = _unsold_items(s) if waiting else []
    years = sorted({r["sale"].sold_on.year for r in rows}, reverse=True)
    if year:
        rows = [r for r in rows if r["sale"].sold_on.year == year]
    sales = [r["sale"] for r in rows]
    today = date.today()
    month = [x for x in sales if (x.sold_on.year, x.sold_on.month) == (today.year, today.month)]
    by_platform = {p: _totals([x for x in sales if x.platform == p]) for p in [*PLATFORMS, "other"]}
    return templates.TemplateResponse(request, "sales.html", {
        "rows": rows, "total": _totals(sales), "month": _totals(month), "by_platform": by_platform,
        "years": years, "year": year, "names": {**PLATFORM_NAMES, "other": "Other"}, "msg": msg,
        "waiting": waiting, "items": items,
    })


@router.get("/sales.csv")
def sales_csv():
    """Your sales as a spreadsheet file (opens in Numbers, Excel or Google Sheets)."""
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Date", "Item", "Platform", "Price", "Shipping charged", "Fees", "Shipping paid",
                "Item cost", "Profit", "Notes", "Order / source", "Item page"])
    with get_session() as s:
        for r in _sales_rows(s):
            x = r["sale"]
            w.writerow([x.sold_on.isoformat(), r["title"], PLATFORM_NAMES.get(x.platform, "Other"), x.price,
                        x.shipping_charged, x.fees, x.shipping_cost, x.item_cost, x.profit, x.notes,
                        " ".join(v for v in [x.source, x.external_id] if v),
                        f"http://localhost:8000/items/{x.item_id}" if x.item_id else ""])
    return Response(out.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="crosslister-sales.csv"'})
