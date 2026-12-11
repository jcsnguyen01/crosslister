"""Database tables. SQLite keeps everything in one file: data/crosslister.db.

Tables:
  Item     - one thing you're selling (notes, AI-detected details, price)
  Photo    - the photos for an item, one marked as main
  Listing  - one row per item per platform (eBay, Depop, ...) with its own
             title/description/price and status
  EbayAccount - your eBay sign-in tokens and chosen shipping/payment/return policies
  Sale     - one row per sold item: where it sold, for how much, fees, profit
"""
import json
from datetime import date, datetime, timezone
from typing import Optional

from sqlmodel import Field, Session, SQLModel, create_engine, select

from .config import DB_PATH


def now() -> datetime:
    return datetime.now(timezone.utc)


class Item(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    created_at: datetime = Field(default_factory=now)
    notes: str = ""
    # Which sites to sell this item on, comma-separated, e.g. "ebay,grailed"
    platforms: str = "ebay,depop,grailed,facebook"
    # processing -> review -> approved -> sold (or "removed" if you took it down everywhere).
    # "error" if something broke.
    status: str = "processing"
    stage: str = ""  # human-readable progress while processing
    error: str = ""
    analysis_json: str = ""  # Claude's structured read of the item (brand, size, flaws...)
    use_cutout: bool = True  # False = you rejected the background removal
    price_low: Optional[float] = None
    price_high: Optional[float] = None
    price_suggested: Optional[float] = None
    price_confidence: str = ""
    price_reasoning: str = ""
    comps_json: str = ""  # eBay comparable listings we looked at
    comps_note: str = ""  # why there are no comps, if there aren't
    cost_usd: float = 0.0  # Claude API cost for this item so far

    @property
    def analysis(self) -> dict:
        return json.loads(self.analysis_json) if self.analysis_json else {}

    @property
    def comps(self) -> list:
        return json.loads(self.comps_json) if self.comps_json else []

    @property
    def platform_list(self) -> list[str]:
        return [p for p in self.platforms.split(",") if p]


class Photo(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    item_id: int = Field(foreign_key="item.id", index=True)
    filename: str  # path relative to data/photos
    position: int = 0
    is_main: bool = False
    cutout_filename: Optional[str] = None  # white-background version (main photo only)
    cutout_error: str = ""
    # Edits. The untouched photo is kept as <name>_pristine.jpg and edits are always
    # re-applied to it, so editing never slowly degrades the photo and Reset is exact.
    rotation: int = 0  # clockwise degrees: 0, 90, 180, 270
    flipped: bool = False  # mirrored left-right
    brightness: float = 1.0  # 1.0 = unchanged
    version: int = 0  # bumped on every edit so browsers fetch the new image
    # Crop area as fractions (0-1) of the rotated/flipped photo. 0,0,1,1 = no crop.
    crop_x: float = 0.0
    crop_y: float = 0.0
    crop_w: float = 1.0
    crop_h: float = 1.0

    @property
    def crop(self) -> tuple[float, float, float, float]:
        return (self.crop_x, self.crop_y, self.crop_w, self.crop_h)

    @property
    def cropped(self) -> bool:
        return self.crop != (0.0, 0.0, 1.0, 1.0)

    @property
    def edited(self) -> bool:
        return self.rotation != 0 or self.flipped or self.brightness != 1.0 or self.cropped


class Listing(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    item_id: int = Field(foreign_key="item.id", index=True)
    platform: str  # ebay / depop / grailed / facebook
    title: str = ""
    description: str = ""
    price: Optional[float] = None
    hashtags: str = ""  # space-separated, no '#'
    specifics_json: str = ""  # eBay item specifics: [{"name":..., "value":...}]
    # draft -> approved -> (posting, while Claude posts it) -> listed -> sold / delisted.
    # "to_delist" = it sold somewhere else (or you took it down) and this live listing
    # still has to be removed: eBay does that itself, Claude does Depop/Grailed/Facebook.
    status: str = "draft"
    url: str = ""  # live listing URL once posted (Phase 2+)
    external_id: str = ""  # the platform's own ID for the listing (Phase 2+)
    updated_at: datetime = Field(default_factory=now)
    # eBay only
    category_id: str = ""  # eBay category number, e.g. 155183 = Men's Sweats & Hoodies
    category_name: str = ""
    offer_id: str = ""  # eBay's id for the "offer" (price + policies) behind the listing
    posted_env: str = ""  # "sandbox" or "production": where it was posted
    post_error: str = ""  # why the last post attempt failed, if it did
    post_note: str = ""  # progress while Claude posts it (Depop, Grailed...)

    @property
    def specifics(self) -> list:
        return json.loads(self.specifics_json) if self.specifics_json else []


class EbayAccount(SQLModel, table=True):
    """Your connection to eBay, one row per environment (sandbox / production).

    No password is stored: eBay gives the app a "refresh token" when you sign in on
    eBay's own page, and the app swaps it for short-lived access tokens."""
    env: str = Field(primary_key=True)  # "sandbox" or "production"
    refresh_token: str = ""
    refresh_expires: Optional[datetime] = None
    access_token: str = ""
    access_expires: Optional[datetime] = None
    connected_at: Optional[datetime] = None
    # Your business policies (shipping, payment, returns), picked on the settings page
    fulfillment_policy_id: str = ""
    payment_policy_id: str = ""
    return_policy_id: str = ""
    location_key: str = ""  # where items ship from


class Sale(SQLModel, table=True):
    """A sale, for your sales record. Profit = price + shipping charged - fees - shipping paid - what you paid."""
    id: Optional[int] = Field(default=None, primary_key=True)
    item_id: Optional[int] = Field(default=None, foreign_key="item.id", index=True)  # empty for things never in Crosslister
    title: str = ""  # what sold, for sales of things that aren't in Crosslister
    source: str = "manual"  # manual (you pressed Sold it) / email (Claude read the sale email) / ebay (eBay's order list)
    external_id: str = Field(default="", index=True)  # the order number or email id, so the same sale isn't added twice
    platform: str  # where it sold: ebay / depop / grailed / facebook / other
    sold_on: date = Field(default_factory=lambda: date.today())
    price: float = 0.0  # what the buyer paid for the item
    shipping_charged: float = 0.0  # what the buyer paid for shipping, if separate
    fees: float = 0.0  # the platform's fees (selling + payment processing)
    shipping_cost: float = 0.0  # what you paid for the label
    item_cost: float = 0.0  # what you paid for the item originally
    notes: str = ""
    created_at: datetime = Field(default_factory=now)

    @property
    def profit(self) -> float:
        return round(self.price + self.shipping_charged - self.fees - self.shipping_cost - self.item_cost, 2)


class PendingSale(SQLModel, table=True):
    """A sale the daily check found that is waiting for your OK on the Sales page.
    Nothing happens to your listings until you press Approve (that records it as a Sale)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    status: str = "waiting"  # waiting / approved / dismissed (dismissed ones aren't found again)
    platform: str
    external_id: str = Field(default="", index=True)
    sold_on: date = Field(default_factory=lambda: date.today())
    price: float = 0.0
    shipping_charged: float = 0.0
    fees: float = 0.0
    shipping_cost: float = 0.0
    title: str = ""
    item_id: Optional[int] = None  # Claude's best guess at the Crosslister item; you can change it
    notes: str = ""  # e.g. "fees worked out from the payout"
    created_at: datetime = Field(default_factory=now)


engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})


def init_db() -> None:
    _allow_sales_without_item()
    SQLModel.metadata.create_all(engine)  # creates tables that don't exist yet
    _add_missing_columns()


def _allow_sales_without_item() -> None:
    """Phase 6: a sale no longer needs an item (sales from before Crosslister). SQLite can't
    loosen a column in place, so the sale table is copied into a new one, keeping every row."""
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    if "sale" not in insp.get_table_names():
        return
    col = next(c for c in insp.get_columns("sale") if c["name"] == "item_id")
    if col["nullable"]:
        return
    old_cols = [c["name"] for c in insp.get_columns("sale")]
    with engine.begin() as conn:
        conn.execute(text('ALTER TABLE sale RENAME TO sale_old'))
        for ix in insp.get_indexes("sale"):
            conn.execute(text(f'DROP INDEX IF EXISTS "{ix["name"]}"'))
    SQLModel.metadata.tables["sale"].create(engine)
    _add_missing_columns()
    cols = ", ".join(f'"{c}"' for c in old_cols)
    with engine.begin() as conn:
        conn.execute(text(f"INSERT INTO sale ({cols}) SELECT {cols} FROM sale_old"))
        conn.execute(text("DROP TABLE sale_old"))


def _add_missing_columns() -> None:
    """create_all() won't add new columns to a table that already exists, so when we
    add a field to a model later, this adds the matching column to your database
    (keeping your existing data)."""
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    with engine.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            existing = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in existing:
                    continue
                ddl = col.type.compile(dialect=engine.dialect)
                default = col.default.arg if col.default is not None and not callable(col.default.arg) else None
                sql = f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ddl}'
                if default is not None:
                    sql += " DEFAULT " + (f"'{default}'" if isinstance(default, str) else str(int(default) if isinstance(default, bool) else default))
                conn.execute(text(sql))


def get_session() -> Session:
    return Session(engine)


__all__ = ["Item", "Photo", "Listing", "EbayAccount", "Sale", "init_db", "get_session", "select", "now"]
