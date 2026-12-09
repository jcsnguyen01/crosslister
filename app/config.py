"""Settings for the app, read from the .env file.

The .env file holds secrets (API keys, your passcode). It is listed in
.gitignore so it never gets committed. See .env.example for the full list.
"""
import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

# Where photos and the database live. The whole data/ folder is gitignored.
# CROSSLISTER_DATA lets you point at another folder (e.g. a demo copy)
DATA_DIR = Path(os.getenv("CROSSLISTER_DATA", str(ROOT / "data")))
PHOTOS_DIR = DATA_DIR / "photos"
DB_PATH = DATA_DIR / "crosslister.db"
PHOTOS_DIR.mkdir(parents=True, exist_ok=True)

# Claude. The SDK reads ANTHROPIC_API_KEY from the environment by itself.
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5")
# Sonnet 5.5 list prices in USD per million tokens, used to show cost per item.
PRICE_PER_M_INPUT = 2.00
PRICE_PER_M_OUTPUT = 10.00

# Passcode you type on your phone to get in.
APP_PASSCODE = os.getenv("APP_PASSCODE", "").strip()

# Where you ship from / meet buyers (city, state), used when posting. Set it in .env.
SHIP_FROM = os.getenv("SHIP_FROM", "").strip()


def _session_secret() -> str:
    """A random key used to sign the login cookie, created once and kept in data/."""
    if os.getenv("SESSION_SECRET"):
        return os.environ["SESSION_SECRET"]
    path = DATA_DIR / ".session_secret"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
    return path.read_text().strip()


SESSION_SECRET = _session_secret()

# eBay PRODUCTION keys. Used for price comps and category suggestions, and for
# posting real listings once EBAY_POST_TO=production.
EBAY_CLIENT_ID = os.getenv("EBAY_CLIENT_ID", "").strip()
EBAY_CLIENT_SECRET = os.getenv("EBAY_CLIENT_SECRET", "").strip()
EBAY_RUNAME = os.getenv("EBAY_RUNAME", "").strip()
# eBay SANDBOX keys: a fake eBay for testing. Listings there are not real.
EBAY_SANDBOX_CLIENT_ID = os.getenv("EBAY_SANDBOX_CLIENT_ID", "").strip()
EBAY_SANDBOX_CLIENT_SECRET = os.getenv("EBAY_SANDBOX_CLIENT_SECRET", "").strip()
EBAY_SANDBOX_RUNAME = os.getenv("EBAY_SANDBOX_RUNAME", "").strip()
# Where "Post to eBay" sends listings: "sandbox" (safe testing) or "production" (real).
EBAY_POST_TO = os.getenv("EBAY_POST_TO", "sandbox").strip().lower()
if EBAY_POST_TO not in ("sandbox", "production"):
    EBAY_POST_TO = "sandbox"
# "production" gives real listings to compare against; the sandbox has almost no data.
EBAY_ENV = os.getenv("EBAY_ENV", "production").strip().lower()
EBAY_MARKETPLACE = os.getenv("EBAY_MARKETPLACE", "EBAY_US").strip()

PLATFORMS = ["ebay", "depop", "grailed", "facebook"]
PLATFORM_NAMES = {
    "ebay": "eBay",
    "depop": "Depop",
    "grailed": "Grailed",
    "facebook": "Facebook Marketplace",
}
