"""Buttons for sites Claude posts to for you (Depop, Grailed, Facebook): mark posted, reset."""
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from ..db import Item, Listing, get_session, now, select
from ..platforms.sites import SITES
from ..queue import to_remove, waiting
from .templating import templates

router = APIRouter()


def _listing(s, item_id: int, site: str) -> Listing:
    if site not in SITES:
        raise HTTPException(404, "Unknown site")
    l = s.exec(select(Listing).where(Listing.item_id == item_id, Listing.platform == site)).first()
    if not l:
        raise HTTPException(404)
    return l


def _back(item_id: int, msg: str, next: str = "") -> RedirectResponse:
    if next == "/post":  # came from the posting page
        return RedirectResponse(f"/post?msg={quote(msg)}", status_code=303)
    return RedirectResponse(f"/items/{item_id}?msg={quote(msg)}#post", status_code=303)


@router.get("/post")
def post_page(request: Request, site: str = "", msg: str = ""):
    """Everything waiting to be posted (or taken down) on Depop/Grailed/Facebook, laid out for a person or an AI browser."""
    return templates.TemplateResponse(request, "post.html", {
        "rows": waiting(site if site in SITES else ""), "sites": SITES, "site": site, "msg": msg,
        "removals": to_remove(site if site in SITES else ""),
    })


@router.post("/items/{item_id}/listing/{site}/mark-posted")
def mark_posted(item_id: int, site: str, url: str = Form(""), next: str = Form("")):
    """If you posted it yourself, record it here."""
    with get_session() as s:
        l = _listing(s, item_id, site)
        l.status, l.url, l.post_note, l.post_error, l.updated_at = "listed", url.strip(), "", "", now()
        s.add(l)
        s.commit()
    return _back(item_id, "Marked as posted", next)


@router.post("/items/{item_id}/listing/{site}/reset")
def reset(item_id: int, site: str):
    """Put a listing stuck on 'posting' back in the queue."""
    with get_session() as s:
        l = _listing(s, item_id, site)
        if l.status == "posting":
            l.status, l.post_note = "approved", ""
            s.add(l)
            s.commit()
    return _back(item_id, "Back in the posting queue")


@router.get("/items/{item_id}/status.json")
def status(item_id: int):
    """Small status summary the item page checks every few seconds while Claude posts."""
    with get_session() as s:
        if not s.get(Item, item_id):
            raise HTTPException(404)
        ls = s.exec(select(Listing).where(Listing.item_id == item_id)).all()
        return JSONResponse({l.platform: f"{l.status}|{l.post_note}|{l.post_error}" for l in ls})
