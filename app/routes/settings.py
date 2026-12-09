"""The Settings tab: links to eBay setup, and a summary of how the app is set up."""
import json
import subprocess

from fastapi import APIRouter, Request

from ..config import APP_PASSCODE, EBAY_POST_TO
from ..platforms import ebay
from .templating import templates

router = APIRouter()

TAILSCALE = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


def _tailscale_name() -> str:
    """This Mac's short name on Tailscale (what your phone types), or "" if Tailscale is off."""
    try:
        out = subprocess.run([TAILSCALE, "status", "--json"], capture_output=True, text=True, timeout=3).stdout
        return json.loads(out)["Self"]["DNSName"].split(".")[0]
    except Exception:
        return ""


@router.get("/settings")
def settings_page(request: Request):
    return templates.TemplateResponse(request, "settings.html", {
        "passcode_on": bool(APP_PASSCODE),
        "ebay_env": EBAY_POST_TO,
        "ebay_ready": not ebay.ready_to_post(EBAY_POST_TO),
        "host": _tailscale_name(),
    })
