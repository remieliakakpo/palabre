"""Comptes, mots de passe, quotas du forfait, droits d'accès aux réunions."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets

from fastapi import HTTPException, Request

from . import billing, db
from .config import settings


class QuotaError(Exception):
    def __init__(self, what: str):
        self.what = what


# ------------------------------------------------------------------ mots de passe et comptes

def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${h.hex()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, salt, h = stored.split("$")
    except ValueError:
        return False
    test = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return hmac.compare_digest(test.hex(), h)


def create_user(email: str, name: str, password: str, language: str = "fr", referral: str | None = None) -> int:
    email = email.strip().lower()
    if db.q1("SELECT 1 FROM users WHERE email=?", (email,)):
        raise ValueError("Un compte existe déjà avec cette adresse.")
    if len(password) < 8:
        raise ValueError("Le mot de passe doit faire au moins 8 caractères.")
    uid = db.ex("INSERT INTO users (email, name, password_hash, language, api_token, referral_code, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (email, name.strip() or email.split("@")[0], hash_password(password), language,
                 secrets.token_urlsafe(24), secrets.token_urlsafe(6), db.now()))
    # Parrainage : chaque invitation acceptée donne +5 réunions et +1 crédit IA par mois au parrain.
    if referral:
        ref = db.q1("SELECT id FROM users WHERE referral_code=?", (referral,))
        if ref:
            db.ex("INSERT INTO referrals (referrer_id, email, status, created_at) VALUES (?, ?, 'accepted', ?)",
                  (ref["id"], email, db.now()))
            db.ex("UPDATE referrals SET status='accepted' WHERE referrer_id=? AND email=?", (ref["id"], email))
            db.ex("UPDATE users SET bonus_meetings=bonus_meetings+5, bonus_credits=bonus_credits+1 WHERE id=?", (ref["id"],))
    # Invitation d'équipe en attente
    inv = db.q1("SELECT * FROM team_invites WHERE email=?", (email,))
    if inv:
        db.ex("UPDATE users SET team_id=?, team_role='member' WHERE id=?", (inv["team_id"], uid))
        db.ex("DELETE FROM team_invites WHERE id=?", (inv["id"],))
    seed_prompts(uid)
    return uid


def seed_prompts(uid: int) -> None:
    for group, title, prompt in [
        ("Ventes", "Qualification du prospect", "Résume les besoins, le budget, les décideurs et le calendrier du prospect."),
        ("Ventes", "Objections", "Liste les objections du client et propose une réponse à chacune."),
        ("Direction", "Procès-verbal de comité", "Rédige le procès-verbal : sujets abordés, positions de chacun, décisions, responsables et échéances."),
        ("Gestion de projet", "Point d'avancement", "Pour chaque projet ou lot : avancement, blocages, prochaines étapes, responsable."),
        ("Ressources humaines", "Synthèse d'entretien", "Synthétise l'entretien : parcours, points forts, points de vigilance, attentes."),
    ]:
        db.ex("INSERT INTO prompts (user_id, group_name, title, prompt, created_at) VALUES (?, ?, ?, ?, ?)",
              (uid, group, title, prompt, db.now()))


# Champs du compte recopiés dans le cookie de session (signé). Sur un hébergement sans disque partagé
# (Vercel), chaque requête peut tomber sur une instance qui ne connaît pas encore le compte : on le recrée
# alors à partir du cookie, au lieu de renvoyer vers la page de connexion. Le mot de passe n'y figure pas.
_SNAP_FIELDS = ("email", "name", "phone", "language", "voice", "plan", "plan_until", "api_token", "referral_code",
                "bonus_meetings", "bonus_credits", "settings_json", "created_at",
                "verified_at", "verify_channel", "verify_target", "device_fp", "device_id", "free_blocked")


def remember(request: Request, user: dict) -> None:
    """À appeler après une inscription, une connexion ou une modification du profil."""
    request.session["uid"] = user["id"]
    request.session["u"] = {k: user.get(k) for k in _SNAP_FIELDS}


def _restore(snap: dict) -> dict | None:
    email = (snap.get("email") or "").strip().lower()
    if not email:
        return None
    row = db.q1("SELECT * FROM users WHERE email=?", (email,))
    if row:
        return row
    values = {k: snap.get(k) for k in _SNAP_FIELDS}
    values["email"] = email
    values["name"] = values.get("name") or email.split("@")[0]
    for unique in ("api_token", "referral_code"):  # évite un conflit avec un autre compte de cette instance
        if values.get(unique) and db.q1(f"SELECT 1 FROM users WHERE {unique}=?", (values[unique],)):
            values[unique] = secrets.token_urlsafe(24 if unique == "api_token" else 6)
    if "verified_at" not in snap:  # cookie d'avant la vérification : compte ancien, déjà actif
        values["verified_at"] = values.get("created_at") or db.now()
    values["password_hash"] = "restaure$$"  # aucun mot de passe ne correspond : la session seule fait foi
    cols = list(values)
    uid = db.ex(f"INSERT INTO users ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                tuple(values[c] for c in cols))
    seed_prompts(uid)
    return db.q1("SELECT * FROM users WHERE id=?", (uid,))


def current_user(request: Request) -> dict | None:
    uid = request.session.get("uid")
    snap = request.session.get("u") or {}
    if uid:
        row = db.q1("SELECT * FROM users WHERE id=?", (uid,))
        # On vérifie l'adresse : sur une autre instance, ce numéro peut appartenir à quelqu'un d'autre.
        if row and (not snap or row["email"] == snap.get("email")):
            if not snap:
                remember(request, row)
            return row
    if snap:
        row = _restore(snap)
        if row:
            request.session["uid"] = row["id"]
            return row
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):  # extension navigateur
        return db.q1("SELECT * FROM users WHERE api_token=?", (auth[7:].strip(),))
    return None


def require_user(request: Request) -> dict:
    user = current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Connexion requise")
    return user


# ------------------------------------------------------------------ quotas

def limits(user: dict) -> dict:
    plan = billing.effective_plan(user)
    if plan == "free" and (not user.get("verified_at") or user.get("free_blocked")):
        # Forfait gratuit pas encore activé par un code (WhatsApp ou e-mail), ou refusé sur cet appareil.
        return {"plan": plan, "meetings": 0, "credits": 0, "locked": True}
    if plan == "free":
        return {"plan": plan, "meetings": settings.free_meetings + (user["bonus_meetings"] or 0),
                "credits": settings.free_ai_credits + (user["bonus_credits"] or 0)}
    return {"plan": plan, "meetings": None, "credits": billing.AI_CREDITS.get(plan)}


def usage(user: dict) -> dict:
    row = db.q1("SELECT * FROM usage WHERE user_id=? AND month=?", (user["id"], db.month_key()))
    return {"meetings": row["meetings"] if row else 0, "credits": row["ai_credits"] if row else 0}


def _bump(user: dict, col: str) -> None:
    db.ex("INSERT OR IGNORE INTO usage (user_id, month) VALUES (?, ?)", (user["id"], db.month_key()))
    db.ex(f"UPDATE usage SET {col}={col}+1 WHERE user_id=? AND month=?", (user["id"], db.month_key()))


def use_meeting(user: dict) -> None:
    lim, use = limits(user), usage(user)
    if lim["meetings"] is not None and use["meetings"] >= lim["meetings"]:
        raise QuotaError("meetings")
    _bump(user, "meetings")


def use_credit(user: dict) -> None:
    lim, use = limits(user), usage(user)
    if lim["credits"] is not None and use["credits"] >= lim["credits"]:
        raise QuotaError("credits")
    _bump(user, "ai_credits")


# ------------------------------------------------------------------ droits sur une réunion

def team_user_ids(user: dict) -> list[int]:
    if not user["team_id"]:
        return [user["id"]]
    return [r["id"] for r in db.q("SELECT id FROM users WHERE team_id=?", (user["team_id"],))]


def meeting_access(user: dict | None, meeting_id: int, token: str | None = None) -> tuple[dict, str]:
    """Renvoie (réunion, rôle) avec rôle = owner | editor | viewer. Lève 404 sinon."""
    m = db.q1("SELECT * FROM meetings WHERE id=?", (meeting_id,))
    if not m:
        raise HTTPException(404, "Réunion introuvable")
    if user and m["user_id"] == user["id"]:
        return m, "owner"
    if token and m["share_token"] and hmac.compare_digest(token, m["share_token"]) and m["share_mode"] == "link":
        return m, "viewer"
    if user:
        if db.q1("SELECT 1 FROM shares WHERE meeting_id=? AND email=?", (meeting_id, user["email"])):
            return m, "viewer"
        sp = db.q1("SELECT s.* FROM space_meetings sm JOIN spaces s ON s.id=sm.space_id "
                   "LEFT JOIN space_members mb ON mb.space_id=s.id "
                   "WHERE sm.meeting_id=? AND (s.owner_id=? OR mb.email=?) LIMIT 1",
                   (meeting_id, user["id"], user["email"]))
        if sp:
            return m, "editor" if sp["members_can_manage"] or sp["owner_id"] == user["id"] else "viewer"
        if not m["private"] and user["team_id"]:
            owner = db.q1("SELECT team_id FROM users WHERE id=?", (m["user_id"],))
            if owner and owner["team_id"] == user["team_id"] and \
                    db.q1("SELECT 1 FROM space_meetings sm JOIN spaces s ON s.id=sm.space_id "
                          "WHERE sm.meeting_id=? AND s.visibility='team'", (meeting_id,)):
                return m, "viewer"
    raise HTTPException(404, "Réunion introuvable")
