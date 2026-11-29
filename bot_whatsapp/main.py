"""Serveur webhook WhatsApp (FastAPI).

Lancement : uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import logging

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse

from .config import settings
from .pipeline import handle_media
from .store import Store
from .texts import parse_command, t, ui_lang
from .whatsapp import WhatsAppClient, verify_signature

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("bot")

settings.data_dir.mkdir(parents=True, exist_ok=True)
store = Store(settings.data_dir / "bot.sqlite3")
wa = WhatsAppClient(settings)
app = FastAPI(title="Bot WhatsApp — rapports de réunion")

MEDIA_TYPES = {"audio", "voice", "video", "document"}


@app.get("/")
def health() -> dict:
    return {"ok": True, "missing_keys": settings.missing_keys(), "mock": settings.mock_providers}


@app.get("/webhook")
def verify(request: Request):
    """Étape de validation demandée par Meta quand on enregistre le webhook."""
    q = request.query_params
    if q.get("hub.mode") == "subscribe" and q.get("hub.verify_token") == settings.whatsapp_verify_token:
        return PlainTextResponse(q.get("hub.challenge", ""))
    raise HTTPException(status_code=403, detail="verify token invalide")


@app.post("/webhook")
async def receive(request: Request, background: BackgroundTasks):
    body = await request.body()
    if not verify_signature(body, request.headers.get("X-Hub-Signature-256"), settings.whatsapp_app_secret):
        raise HTTPException(status_code=401, detail="signature invalide")
    payload = await request.json()
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            for msg in change.get("value", {}).get("messages", []) or []:
                handle_message(msg, background)
    # Meta attend une réponse rapide : le traitement lourd se fait en arrière-plan.
    return {"ok": True}


def handle_message(msg: dict, background: BackgroundTasks) -> None:
    sender, message_id, kind = msg.get("from"), msg.get("id"), msg.get("type")
    if not sender or not message_id or not store.first_time(message_id):
        return
    prefs = store.prefs(sender, settings.default_language, settings.default_voice)
    lang = ui_lang(prefs["language"])

    if kind in MEDIA_TYPES:
        media = msg.get(kind, {})
        mime = media.get("mime_type", "")
        if kind == "document" and not (mime.startswith("audio/") or mime.startswith("video/")):
            background.add_task(wa.send_text, sender, t(lang, "unsupported"))
            return
        wa.mark_read(message_id)
        background.add_task(handle_media, wa, store, settings, sender, message_id, media["id"])
        return

    if kind == "text":
        cmd = parse_command(msg.get("text", {}).get("body", ""))
        if cmd is None:
            key = "welcome" if prefs["new"] else "unsupported"
            store.set_pref(sender, language=prefs["language"])
            background.add_task(wa.send_text, sender, t(lang, key))
            return
        name, value = cmd
        if name in ("help", "welcome"):
            background.add_task(wa.send_text, sender, t(value if prefs["new"] else lang, name))
        elif name == "language":
            store.set_pref(sender, language=value)
            reply_lang = ui_lang(value) if value != "auto" else lang
            background.add_task(wa.send_text, sender, t(reply_lang, "set_language",
                                value=t(reply_lang, "lang_names")[value]))
        elif name == "voice":
            store.set_pref(sender, voice=value)
            background.add_task(wa.send_text, sender, t(lang, "set_voice",
                                value=t(lang, "voice_names")[value]))
        elif name == "audio_on":
            store.set_pref(sender, audio_on=int(value))
            background.add_task(wa.send_text, sender, t(lang, "set_audio_on" if value == "1" else "set_audio_off"))
        return

    background.add_task(wa.send_text, sender, t(lang, "unsupported"))
