"""Application web : pages, API, extension, bot WhatsApp et paiements dans un seul serveur.

Lancement : uvicorn web.main:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import html
import json
import logging
import time
from urllib.parse import quote
from pathlib import Path

import markdown as md_lib
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from . import account, db, i18n
from .config import settings
from .engine import fmt_ts

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
HERE = Path(__file__).resolve().parent

settings.data_dir.mkdir(parents=True, exist_ok=True)
if settings.secret_key == "dev-secret-a-changer" and not settings.base_url.startswith("http://localhost"):
    logging.getLogger("plateforme").warning("SECRET_KEY n'est pas défini : les sessions ne sont pas sûres en production.")
db.conn()

app = FastAPI(title=settings.brand_name, docs_url=None, redoc_url=None)
app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, session_cookie="pal_session",
                   max_age=60 * 60 * 24 * 30, same_site="lax", https_only=settings.base_url.startswith("https"))
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")


# ------------------------------------------------------------------ filtres de gabarits

def _md(text: str | None) -> str:
    # On échappe le HTML brut avant le Markdown : aucun script ne peut passer par une sortie IA ou un commentaire.
    return md_lib.markdown(html.escape(text or "", quote=False), extensions=["tables", "sane_lists", "nl2br"])


def _date(ts: float | None, fmt: str = "%d/%m/%Y %H:%M") -> str:
    return time.strftime(fmt, time.localtime(ts)) if ts else ""


DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
          "novembre", "décembre"]


def _longdate(ts: float | None) -> str:
    if not ts:
        return ""
    t = time.localtime(ts)
    return f"{DAYS[t.tm_wday]} {t.tm_mday} {MONTHS[t.tm_mon - 1]} {t.tm_year}"


def _minutes(seconds: float | None) -> str:
    s = seconds or 0
    return f"{max(1, round(s / 60)) if s > 0 else 0} min"


def _initials(name: str | None) -> str:
    parts = [p for p in (name or "?").replace(".", " ").split() if p]
    return "".join(p[0] for p in parts[:2]).upper() or "?"


def _icon(name: str) -> Markup:
    return Markup(f'<svg class="i" aria-hidden="true"><use href="#i-{name}"/></svg>')


templates.env.filters.update(md=_md, date=_date, longdate=_longdate, minutes=_minutes, ts=fmt_ts,
                             initials=_initials, fromjson=lambda s: db.jload(s, {}))
templates.env.globals.update(icon=_icon, settings=settings, PLATFORMS={
    "meet": "Google Meet", "zoom": "Zoom", "teams": "Microsoft Teams", "whatsapp": "WhatsApp",
    "upload": "Fichier importé", "inperson": "En présentiel", "bot": "Robot de réunion", "text": "Transcription importée"})


def render(request: Request, template: str, status_code: int = 200, **ctx) -> HTMLResponse:
    user = ctx.pop("user", None) or account.current_user(request)
    lang = (user or {}).get("language") or request.session.get("lang") or "fr"
    extra = {"request": request, "user": user, "lang": lang, "_": i18n.translator(lang),
             "flash": request.session.pop("flash", None), "path": request.url.path}
    if user and request.session.get("uid") == user["id"]:
        snap = {k: user.get(k) for k in account._SNAP_FIELDS}
        if request.session.get("u") != snap:  # garde la copie du cookie à jour (profil, forfait…)
            account.remember(request, user)
    if user:
        extra["limits"] = account.limits(user)
        extra["usage"] = account.usage(user)
        extra["open_actions"] = db.q1(
            "SELECT COUNT(*) AS n FROM action_items a JOIN meetings m ON m.id=a.meeting_id "
            "WHERE m.user_id=? AND m.archived=0 AND a.done=0", (user["id"],))["n"]
    return templates.TemplateResponse(request, template, {**extra, **ctx}, status_code=status_code)


def _nps_due(user: dict) -> bool:
    if db.q1("SELECT 1 FROM feedback WHERE user_id=?", (user["id"],)):
        return False
    n = db.q1("SELECT COUNT(*) AS n FROM meetings WHERE user_id=? AND status='ready'", (user["id"],))["n"]
    return n >= 3


def flash(request: Request, message: str, kind: str = "ok") -> None:
    request.session["flash"] = {"message": message, "kind": kind}


# ------------------------------------------------------------------ erreurs

@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    wants_json = request.url.path.startswith(("/api/", "/webhook")) or request.method != "GET" or \
        "application/json" in request.headers.get("accept", "")
    if wants_json:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    if exc.status_code == 401:
        nxt = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        return RedirectResponse(f"/connexion?suite={quote(nxt, safe='')}", status_code=303)
    return render(request, "error.html", status_code=exc.status_code, code=exc.status_code, detail=exc.detail)


@app.exception_handler(account.QuotaError)
async def quota_error(request: Request, exc: account.QuotaError):
    user = account.current_user(request)
    if user and account.limits(user).get("locked"):
        blocked = user.get("free_blocked")
        msg = ("Un compte gratuit existe déjà sur cet appareil : choisissez un forfait payant pour continuer."
               if blocked else "Activez d'abord votre forfait gratuit avec le code reçu par WhatsApp ou par e-mail.")
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": msg, "verify": not blocked, "upgrade": bool(blocked)}, status_code=402)
        flash(request, msg, "warn")
        return RedirectResponse("/tarifs" if blocked else "/verifier", status_code=303)
    msg = ("Vous avez utilisé toutes les réunions de votre forfait ce mois-ci." if exc.what == "meetings"
           else "Vous avez utilisé tous vos crédits IA ce mois-ci.")
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": msg, "upgrade": True}, status_code=402)
    flash(request, msg + " Passez à un forfait supérieur pour continuer.", "warn")
    return RedirectResponse("/tarifs", status_code=303)


@app.get("/sante")
def health() -> dict:
    return {"ok": True, "brand": settings.brand_name, **settings.platform_status()}


@app.get("/lang/{code}")
def set_lang(code: str, request: Request):
    if code in i18n.LANGS:
        request.session["lang"] = code
        user = account.current_user(request)
        if user:
            db.ex("UPDATE users SET language=? WHERE id=?", (code, user["id"]))
    return RedirectResponse(request.headers.get("referer") or "/", status_code=303)


from . import routes_api, routes_hooks, routes_pages  # noqa: E402

app.include_router(routes_pages.router)
app.include_router(routes_api.router)
app.include_router(routes_hooks.router)
__all__ = ["app", "render", "flash", "json"]
