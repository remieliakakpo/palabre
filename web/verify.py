"""Protection du forfait gratuit : un seul par personne et par appareil.

- Le forfait gratuit s'active avec un code à 6 chiffres reçu par WhatsApp (numéro) ou par e-mail.
  Un numéro ou une adresse ne peut activer qu'un seul forfait gratuit.
- Empreinte de l'appareil (navigateur) : un 2e compte gratuit sur le même appareil est refusé.
- Les adresses e-mail jetables sont refusées à l'inscription.
- L'adresse IP sert seulement d'alerte (bureaux et réseaux mobiles partagent souvent la même).
Ces règles ne touchent jamais les forfaits payants.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets

from . import automations, db
from .config import settings

log = logging.getLogger("plateforme.verify")

CODE_TTL = 10 * 60
MAX_ATTEMPTS = 5
MAX_CODES_PER_HOUR = 5
IP_ALERT = 3  # comptes gratuits depuis la même IP en 24 h avant une alerte

DISPOSABLE = {
    "yopmail.com", "yopmail.fr", "mailinator.com", "guerrillamail.com", "guerrillamail.net", "sharklasers.com",
    "10minutemail.com", "10minutemail.net", "tempmail.com", "temp-mail.org", "temp-mail.io", "tempmail.net",
    "trashmail.com", "trashmail.fr", "getnada.com", "nada.email", "dispostable.com", "maildrop.cc", "mohmal.com",
    "throwawaymail.com", "fakeinbox.com", "mailnesia.com", "mintemail.com", "spamgourmet.com", "emailondeck.com",
    "burnermail.io", "moakt.com", "tempail.com", "tempr.email", "discard.email", "mailcatch.com", "jetable.org",
    "spam4.me", "grr.la", "inboxkitten.com", "minuteinbox.com", "emailfake.com", "fakemail.net", "mail.tm",
    "1secmail.com", "1secmail.net", "1secmail.org", "byom.de", "dropmail.me", "linshiyouxiang.net",
}


class VerifyError(ValueError):
    pass


def is_disposable(email: str) -> bool:
    domain = email.rsplit("@", 1)[-1].strip().lower()
    return domain in DISPOSABLE or any(domain.endswith("." + d) for d in DISPOSABLE)


def clean_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("00"):
        digits = digits[2:]
    return digits


def _hash(code: str) -> str:
    return hmac.new(settings.secret_key.encode(), code.encode(), hashlib.sha256).hexdigest()


def client_ip(request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return (fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else ""))[:64]


# ------------------------------------------------------------------ à l'inscription

def on_signup(user_id: int, email: str, device: str, ip: str) -> None:
    """Note l'appareil et l'IP ; refuse le forfait gratuit si cet appareil en a déjà un.

    device = « identifiant du navigateur.empreinte de l'appareil », calculés par static/device.js."""
    did, _, fp = (device or "").partition(".")
    did = re.sub(r"[^a-f0-9]", "", did.lower())[:64]
    fp = re.sub(r"[^a-f0-9]", "", fp.lower())[:64]
    blocked = 0
    if (did and db.q1("SELECT 1 FROM users WHERE device_id=? AND id != ?", (did, user_id))) or \
            (fp and db.q1("SELECT 1 FROM users WHERE device_fp=? AND id != ?", (fp, user_id))):
        blocked = 1
        log.warning("Forfait gratuit refusé : appareil déjà utilisé (compte %s)", user_id)
    db.ex("UPDATE users SET device_id=?, device_fp=?, signup_ip=?, free_blocked=? WHERE id=?",
          (did or None, fp or None, ip or None, blocked, user_id))
    if ip:
        n = db.q1("SELECT COUNT(*) AS n FROM users WHERE signup_ip=? AND created_at > ?", (ip, db.now() - 86400))["n"]
        if n >= IP_ALERT:
            log.warning("Alerte : %s comptes créés depuis l'IP %s en 24 h", n, ip)


def needs_verification(user: dict) -> bool:
    return not user.get("verified_at")


# ------------------------------------------------------------------ envoi et contrôle du code

def send_code(user: dict, channel: str, target: str) -> str | None:
    """Envoie un code. Renvoie le code seulement en mode démonstration (affiché à l'écran)."""
    if user.get("free_blocked"):
        raise VerifyError("Un compte gratuit a déjà été créé sur cet appareil.")
    if channel == "whatsapp":
        target = clean_phone(target)
        if not 8 <= len(target) <= 15:
            raise VerifyError("Entrez votre numéro WhatsApp complet, avec l'indicatif du pays (ex. 225 07 00 00 00 00).")
    elif channel == "email":
        target = user["email"]
    else:
        raise VerifyError("Choisissez WhatsApp ou e-mail.")
    if _already_used(target, user["id"]):
        raise VerifyError(_used_message(channel))
    recent = db.q1("SELECT COUNT(*) AS n FROM verification_codes WHERE user_id=? AND created_at > ?",
                   (user["id"], db.now() - 3600))["n"]
    if recent >= MAX_CODES_PER_HOUR:
        raise VerifyError("Trop de codes demandés. Réessayez dans une heure.")
    code = f"{secrets.randbelow(10**6):06d}"
    db.ex("DELETE FROM verification_codes WHERE user_id=? AND expires_at < ?", (user["id"], db.now()))
    db.ex("INSERT INTO verification_codes (user_id, channel, target, code_hash, expires_at, created_at)"
          " VALUES (?, ?, ?, ?, ?, ?)", (user["id"], channel, target, _hash(code), db.now() + CODE_TTL, db.now()))
    text = f"Votre code {settings.brand_name} : {code}. Il expire dans 10 minutes. Ne le partagez avec personne."
    if channel == "whatsapp":
        if settings.mock_providers or not settings.whatsapp_token:
            log.info("[simulation WhatsApp → %s] code envoyé", target)
            return code if settings.mock_providers else _no_whatsapp()
        from bot_whatsapp.whatsapp import WhatsAppClient, WhatsAppError
        wa = WhatsAppClient(settings)
        try:
            if settings.whatsapp_otp_template:
                wa.send_otp(target, code, settings.whatsapp_otp_template, settings.whatsapp_otp_lang)
            else:
                wa.send_text(target, text)
        except WhatsAppError as exc:
            log.warning("Code WhatsApp non envoyé à %s : %s", target, exc)
            raise VerifyError("Le code n'a pas pu partir sur WhatsApp. Vérifiez le numéro ou recevez-le par e-mail.") from exc
        return None
    automations.send_mail(target, f"Votre code {settings.brand_name} : {code}", text,
                          f"<p style='font-family:Arial,sans-serif'>Votre code {settings.brand_name} :</p>"
                          f"<p style='font-family:Arial,sans-serif;font-size:28px;letter-spacing:6px;color:#33389A'>"
                          f"<b>{code}</b></p><p style='font-family:Arial,sans-serif;color:#6e7287'>"
                          "Il expire dans 10 minutes. Ne le partagez avec personne.</p>")
    return code if settings.mock_providers else None


def _no_whatsapp() -> None:
    raise VerifyError("L'envoi par WhatsApp n'est pas encore branché. Recevez le code par e-mail.")


def check_code(user: dict, code: str) -> str:
    """Valide le code et active le forfait gratuit. Renvoie le canal utilisé."""
    row = db.q1("SELECT * FROM verification_codes WHERE user_id=? AND expires_at > ? ORDER BY id DESC LIMIT 1",
                (user["id"], db.now()))
    if not row:
        raise VerifyError("Ce code a expiré. Demandez-en un nouveau.")
    if row["attempts"] >= MAX_ATTEMPTS:
        raise VerifyError("Trop d'essais. Demandez un nouveau code.")
    db.ex("UPDATE verification_codes SET attempts=attempts+1 WHERE id=?", (row["id"],))
    if not hmac.compare_digest(row["code_hash"], _hash(re.sub(r"\D", "", code or ""))):
        raise VerifyError("Code incorrect.")
    if _already_used(row["target"], user["id"]):
        raise VerifyError(_used_message(row["channel"]))
    db.ex("UPDATE users SET verified_at=?, verify_channel=?, verify_target=? WHERE id=?",
          (db.now(), row["channel"], row["target"], user["id"]))
    if row["channel"] == "whatsapp" and not user.get("phone") and \
            not db.q1("SELECT 1 FROM users WHERE phone=? AND id != ?", (row["target"], user["id"])):
        db.ex("UPDATE users SET phone=? WHERE id=?", (row["target"], user["id"]))
    db.ex("DELETE FROM verification_codes WHERE user_id=?", (user["id"],))
    return row["channel"]


def _already_used(target: str, user_id: int) -> bool:
    return bool(db.q1("SELECT 1 FROM users WHERE verify_target=? AND verified_at IS NOT NULL AND id != ?",
                      (target, user_id)))


def _used_message(channel: str) -> str:
    what = "Ce numéro" if channel == "whatsapp" else "Cette adresse"
    return f"{what} a déjà servi à activer un forfait gratuit. Vous pouvez choisir un forfait payant."
