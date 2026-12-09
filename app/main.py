"""Starts the web app. Run it with:  uv run python -m app.main

FastAPI handles web requests; each "route" is a function that answers one URL.
"""
import socket

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from .config import APP_PASSCODE, DATA_DIR, PHOTOS_DIR, ROOT, SESSION_SECRET
from .db import init_db
from .routes import auth, ebay_settings, items, posting, sales, settings

if not APP_PASSCODE:
    print("Note: no APP_PASSCODE set, so anyone on your Wi-Fi can open Crosslister. "
          "Add APP_PASSCODE=... to .env to require a passcode again.")

init_db()
app = FastAPI(title="Crosslister")

app.mount("/static", StaticFiles(directory=ROOT / "app" / "static"), name="static")
app.mount("/media", StaticFiles(directory=PHOTOS_DIR), name="media")
(DATA_DIR / "posting").mkdir(parents=True, exist_ok=True)
app.mount("/posting-photos", StaticFiles(directory=DATA_DIR / "posting"), name="posting-photos")
app.include_router(auth.router)
app.include_router(items.router)
app.include_router(ebay_settings.router)
app.include_router(posting.router)
app.include_router(sales.router)
app.include_router(settings.router)

OPEN_PATHS = ("/login", "/static/")


@app.middleware("http")
async def require_login(request: Request, call_next):
    """Every page (and every photo) needs the passcode, except the login page itself.
    With no APP_PASSCODE in .env, everyone is let straight in."""
    if not APP_PASSCODE:
        request.session["ok"] = True
    if not request.url.path.startswith(OPEN_PATHS) and not request.session.get("ok"):
        return RedirectResponse("/login", status_code=303)
    return await call_next(request)


# Added after the middleware above so it wraps it (gives it request.session).
app.add_middleware(SessionMiddleware, secret_key=SESSION_SECRET, max_age=60 * 60 * 24 * 30)


def _lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))  # doesn't send anything; just picks the right network card
            return s.getsockname()[0]
    except OSError:
        return "localhost"


if __name__ == "__main__":
    import uvicorn

    print(f"\n  On this Mac:   http://localhost:8000")
    print(f"  On your phone: http://{_lan_ip()}:8000   (same Wi-Fi)\n")
    # host 0.0.0.0 = accept connections from other devices on your network, not just this Mac
    uvicorn.run(app, host="0.0.0.0", port=8000)
