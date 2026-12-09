"""Settings → eBay: connect your account, pick policies, set your ship-from location."""
import secrets
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from ..config import EBAY_POST_TO
from ..platforms import ebay
from ..services.pricing import ebay_configured
from .templating import templates

router = APIRouter()


def _back(msg: str = "", err: bool = False) -> RedirectResponse:
    q = f"?{'err' if err else 'msg'}={quote(msg)}" if msg else ""
    return RedirectResponse(f"/settings/ebay{q}", status_code=303)


@router.get("/settings/ebay")
def settings_page(request: Request, msg: str = "", err: str = ""):
    env = EBAY_POST_TO
    policies, policy_error = {}, ""
    if not ebay.keys_missing(env) and ebay.is_connected(env):
        try:
            policies = ebay.list_policies(env)
        except ebay.EbayError as e:
            policy_error = str(e)
    return templates.TemplateResponse(request, "ebay_settings.html", {
        "env": env,
        "keys_missing": ebay.keys_missing(env),
        "connected": ebay.is_connected(env),
        "acc": ebay.account(env),
        "policies": policies,
        "policy_error": policy_error,
        "missing": ebay.ready_to_post(env),
        "comps_ok": ebay_configured(),
        "msg": msg,
        "err": err,
    })


@router.get("/ebay/connect")
def connect(request: Request):
    env = EBAY_POST_TO
    if ebay.keys_missing(env):
        return _back("Add your eBay keys to .env first", err=True)
    # A random value eBay sends back, so we know the reply belongs to this request
    state = secrets.token_urlsafe(16)
    request.session["ebay_state"] = state
    return RedirectResponse(ebay.sign_in_url(env, state), status_code=303)


def _finish(request: Request, code: str, state: str) -> RedirectResponse:
    if not code:
        return _back("That address didn't contain a sign-in code. Copy the whole address after approving on eBay.", err=True)
    expected = request.session.pop("ebay_state", None)
    if state and expected and state != expected:
        return _back("That sign-in reply doesn't match this request. Press Connect again.", err=True)
    try:
        ebay.finish_sign_in(EBAY_POST_TO, code)
    except ebay.EbayError as e:
        return _back(str(e), err=True)
    return _back("Connected to eBay")


@router.get("/ebay/callback")
def callback(request: Request, code: str = "", state: str = "", error: str = ""):
    """eBay sends you here after you approve (if your Accept URL points here)."""
    if error:
        return _back(f"eBay sign-in was cancelled ({error})", err=True)
    return _finish(request, code, state)


@router.post("/ebay/paste")
def paste(request: Request, url: str = Form(...)):
    """Backup way to connect: paste the address eBay's 'thank you' page showed."""
    code, state = ebay.code_from_url(url)
    return _finish(request, code, state)


@router.post("/settings/ebay/disconnect")
def disconnect():
    ebay.disconnect(EBAY_POST_TO)
    return _back("Disconnected. (To fully revoke access, also remove the app in your eBay account settings.)")


@router.post("/settings/ebay/policies")
def save_policies(fulfillment: str = Form(""), payment: str = Form(""), returns: str = Form("")):
    acc = ebay.account(EBAY_POST_TO)
    acc.fulfillment_policy_id, acc.payment_policy_id, acc.return_policy_id = fulfillment, payment, returns
    ebay.save_account(acc)
    return _back("Policies saved")


@router.post("/settings/ebay/opt-in")
def opt_in():
    try:
        ebay.opt_in_to_policies(EBAY_POST_TO)
    except ebay.EbayError as e:
        return _back(str(e), err=True)
    return _back("Business policies turned on. It can take a few minutes before eBay lets you create them.")


@router.post("/settings/ebay/test-policies")
def test_policies():
    try:
        ebay.create_test_policies(EBAY_POST_TO)
    except ebay.EbayError as e:
        return _back(str(e), err=True)
    return _back("Made a set of test policies. Pick them below and press Save.")


@router.post("/settings/ebay/location")
def save_location(
    name: str = Form("Home"), city: str = Form(...), state: str = Form(...),
    postal_code: str = Form(...), phone: str = Form(...),
):
    try:
        ebay.save_location(
            EBAY_POST_TO, name=name.strip(), city=city.strip(), state=state.strip().upper(),
            postal_code=postal_code.strip(), phone=phone.strip(),
        )
    except ebay.EbayError as e:
        return _back(str(e), err=True)
    return _back("Ship-from location saved")
