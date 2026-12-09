"""Pages for items: dashboard, upload, review/edit, approve."""
import json
import shutil
import secrets
from datetime import date
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse, Response

from ..config import EBAY_POST_TO, PHOTOS_DIR, PLATFORMS
from ..db import Item, Listing, Photo, Sale, get_session, now, select
from ..platforms import ebay
from ..platforms.sites import SITES as CLAUDE_SITES
from ..services import photos as photo_svc
from ..services.pipeline import new_listing, photo_paths_for_posting, process_item, run_cutout
from .templating import templates

router = APIRouter()

EBAY_TITLE_MAX = 80


def _main_photo_url(item: Item, ps: list[Photo]) -> Optional[str]:
    main = next((p for p in ps if p.is_main), ps[0] if ps else None)
    if not main:
        return None
    if item.use_cutout and main.cutout_filename:
        return f"/media/{main.cutout_filename}?v={main.version}"
    return f"/media/{main.filename}?v={main.version}"


def _go(item_id: int, msg: str) -> RedirectResponse:
    """Back to the item page with a message (made safe to put in a web address)."""
    return RedirectResponse(f"/items/{item_id}?msg={quote(msg)}", status_code=303)


def _load(s, item_id: int):
    item = s.get(Item, item_id)
    if not item:
        raise HTTPException(404, "Item not found")
    ps = s.exec(select(Photo).where(Photo.item_id == item_id).order_by(Photo.position)).all()
    ls = s.exec(select(Listing).where(Listing.item_id == item_id)).all()
    listings = {l.platform: l for l in ls}
    return item, ps, listings


FILTERS = {
    "all": ("All", None),
    "drafts": ("Drafts", {"processing", "review", "error"}),
    "active": ("For sale", {"approved"}),
    "sold": ("Sold", {"sold"}),
    "removed": ("Taken down", {"removed"}),
}


@router.get("/")
def dashboard(request: Request, msg: str = "", f: str = "all"):
    f = f if f in FILTERS else "all"
    rows = []
    with get_session() as s:
        for item in s.exec(select(Item).order_by(Item.created_at.desc())).all():
            item, ps, listings = _load(s, item.id)
            a = item.analysis
            title = next((listings[p].title for p in PLATFORMS if listings.get(p) and listings[p].title), "") or " ".join(
                x for x in [a.get("brand"), a.get("item_type")] if x
            )
            live = [l for l in listings.values() if l.status == "listed"]
            rows.append({
                "item": item,
                "thumb": _main_photo_url(item, ps),
                "title": title or ("Processing…" if item.status == "processing" else "Untitled"),
                "listings": listings,
                "price": max((l.price or 0 for l in listings.values()), default=0) or item.price_suggested,
                "live": len(live),
                # words the search box matches against
                "search": " ".join(str(x) for x in [title, a.get("brand"), a.get("item_type"), a.get("size"),
                                                    a.get("color"), item.notes, f"#{item.id}"] if x).lower(),
            })
        sales = s.exec(select(Sale)).all()
    waiting = {site: sum(1 for r in rows if r["item"].status == "approved"
                         and r["listings"].get(site) and r["listings"][site].status in ("approved", "posting"))
               for site in CLAUDE_SITES}
    to_remove = sum(1 for r in rows for p, l in r["listings"].items() if l.status == "to_delist")
    today = date.today()
    month = [x for x in sales if (x.sold_on.year, x.sold_on.month) == (today.year, today.month)]
    for_sale = [r for r in rows if r["item"].status == "approved"]
    stats = {
        "for_sale": len(for_sale),
        "live": sum(1 for r in for_sale if r["live"]),
        "value": sum(r["price"] or 0 for r in for_sale),
        "sold_month": len(month),
        "profit_month": round(sum(x.profit for x in month), 2),
        "drafts": sum(1 for r in rows if r["item"].status in FILTERS["drafts"][1]),
    }
    counts = {k: (len(rows) if v[1] is None else sum(1 for r in rows if r["item"].status in v[1]))
              for k, v in FILTERS.items()}
    shown = rows if FILTERS[f][1] is None else [r for r in rows if r["item"].status in FILTERS[f][1]]
    return templates.TemplateResponse(request, "dashboard.html", {
        "rows": shown, "total": len(rows), "platforms": PLATFORMS, "msg": msg, "waiting": waiting,
        "to_remove": to_remove, "stats": stats, "filters": FILTERS, "counts": counts, "f": f,
    })


@router.get("/new")
def new_item_page(request: Request):
    return templates.TemplateResponse(request, "new.html", {"platforms": PLATFORMS})


def _clean_platforms(chosen: list[str]) -> list[str]:
    """Keep only real platform names, in the standard order."""
    return [p for p in PLATFORMS if p in chosen]


@router.post("/items")
async def create_item(
    background: BackgroundTasks,
    photos: list[UploadFile] = File(...),
    main_index: int = Form(0),
    notes: str = Form(""),
    platforms: list[str] = Form([]),
):
    photos = [p for p in photos if p.filename]
    if not photos:
        raise HTTPException(400, "Add at least one photo")
    chosen = _clean_platforms(platforms)
    if not chosen:
        raise HTTPException(400, "Tick at least one site to sell on")
    main_index = min(max(main_index, 0), len(photos) - 1)

    with get_session() as s:
        item = Item(notes=notes, platforms=",".join(chosen), stage="Saving photos…")
        s.add(item)
        s.commit()
        s.refresh(item)
        for i, up in enumerate(photos):
            rel = f"{item.id}/{i + 1}.jpg"
            try:
                photo_svc.save_upload(await up.read(), PHOTOS_DIR / rel)
            except Exception:
                raise HTTPException(400, f"Couldn't read {up.filename} as an image")
            s.add(Photo(item_id=item.id, filename=rel, position=i, is_main=(i == main_index)))
        s.commit()
        item_id = item.id

    # Runs after the response is sent, so your phone isn't stuck waiting.
    background.add_task(process_item, item_id)
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@router.get("/items/{item_id}")
def item_page(request: Request, item_id: int, msg: str = ""):
    with get_session() as s:
        item, ps, listings = _load(s, item_id)
        main = next((p for p in ps if p.is_main), None)
        return templates.TemplateResponse(request, "item.html", {
            "item": item,
            "a": item.analysis,
            "photos": ps,
            "main": main,
            "listings": listings,
            "platforms": PLATFORMS,
            "ebay_max": EBAY_TITLE_MAX,
            "ebay_env": EBAY_POST_TO,
            "claude_sites": list(CLAUDE_SITES),
            "ebay_missing": ebay.ready_to_post(EBAY_POST_TO) if "ebay" in listings else [],
            "msg": msg,
            "sale": s.exec(select(Sale).where(Sale.item_id == item_id)).first(),
            "today": date.today().isoformat(),
            # Preselect the first site it's live on in the "Sold on" menu
            "sold_default": next((p for p in PLATFORMS if listings.get(p) and listings[p].status == "listed"), ""),
            "thumb": _main_photo_url(item, ps),
            "title": next((listings[p].title for p in PLATFORMS if listings.get(p) and listings[p].title), "")
                     or " ".join(x for x in [item.analysis.get("brand"), item.analysis.get("item_type")] if x) or "Untitled",
            "price": max((l.price or 0 for l in listings.values()), default=0) or item.price_suggested,
            "sold_price": next(("%.2f" % listings[p].price for p in PLATFORMS if listings.get(p) and listings[p].price), ""),
        })


@router.post("/items/{item_id}/main-photo")
def choose_main_photo(item_id: int, choice: str = Form(...)):
    """Use the white-background cutout, or reject it and use the original."""
    with get_session() as s:
        item = s.get(Item, item_id)
        item.use_cutout = choice == "cutout"
        s.add(item)
        s.commit()
    return RedirectResponse(f"/items/{item_id}#photos", status_code=303)


MAX_PHOTOS = 12  # Facebook allows 10, Grailed 8, Depop 4: extra photos are simply skipped per site


def _renumber(s, item_id: int) -> list[Photo]:
    """Close gaps after a delete so positions run 0, 1, 2..."""
    ps = s.exec(select(Photo).where(Photo.item_id == item_id).order_by(Photo.position, Photo.id)).all()
    for i, p in enumerate(ps):
        if p.position != i:
            p.position = i
            s.add(p)
    return ps


def _redo_cutout(item_id: int) -> None:
    """Make the white-background version of the (new) main photo, then clear the status line."""
    try:
        run_cutout(item_id)
    finally:
        with get_session() as s:
            item = s.get(Item, item_id)
            if item and item.status != "processing":
                item.stage = ""
                s.add(item)
                s.commit()


def _remove_files(p: Photo) -> None:
    for name in [p.filename, p.cutout_filename]:
        if not name:
            continue
        path = PHOTOS_DIR / name
        for f in [path, path.with_name(path.stem + "_pristine.jpg")]:
            f.unlink(missing_ok=True)


@router.post("/items/{item_id}/photos/add")
async def add_photos(background: BackgroundTasks, item_id: int, photos: list[UploadFile] = File(...)):
    """Add more photos to an item that already exists. They go at the end."""
    photos = [p for p in photos if p.filename]
    with get_session() as s:
        item = s.get(Item, item_id)
        if not item:
            raise HTTPException(404, "Item not found")
        ps = _renumber(s, item_id)
        room = MAX_PHOTOS - len(ps)
        if not photos:
            return RedirectResponse(f"/items/{item_id}?msg=Pick+at+least+one+photo#photos", status_code=303)
        if room <= 0:
            return RedirectResponse(f"/items/{item_id}?msg=This+item+already+has+{MAX_PHOTOS}+photos.+Delete+one+first.#photos", status_code=303)
        added, need_main = 0, not any(p.is_main for p in ps)
        for up in photos[:room]:
            rel = f"{item_id}/{secrets.token_hex(4)}.jpg"  # new name, so no clash with old or deleted photos
            try:
                photo_svc.save_upload(await up.read(), PHOTOS_DIR / rel)
            except Exception:
                raise HTTPException(400, f"Couldn't read {up.filename} as an image")
            s.add(Photo(item_id=item_id, filename=rel, position=len(ps) + added, is_main=need_main and added == 0))
            added += 1
        s.commit()
    if need_main:
        background.add_task(_redo_cutout, item_id)
    skipped = len(photos) - added
    msg = f"Added {added} photo{'s' if added != 1 else ''}" + (f" ({skipped} skipped: {MAX_PHOTOS} max)" if skipped else "")
    return RedirectResponse(f"/items/{item_id}?msg={msg.replace(' ', '+')}#photos", status_code=303)


@router.post("/items/{item_id}/photos/{photo_id}/delete")
def delete_photo(background: BackgroundTasks, item_id: int, photo_id: int):
    """Delete one photo. If it was the main photo, the next one becomes main."""
    with get_session() as s:
        p = _load_photo(s, item_id, photo_id)
        ps = s.exec(select(Photo).where(Photo.item_id == item_id)).all()
        if len(ps) <= 1:
            return RedirectResponse(f"/items/{item_id}/photos/{photo_id}?msg=An+item+needs+at+least+one+photo.+Add+another+first.", status_code=303)
        was_main = p.is_main
        _remove_files(p)
        s.delete(p)
        s.flush()
        rest = _renumber(s, item_id)
        if was_main:
            rest[0].is_main = True
            s.add(rest[0])
        s.commit()
    if was_main:
        background.add_task(_redo_cutout, item_id)  # new main photo gets its own white background
    return RedirectResponse(f"/items/{item_id}?msg=Photo+deleted#photos", status_code=303)


@router.post("/items/{item_id}/photos/{photo_id}/make-main")
def make_main_photo(background: BackgroundTasks, item_id: int, photo_id: int):
    """Make this the first photo buyers see (it also gets the white-background version)."""
    with get_session() as s:
        p = _load_photo(s, item_id, photo_id)
        if not p.is_main:
            for other in s.exec(select(Photo).where(Photo.item_id == item_id)).all():
                if other.is_main:
                    other.is_main = False
                    if other.cutout_filename:  # the old main's cutout isn't used any more
                        cut = PHOTOS_DIR / other.cutout_filename
                        for f in [cut, cut.with_name(cut.stem + "_pristine.jpg")]:
                            f.unlink(missing_ok=True)
                        other.cutout_filename = None
                    s.add(other)
            p.is_main = True
            p.position = -1  # move to the front; _renumber makes it 0
            s.add(p)
            s.flush()
            _renumber(s, item_id)
            s.commit()
            background.add_task(_redo_cutout, item_id)
    return RedirectResponse(f"/items/{item_id}?msg=Main+photo+changed.+Making+its+white+background...#photos", status_code=303)


def _load_photo(s, item_id: int, photo_id: int) -> Photo:
    photo = s.get(Photo, photo_id)
    if not photo or photo.item_id != item_id:
        raise HTTPException(404, "Photo not found")
    return photo


@router.get("/items/{item_id}/photos/{photo_id}")
def photo_editor(request: Request, item_id: int, photo_id: int, msg: str = ""):
    with get_session() as s:
        photo = _load_photo(s, item_id, photo_id)
        item = s.get(Item, item_id)
        count = len(s.exec(select(Photo).where(Photo.item_id == item_id)).all())
        return templates.TemplateResponse(request, "photo_edit.html", {
            "item": item, "photo": photo, "count": count, "msg": msg,
        })


@router.get("/items/{item_id}/photos/{photo_id}/uncropped.jpg")
def uncropped_photo(item_id: int, photo_id: int):
    """The whole photo, turned the way you've rotated/flipped it, for the crop screen."""
    with get_session() as s:
        p = _load_photo(s, item_id, photo_id)
        data = photo_svc.uncropped_preview(PHOTOS_DIR / p.filename, p.rotation, p.flipped)
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


def _set_crop(p: Photo, x: float, y: float, w: float, h: float) -> None:
    p.crop_x, p.crop_y, p.crop_w, p.crop_h = (round(v, 4) for v in (x, y, w, h))


@router.post("/items/{item_id}/photos/{photo_id}/edit")
def edit_photo(
    item_id: int,
    photo_id: int,
    action: str = Form(...),
    x: float = Form(0.0), y: float = Form(0.0), w: float = Form(1.0), h: float = Form(1.0),
):
    with get_session() as s:
        p = _load_photo(s, item_id, photo_id)
        cx, cy, cw, ch = p.crop
        # The crop area is stored relative to the photo as you see it, so when the
        # photo turns or flips, the crop area turns or flips with it.
        if action == "rotate_right":
            p.rotation = (p.rotation + 90) % 360
            _set_crop(p, 1 - cy - ch, cx, ch, cw)
        elif action == "rotate_left":
            p.rotation = (p.rotation - 90) % 360
            _set_crop(p, cy, 1 - cx - cw, ch, cw)
        elif action == "flip":
            # Mirroring what you see: flip the mirror flag and the rotation direction
            p.flipped = not p.flipped
            p.rotation = (-p.rotation) % 360
            _set_crop(p, 1 - cx - cw, cy, cw, ch)
        elif action == "brighter":
            p.brightness = min(round(p.brightness + 0.1, 2), 2.0)
        elif action == "darker":
            p.brightness = max(round(p.brightness - 0.1, 2), 0.5)
        elif action == "crop":
            # Keep the box inside the photo and at least 5% wide/tall
            w, h = min(max(w, 0.05), 1.0), min(max(h, 0.05), 1.0)
            x, y = min(max(x, 0.0), 1.0 - w), min(max(y, 0.0), 1.0 - h)
            _set_crop(p, x, y, w, h)
        elif action == "uncrop":
            _set_crop(p, 0.0, 0.0, 1.0, 1.0)
        elif action == "reset":
            p.rotation, p.flipped, p.brightness = 0, False, 1.0
            _set_crop(p, 0.0, 0.0, 1.0, 1.0)
        else:
            raise HTTPException(400, "Unknown edit")

        photo_svc.apply_edits(PHOTOS_DIR / p.filename, p.rotation, p.flipped, p.brightness, p.crop)
        if p.cutout_filename:
            # Keep the white-background version in step. It isn't cropped: it's already
            # trimmed to the item and centred automatically.
            photo_svc.apply_edits(PHOTOS_DIR / p.cutout_filename, p.rotation, p.flipped, p.brightness, keep_white=True)
        p.version += 1
        s.add(p)
        s.commit()
    return RedirectResponse(f"/items/{item_id}/photos/{photo_id}", status_code=303)


def _parse_specifics(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        if ":" in line:
            name, value = line.split(":", 1)
            if name.strip() and value.strip():
                out.append({"name": name.strip(), "value": value.strip()})
    return out


def _to_price(v: str) -> Optional[float]:
    try:
        return round(float(v.replace("$", "").replace(",", "").strip()), 2)
    except ValueError:
        return None


@router.post("/items/{item_id}/save")
async def save_item(request: Request, item_id: int):
    form = await request.form()
    action = form.get("action", "save")
    with get_session() as s:
        item, ps, listings = _load(s, item_id)
        if item.status == "processing":
            return _go(item_id, "Still processing, try again in a moment")

        a = item.analysis
        for field in ["brand", "item_type", "size", "color", "material", "condition"]:
            if field in form:
                a[field] = form[field].strip() or None
        a["flaws"] = [x.strip() for x in form.get("flaws", "").splitlines() if x.strip()]
        a["measurements"] = [x.strip() for x in form.get("measurements", "").splitlines() if x.strip()]
        item.analysis_json = json.dumps(a)
        item.notes = form.get("notes", item.notes)

        # 1. Which sites to sell on (the "Sell on" checkboxes)
        notes_msg = []
        if "platforms_shown" in form:
            chosen = _clean_platforms(form.getlist("platforms"))
            if not chosen:
                notes_msg.append("Kept the current sites: tick at least one")
            else:
                for p in PLATFORMS:
                    l = listings.get(p)
                    if p in chosen and not l:
                        new = new_listing(item.id, p, a, item.price_suggested)
                        s.add(new)
                        listings[p] = new
                        if item.status == "approved":
                            item.status = "review"  # the new listing still needs your OK
                    elif p not in chosen and l and l.status in ("draft", "approved"):
                        s.delete(l)
                        del listings[p]
                item.platforms = ",".join(chosen)

        # 2. Your edits to each listing
        problems = []
        for p in PLATFORMS:
            l = listings.get(p)
            if not l or f"{p}_description" not in form:  # skip cards that weren't on the page
                continue
            l.title = form.get(f"{p}_title", l.title).strip()
            l.description = form.get(f"{p}_description", l.description).strip()
            l.price = _to_price(form.get(f"{p}_price", "")) if form.get(f"{p}_price") else None
            l.hashtags = " ".join(h.lstrip("#") for h in form.get(f"{p}_hashtags", "").split())
            if p == "ebay":
                l.specifics_json = json.dumps(_parse_specifics(form.get("ebay_specifics", "")))
                cat = form.get("ebay_category_id", "").strip()
                if cat != l.category_id:
                    l.category_id, l.category_name = cat, ""
                if not l.category_id:
                    problems.append("eBay category is empty (press Suggest)")
                if len(l.title) > EBAY_TITLE_MAX:
                    problems.append(f"eBay title is {len(l.title)} characters (max {EBAY_TITLE_MAX})")
            if p != "depop" and not l.title:
                problems.append(f"{p} title is empty")
            if l.price is None:
                problems.append(f"{p} price is missing")
            l.updated_at = now()
            s.add(l)

        msg = "; ".join(["Saved", *notes_msg])
        if item.status in ("sold", "removed"):
            action = "save"  # a sold/taken-down item can't be re-approved by accident
        if action == "approve":
            if problems:
                msg = "Saved, but not approved: " + "; ".join(problems)
            else:
                for l in listings.values():
                    if l.status == "draft":
                        l.status = "approved"
                        s.add(l)
                item.status = "approved"
                msg = "Approved. Nothing is posted until you press a Post button."
        elif action == "unapprove":
            for l in listings.values():
                if l.status == "approved":
                    l.status = "draft"
                    s.add(l)
            item.status = "review"
            msg = "Moved back to draft"
        s.add(item)
        s.commit()
    return _go(item_id, msg)


@router.post("/items/{item_id}/regenerate")
def regenerate(item_id: int, background: BackgroundTasks):
    """Ask Claude again (keeps the photo cutout). Replaces draft listings only."""
    with get_session() as s:
        item = s.get(Item, item_id)
        if item.status == "processing":
            return RedirectResponse(f"/items/{item_id}", status_code=303)
        item.status, item.stage, item.error = "processing", "Starting…", ""
        s.add(item)
        s.commit()
    background.add_task(process_item, item_id, False)
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@router.post("/items/{item_id}/delete")
def delete_item(item_id: int):
    with get_session() as s:
        item, ps, listings = _load(s, item_id)
        if s.exec(select(Sale).where(Sale.item_id == item_id)).first():
            # Keep sold items so your sales record stays complete
            return _go(item_id, "Couldn't delete: this item has a sale recorded. Undo the sale first if it was a mistake.")
        for row in [*ps, *listings.values()]:
            s.delete(row)
        s.delete(item)
        s.commit()
    shutil.rmtree(PHOTOS_DIR / str(item_id), ignore_errors=True)
    shutil.rmtree(PHOTOS_DIR.parent / "posting" / str(item_id), ignore_errors=True)  # posting-size copies
    return RedirectResponse("/", status_code=303)


# ---------------------------------------------------------------- eBay posting

@router.post("/items/{item_id}/ebay/suggest-category")
def ebay_suggest_category(item_id: int):
    with get_session() as s:
        item, ps, listings = _load(s, item_id)
        l = listings.get("ebay")
        if not l:
            return _go(item_id, "No eBay listing on this item")
        query = item.analysis.get("ebay_search_query") or l.title
        cat_id, cat_name = ebay.suggest_category(query)
        if not cat_id:
            return _go(item_id, "Couldn't get a suggestion (needs eBay production keys in .env). "
                                "You can type a category number instead.")
        l.category_id, l.category_name = cat_id, cat_name
        s.add(l)
        s.commit()
    return _go(item_id, f"eBay category set to {cat_name} ({cat_id})")


@router.post("/items/{item_id}/ebay/post")
def ebay_post(item_id: int):
    """The only place a listing goes to eBay: when you press Post on an approved item."""
    env = EBAY_POST_TO
    with get_session() as s:
        item, ps, listings = _load(s, item_id)
        l = listings.get("ebay")
        if not l:
            return _go(item_id, "No eBay listing on this item")
        if item.status != "approved" or l.status != "approved":
            return _go(item_id, "Couldn't post: approve the item first")

        # Check the item specifics eBay requires for this category before uploading anything
        required = ebay.required_aspects(l.category_id)
        missing = ebay.missing_aspects(required, ebay.build_aspects(l.specifics, item.analysis))
        if missing:
            return _go(item_id, "Couldn't post: eBay requires these item specifics for this category: "
                                + ", ".join(missing) + ". Add them (Name: Value), Save, and try again.")
        try:
            result = ebay.post(
                env,
                sku=f"CL-{item.id}",
                title=l.title,
                description=l.description,
                price=l.price,
                category_id=l.category_id,
                analysis=item.analysis,
                specifics=l.specifics,
                photo_paths=photo_paths_for_posting(item, ps),
                offer_id=l.offer_id if l.posted_env in ("", env) else "",
            )
        except ebay.EbayError as e:
            l.post_error = str(e)
            l.offer_id = getattr(e, "offer_id", l.offer_id)
            l.posted_env = env
            s.add(l)
            s.commit()
            return _go(item_id, f"Couldn't post to eBay: {e}")

        l.status, l.url, l.external_id = "listed", result["url"], result["listing_id"]
        l.offer_id, l.posted_env, l.post_error = result["offer_id"], env, ""
        l.updated_at = now()
        s.add(l)
        s.commit()
    where = "the eBay sandbox (test site)" if env == "sandbox" else "eBay"
    return _go(item_id, f"Posted to {where}. Listing #{result['listing_id']}.")


@router.post("/items/{item_id}/ebay/end")
def ebay_end(item_id: int):
    with get_session() as s:
        item, ps, listings = _load(s, item_id)
        l = listings.get("ebay")
        if not l or l.status not in ("listed", "to_delist"):
            return _go(item_id, "This eBay listing isn't live")
        try:
            ebay.end(l.posted_env or EBAY_POST_TO, l.offer_id)
        except ebay.EbayError as e:
            return _go(item_id, f"Couldn't end the eBay listing: {e}")
        l.status, l.post_error, l.updated_at = "delisted", "", now()
        s.add(l)
        s.commit()
    return _go(item_id, "eBay listing ended")


@router.post("/items/{item_id}/ebay/relist")
def ebay_relist(item_id: int):
    """After ending, put the eBay listing back to 'approved' so it can be posted again."""
    with get_session() as s:
        item, ps, listings = _load(s, item_id)
        l = listings.get("ebay")
        if l and l.status == "delisted":
            l.status = "approved"
            s.add(l)
            s.commit()
    return _go(item_id, "Ready to post again")
