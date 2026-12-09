"""The steps that run after you upload an item, in the background:

  1. remove the main photo's background
  2. Claude reads the photos + notes -> item details + 4 platform listings
  3. look up eBay comps
  4. Claude suggests a price
  5. save draft listings for you to review

Each step updates item.stage so the page can show progress.
"""
import json
import traceback

from ..config import PHOTOS_DIR
from ..db import Item, Listing, Photo, get_session, now, select
from . import listing_ai, photos, pricing


def _update(item_id: int, **fields) -> None:
    with get_session() as s:
        item = s.get(Item, item_id)
        for k, v in fields.items():
            setattr(item, k, v)
        s.add(item)
        s.commit()


def new_listing(item_id: int, platform: str, analysis: dict, price) -> Listing:
    """Build a draft listing for one site from Claude's copy for that site."""
    copy = analysis[platform]
    category_id = category_name = ""
    if platform == "ebay":
        # Ask eBay which category fits (needs production keys; blank otherwise)
        from ..platforms.ebay import suggest_category
        category_id, category_name = suggest_category(analysis.get("ebay_search_query") or copy["title"])
    return Listing(
        item_id=item_id,
        platform=platform,
        title=copy["title"],
        description=copy["description"],
        price=price,
        hashtags=" ".join(h.lstrip("#") for h in copy["hashtags"]),
        specifics_json=json.dumps(copy["item_specifics"]),
        category_id=category_id,
        category_name=category_name,
        updated_at=now(),
    )


def run_cutout(item_id: int) -> None:
    _update(item_id, stage="Removing background from main photo…")
    with get_session() as s:
        main = s.exec(select(Photo).where(Photo.item_id == item_id, Photo.is_main == True)).first()  # noqa: E712
        if not main:
            return
        dest_name = main.filename.rsplit(".", 1)[0] + "_cutout.jpg"
        try:
            photos.make_cutout(PHOTOS_DIR / main.filename, PHOTOS_DIR / dest_name)
            main.cutout_filename, main.cutout_error = dest_name, ""
        except Exception as e:  # a failed cutout shouldn't stop the listing
            main.cutout_filename, main.cutout_error = None, str(e)
        s.add(main)
        item = s.get(Item, item_id)
        item.use_cutout = main.cutout_filename is not None
        s.add(item)
        s.commit()


def run_listing(item_id: int) -> None:
    with get_session() as s:
        item = s.get(Item, item_id)
        notes = item.notes
        cost = item.cost_usd
        rows = s.exec(select(Photo).where(Photo.item_id == item_id).order_by(Photo.position)).all()
        paths = [PHOTOS_DIR / p.filename for p in rows]  # originals: Claude sees the real photos
        main_index = next((i for i, p in enumerate(rows) if p.is_main), 0)

    _update(item_id, stage="Claude is reading the photos and writing listings…")
    analysis, c1 = listing_ai.analyze_item(paths, main_index, notes)
    a = analysis.model_dump()
    cost += c1
    _update(item_id, analysis_json=json.dumps(a), cost_usd=cost)

    _update(item_id, stage="Looking up comparable eBay listings…")
    comps, comps_note = pricing.search_comps(a["ebay_search_query"])

    _update(item_id, stage="Working out a price…")
    price, c2 = listing_ai.suggest_price(a, notes, comps, comps_note)
    cost += c2

    with get_session() as s:
        item = s.get(Item, item_id)
        item.comps_json = json.dumps(comps)
        item.comps_note = comps_note
        item.price_low, item.price_high = price.low, price.high
        item.price_suggested = price.suggested
        item.price_confidence = price.confidence
        item.price_reasoning = price.reasoning
        item.cost_usd = cost

        # Replace any old drafts (e.g. after Regenerate). Approved/posted ones are left alone.
        for old in s.exec(select(Listing).where(Listing.item_id == item_id)).all():
            if old.status == "draft":
                s.delete(old)
        s.flush()
        existing = {l.platform for l in s.exec(select(Listing).where(Listing.item_id == item_id)).all()}
        # Claude writes copy for all four sites (stored in analysis_json, so ticking a
        # site later is instant), but we only create listings for the sites you ticked.
        for p in item.platform_list:
            if p not in existing:
                s.add(new_listing(item_id, p, a, price.suggested))
        item.status, item.stage, item.error = "review", "", ""
        s.add(item)
        s.commit()


def process_item(item_id: int, do_cutout: bool = True) -> None:
    """Runs in the background after upload (and on Regenerate with do_cutout=False)."""
    try:
        _update(item_id, status="processing", error="")
        if do_cutout:
            run_cutout(item_id)
        run_listing(item_id)
    except listing_ai.ClaudeError as e:
        _update(item_id, status="error", stage="", error=str(e))
    except Exception as e:
        traceback.print_exc()
        _update(item_id, status="error", stage="", error=f"Unexpected error: {e}")


def photo_paths_for_posting(item: Item, photos: list[Photo]) -> list:
    """Photos in the order a site should show them: main first (white background if chosen)."""
    out = []
    main = next((p for p in photos if p.is_main), None)
    if main:
        use = main.cutout_filename if item.use_cutout and main.cutout_filename else main.filename
        out.append(PHOTOS_DIR / use)
    out += [PHOTOS_DIR / p.filename for p in photos if p is not main]
    return out
