"""The posting queue, as a command Claude runs while posting for you.

    uv run python -m app.queue list [site]        approved listings waiting to be posted (JSON)
    uv run python -m app.queue start <listing_id>  mark one as "posting" (shows in the app)
    uv run python -m app.queue posted <listing_id> <url>
    uv run python -m app.queue failed <listing_id> "<what went wrong>"

Taking down listings for items that sold elsewhere (or that you took down):
    uv run python -m app.queue delists [site]      live listings that must be removed (JSON)
    uv run python -m app.queue removed <listing_id>
    uv run python -m app.queue remove-failed <listing_id> "<what went wrong>"

"list" also makes posting-size copies of the photos (max 1600 px, so several fit in
one upload) in data/posting/, and gives their full paths, main photo first.
"""
import json
import shutil
import sys
import time
from pathlib import Path

from PIL import Image

from .config import SHIP_FROM, DATA_DIR
from .db import Item, Listing, Photo, get_session, init_db, now, select
from .platforms.sites import SITES
from .services.pipeline import photo_paths_for_posting

POSTING_DIR = DATA_DIR / "posting"
POSTING_DIR.mkdir(parents=True, exist_ok=True)
POST_MAX_SIDE = 1600


def _export_photos(item_id: int, site: str, paths: list) -> list[str]:
    out_dir = POSTING_DIR / str(item_id) / site
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    out = []
    for i, src in enumerate(paths, start=1):
        with Image.open(src) as im:
            im = im.convert("RGB")
            im.thumbnail((POST_MAX_SIDE, POST_MAX_SIDE))
            dest = out_dir / f"{i:02d}.jpg"
            im.save(dest, "JPEG", quality=88)
        out.append(str(dest.resolve()))
    return out


def waiting(site: str = "") -> list[dict]:
    rows = []
    with get_session() as s:
        q = (select(Listing, Item).join(Item, Item.id == Listing.item_id)
             .where(Listing.status.in_(["approved", "posting"]), Item.status == "approved")
             .order_by(Item.id))
        for l, item in s.exec(q).all():
            if l.platform not in SITES or (site and l.platform != site):
                continue
            info = SITES[l.platform]
            a = item.analysis
            ps = s.exec(select(Photo).where(Photo.item_id == item.id).order_by(Photo.position)).all()
            photos = [p for p in photo_paths_for_posting(item, ps) if p.exists()][: info["max_photos"]]
            desc = l.description.strip()
            tags = [h for h in l.hashtags.split() if h]
            if info["hashtags_in_description"] and tags:
                desc += "\n\n" + " ".join("#" + t for t in tags[:5])
            price = l.price or 0
            exported = _export_photos(item.id, l.platform, photos)
            rows.append({
                "listing_id": l.id,
                "item_id": item.id,
                "site": l.platform,
                "site_name": info["name"],
                "sell_url": info["sell_url"],
                "status": l.status,
                "title": l.title,
                "description": desc,
                "price": f"{price:.0f}" if info["whole_dollars"] else f"{price:.2f}",
                "brand": a.get("brand") or "",
                "item_type": a.get("item_type") or "",
                "category": a.get("category") or "",
                "department": a.get("department") or "",
                "size": a.get("size") or "",
                "color": a.get("color") or "",
                "material": a.get("material") or "",
                "condition": info["conditions"].get(a.get("condition") or "", a.get("condition") or ""),
                "measurements": a.get("measurements") or [],
                "flaws": a.get("flaws") or [],
                "ship_from": SHIP_FROM,  # city/state for "ships from" / meet-up location
                "tags": tags,  # Facebook's "product tags" box (Depop's are already in the description)
                "photos": exported,
                "photo_urls": [f"/posting-photos/{item.id}/{l.platform}/{Path(x).name}?v={int(time.time())}" for x in exported],
                "item_page": f"http://localhost:8000/items/{item.id}",
            })
    return rows


def to_remove(site: str = "") -> list[dict]:
    """Live listings on Depop/Grailed/Facebook that have to come down (sold elsewhere)."""
    rows = []
    with get_session() as s:
        q = (select(Listing, Item).join(Item, Item.id == Listing.item_id)
             .where(Listing.status == "to_delist").order_by(Listing.updated_at))
        for l, item in s.exec(q).all():
            if l.platform not in SITES or (site and l.platform != site):
                continue
            a = item.analysis
            rows.append({
                "listing_id": l.id,
                "item_id": item.id,
                "site": l.platform,
                "site_name": SITES[l.platform]["name"],
                "url": l.url,  # may be empty if it was marked posted without a link
                "title": l.title or " ".join(x for x in [a.get("brand"), a.get("item_type")] if x),
                "price": l.price,
                "why": "sold on another site" if item.status == "sold" else "taken down by you",
                "last_error": l.post_error,
                "my_listings_url": SITES[l.platform]["my_listings_url"],
                "item_page": f"http://localhost:8000/items/{item.id}",
            })
    return rows


def _set(listing_id: int, **fields) -> None:
    with get_session() as s:
        l = s.get(Listing, listing_id)
        if not l:
            sys.exit(f"No listing {listing_id}")
        for k, v in fields.items():
            setattr(l, k, v)
        l.updated_at = now()
        s.add(l)
        s.commit()


def main(argv: list[str]) -> None:
    init_db()
    cmd = argv[0] if argv else "list"
    if cmd == "list":
        print(json.dumps(waiting(argv[1] if len(argv) > 1 else ""), indent=1))
    elif cmd == "start":
        _set(int(argv[1]), status="posting", post_error="", post_note="Claude is posting this now")
    elif cmd == "posted":
        _set(int(argv[1]), status="listed", url=argv[2] if len(argv) > 2 else "", post_error="", post_note="")
    elif cmd == "failed":
        _set(int(argv[1]), status="approved", post_note="", post_error=" ".join(argv[2:]) or "Not posted")
    elif cmd == "delists":
        print(json.dumps(to_remove(argv[1] if len(argv) > 1 else ""), indent=1))
    elif cmd == "removed":
        _set(int(argv[1]), status="delisted", post_error="")
    elif cmd == "remove-failed":
        _set(int(argv[1]), post_error=" ".join(argv[2:]) or "Not removed")
    else:
        sys.exit(__doc__)
    if cmd not in ("list", "delists"):
        print("ok")


if __name__ == "__main__":
    main(sys.argv[1:])
