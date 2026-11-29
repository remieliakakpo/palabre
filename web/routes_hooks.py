"""Webhooks entrants : WhatsApp (bot intégré à la plateforme), paiements, robot de réunion."""
from __future__ import annotations

import hashlib
import hmac
import logging
import tempfile
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import PlainTextResponse

from bot_whatsapp.pipeline import handle_media as bot_handle_media
from bot_whatsapp.store import Store
from bot_whatsapp.texts import parse_command, t, ui_lang
from bot_whatsapp.whatsapp import WhatsAppClient, verify_signature

from . import account, automations, billing, db, engine, recall
from .config import settings

log = logging.getLogger("plateforme.hooks")
router = APIRouter()

bot_store = Store(settings.data_dir / "bot.sqlite3")
wa = WhatsAppClient(settings)
MEDIA_TYPES = {"audio", "voice", "video", "document"}

EXTRA_TEXTS = {
    "fr": {"linked": "📒 Ce rapport est aussi dans votre espace {brand} : {url}",
           "unlinked": "💡 Créez un compte gratuit {brand} et ajoutez ce numéro dans vos paramètres pour retrouver "
                       "toutes vos réunions, les partager et poser des questions à l'IA : {url}",
           "quota": "Vous avez utilisé toutes les réunions de votre forfait ce mois-ci. Passez à un forfait supérieur : {url}"},
    "en": {"linked": "📒 This report is also in your {brand} workspace: {url}",
           "unlinked": "💡 Create a free {brand} account and add this number in your settings to keep all your "
                       "meetings, share them and ask the AI questions: {url}",
           "quota": "You've used all the meetings in your plan this month. Upgrade here: {url}"},
}


# ------------------------------------------------------------------ WhatsApp

@router.get("/webhook")
@router.get("/webhooks/whatsapp")
def wa_verify(request: Request):
    q = request.query_params
    if q.get("hub.mode") == "subscribe" and settings.whatsapp_verify_token and \
            q.get("hub.verify_token") == settings.whatsapp_verify_token:
        return PlainTextResponse(q.get("hub.challenge", ""))
    raise HTTPException(403, "verify token invalide")


@router.post("/webhook")
@router.post("/webhooks/whatsapp")
async def wa_receive(request: Request, background: BackgroundTasks):
    body = await request.body()
    if not verify_signature(body, request.headers.get("X-Hub-Signature-256"), settings.whatsapp_app_secret):
        raise HTTPException(401, "signature invalide")
    payload = await request.json()
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            for msg in change.get("value", {}).get("messages", []) or []:
                _wa_message(msg, background)
    return {"ok": True}


def _wa_message(msg: dict, background: BackgroundTasks) -> None:
    sender, message_id, kind = msg.get("from"), msg.get("id"), msg.get("type")
    if not sender or not message_id or not bot_store.first_time(message_id):
        return
    user = db.q1("SELECT * FROM users WHERE phone=?", (sender,))
    prefs = bot_store.prefs(sender, settings.default_language, settings.default_voice)
    lang = ui_lang(user["language"] if user else prefs["language"])

    if kind in MEDIA_TYPES:
        media = msg.get(kind, {})
        mime = media.get("mime_type", "")
        if kind == "document" and not (mime.startswith("audio/") or mime.startswith("video/")):
            background.add_task(wa.send_text, sender, t(lang, "unsupported"))
            return
        wa.mark_read(message_id)
        if user:
            background.add_task(_wa_linked_media, user, sender, message_id, media["id"], lang)
        else:
            # Numéro non relié : le bot fonctionne seul (comme le prototype), puis propose de créer un compte.
            def run():
                bot_handle_media(wa, bot_store, settings, sender, message_id, media["id"])
                wa.send_text(sender, EXTRA_TEXTS[lang]["unlinked"].format(
                    brand=settings.brand_name, url=f"{settings.base_url}/inscription"))
            background.add_task(run)
        return

    if kind == "text":
        cmd = parse_command(msg.get("text", {}).get("body", ""))
        if cmd is None:
            key = "welcome" if prefs["new"] and not user else "unsupported"
            bot_store.set_pref(sender, language=prefs["language"])
            background.add_task(wa.send_text, sender, t(lang, key))
            return
        name, value = cmd
        if name in ("help", "welcome"):
            background.add_task(wa.send_text, sender, t(value if prefs["new"] else lang, name))
        elif name == "language":
            bot_store.set_pref(sender, language=value)
            if user and value in ("fr", "en"):
                db.ex("UPDATE users SET language=? WHERE id=?", (value, user["id"]))
            reply_lang = ui_lang(value) if value != "auto" else lang
            background.add_task(wa.send_text, sender, t(reply_lang, "set_language", value=t(reply_lang, "lang_names")[value]))
        elif name == "voice":
            bot_store.set_pref(sender, voice=value)
            if user:
                db.ex("UPDATE users SET voice=? WHERE id=?", (value, user["id"]))
            background.add_task(wa.send_text, sender, t(lang, "set_voice", value=t(lang, "voice_names")[value]))
        elif name == "audio_on":
            bot_store.set_pref(sender, audio_on=int(value))
            background.add_task(wa.send_text, sender, t(lang, "set_audio_on" if value == "1" else "set_audio_off"))
        return
    background.add_task(wa.send_text, sender, t(lang, "unsupported"))


def _wa_linked_media(user: dict, sender: str, message_id: str, media_id: str, lang: str) -> None:
    """Numéro relié à un compte : la note vocale devient une réunion de la plateforme."""
    try:
        account.use_meeting(user)
    except account.QuotaError:
        wa.send_text(sender, EXTRA_TEXTS[lang]["quota"].format(url=f"{settings.base_url}/tarifs"))
        return
    mid = db.ex("INSERT INTO meetings (user_id, title, platform, started_at, language, status, created_at)"
                " VALUES (?, 'Note vocale WhatsApp', 'whatsapp', ?, ?, 'processing', ?)",
                (user["id"], db.now(), user["language"] or "auto", db.now()))
    try:
        src = wa.download_media(media_id, Path(tempfile.mkstemp(dir=settings.data_dir)[1]))
        wa.send_text(sender, t(lang, "received", minutes="…"), reply_to=message_id)
        engine.process_upload(mid, src)
        m = db.q1("SELECT * FROM meetings WHERE id=?", (mid,))
        if m["status"] != "ready":
            wa.send_text(sender, t(lang, "empty" if "parole" in (m["error"] or "") else "error"))
            return
        prefs = bot_store.prefs(sender, settings.default_language, settings.default_voice)
        automations.send_whatsapp_report({**m, "audio_path": m["audio_path"] if prefs["audio_on"] else None}, sender)
    except Exception:  # noqa: BLE001
        log.exception("Échec WhatsApp pour la réunion %s", mid)
        wa.send_text(sender, t(lang, "error"))


# ------------------------------------------------------------------ paiements
# Les webhooks ne font que déclencher une vérification auprès du prestataire (billing.verify).

@router.post("/webhooks/paiement/{provider}")
async def payment_webhook(request: Request, provider: str):
    raw = await request.body()
    ref = None
    if provider == "paystack":
        sig = request.headers.get("x-paystack-signature", "")
        expected = hmac.new(settings.paystack_secret.encode(), raw, hashlib.sha512).hexdigest()
        if not settings.paystack_secret or not hmac.compare_digest(sig, expected):
            raise HTTPException(401, "signature invalide")
        ref = ((await request.json()).get("data") or {}).get("reference")
    elif provider == "flutterwave":
        data = await request.json()
        ref = (data.get("data") or {}).get("tx_ref") or data.get("txRef")
    elif provider == "cinetpay":
        form = await request.form()
        ref = form.get("cpm_trans_id")
    elif provider == "pawapay":
        data = await request.json()
        ref = data.get("depositId")
    if not ref:
        raise HTTPException(400, "référence manquante")
    try:
        status = billing.verify(str(ref))
    except billing.PaymentError:
        raise HTTPException(404, "paiement inconnu") from None
    return {"ok": True, "status": status}


# ------------------------------------------------------------------ robot de réunion

@router.post("/webhooks/recall")
async def recall_webhook(request: Request, background: BackgroundTasks):
    data = await request.json()
    event = data.get("event", "")
    bot_id = ((data.get("data") or {}).get("bot") or {}).get("id")
    if bot_id and event in ("bot.done", "recording.done", "transcript.done"):
        background.add_task(recall.on_bot_done, bot_id)
    elif bot_id and event in ("bot.joining_call", "bot.in_waiting_room", "bot.in_call_recording"):
        # Réunion programmée dans l'Agenda : elle passe « en direct » quand le robot arrive.
        db.ex("UPDATE meetings SET status='live', started_at=? WHERE bot_id=? AND status='scheduled'", (db.now(), bot_id))
    elif bot_id and event in ("bot.fatal",):
        db.ex("UPDATE meetings SET status='error', error=? WHERE bot_id=?",
              ("Le robot n'a pas pu rejoindre la réunion.", bot_id))
    return {"ok": True}
