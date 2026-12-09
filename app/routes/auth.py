"""Passcode login. Once you're in, a signed cookie keeps you logged in for 30 days."""
import secrets

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from ..config import APP_PASSCODE
from .templating import templates

router = APIRouter()


@router.get("/login")
def login_page(request: Request):
    if not APP_PASSCODE:  # passcode turned off: nothing to log in to
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"error": ""})


@router.post("/login")
def login(request: Request, passcode: str = Form(...)):
    # compare_digest avoids leaking the passcode through timing differences
    if APP_PASSCODE and secrets.compare_digest(passcode.strip(), APP_PASSCODE):
        request.session["ok"] = True
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"error": "Wrong passcode"}, status_code=401)


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)
