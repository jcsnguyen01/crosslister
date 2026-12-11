from fastapi.templating import Jinja2Templates

from ..config import PLATFORM_NAMES, ROOT

templates = Jinja2Templates(directory=ROOT / "app" / "templates")
templates.env.globals["PLATFORM_NAMES"] = PLATFORM_NAMES


def money(v):
    return "" if v is None else f"${v:,.0f}" if float(v).is_integer() else f"${v:,.2f}"


templates.env.filters["money"] = money


STATUS_LABELS = {"to_delist": "take down", "delisted": "taken down"}
templates.env.filters["status"] = lambda s: STATUS_LABELS.get(s, s)


def nav_counts() -> dict:
    """Numbers for the tab bar: listings waiting to be posted or taken down."""
    from ..db import Item, Listing, PendingSale, get_session, select
    from ..platforms.sites import SITES
    with get_session() as s:
        rows = s.exec(select(Listing, Item).join(Item, Item.id == Listing.item_id)).all()
        sales = len(s.exec(select(PendingSale).where(PendingSale.status == "waiting")).all())
    post = sum(1 for l, i in rows if l.platform in SITES and (
        l.status == "to_delist" or (l.status in ("approved", "posting") and i.status == "approved")))
    return {"post": post, "sales": sales}


templates.env.globals["nav_counts"] = nav_counts
