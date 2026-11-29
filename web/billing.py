"""Forfaits et paiements : Mobile Money (PawaPay, CinetPay) et carte (Flutterwave, Paystack).

Principe de sécurité : un retour ou un webhook ne suffit jamais à activer un forfait. On revérifie
toujours le paiement auprès du prestataire (verify) avant d'activer.
"""
from __future__ import annotations

import math
import uuid

import httpx

from . import db
from .config import settings

PLANS = {
    "free": {"name": "Gratuit", "usd_month": 0, "seats": "1 utilisateur",
             "features": ["{m} réunions par mois", "{c} crédits IA par mois", "Rapport lu à voix haute",
                          "Bot WhatsApp", "Partage et export des transcriptions"]},
    "pro": {"name": "Pro", "usd_month": 8, "seats": "1 utilisateur",
            "features": ["Réunions illimitées", "50 crédits IA par mois", "Robot de réunion Zoom, Meet, Teams",
                         "Enregistrements jusqu'à 4 h", "Toutes les voix"]},
    "team": {"name": "Équipe", "usd_month": 15, "seats": "par utilisateur, 2 à 50", "popular": True,
             "features": ["Tout le forfait Pro", "Crédits IA illimités", "Espaces d'équipe et transcriptions partagées",
                          "Flux de travail et automatisations", "Invites IA d'équipe", "Assistance prioritaire"]},
    "business": {"name": "Entreprise", "usd_month": 30, "seats": "par utilisateur, plus de 50",
                 "features": ["Tout le forfait Équipe", "Authentification unique (SSO)", "Conservation des données sur mesure",
                              "Rapports d'utilisation et d'administration", "Hébergement des données en Afrique (sur demande)",
                              "Responsable de compte dédié"]},
}
AI_CREDITS = {"free": None, "pro": 50, "team": None, "business": None}  # None pour free = settings.free_ai_credits
ANNUAL_DISCOUNT = 0.25

# Pays → (devise, taux indicatif pour 1 USD, opérateurs Mobile Money). Taux à mettre à jour avant le lancement.
COUNTRIES = {
    "CIV": ("Côte d'Ivoire", "XOF", 600, "Orange Money, MTN MoMo, Moov Money, Wave"),
    "SEN": ("Sénégal", "XOF", 600, "Orange Money, Wave, Free Money"),
    "BEN": ("Bénin", "XOF", 600, "MTN MoMo, Moov Money"),
    "TGO": ("Togo", "XOF", 600, "T-Money, Moov Money"),
    "BFA": ("Burkina Faso", "XOF", 600, "Orange Money, Moov Money"),
    "MLI": ("Mali", "XOF", 600, "Orange Money, Moov Money"),
    "CMR": ("Cameroun", "XAF", 600, "MTN MoMo, Orange Money"),
    "GAB": ("Gabon", "XAF", 600, "Airtel Money, Moov Money"),
    "COG": ("Congo", "XAF", 600, "MTN MoMo, Airtel Money"),
    "COD": ("RD Congo", "CDF", 2800, "M-Pesa, Orange Money, Airtel Money"),
    "GIN": ("Guinée", "GNF", 8600, "Orange Money, MTN MoMo"),
    "RWA": ("Rwanda", "RWF", 1400, "MTN MoMo, Airtel Money"),
    "KEN": ("Kenya", "KES", 130, "M-Pesa, Airtel Money"),
    "TZA": ("Tanzanie", "TZS", 2600, "M-Pesa, Tigo Pesa, Airtel Money"),
    "UGA": ("Ouganda", "UGX", 3700, "MTN MoMo, Airtel Money"),
    "GHA": ("Ghana", "GHS", 15, "MTN MoMo, Telecel Cash, AirtelTigo"),
    "NGA": ("Nigeria", "NGN", 1600, "Opay, Paga (carte et virement conseillés)"),
    "ZMB": ("Zambie", "ZMW", 27, "MTN MoMo, Airtel Money"),
    "ZAF": ("Afrique du Sud", "ZAR", 18, "Carte bancaire"),
    "MAR": ("Maroc", "MAD", 10, "Carte bancaire"),
    "OTHER": ("Autre pays", "USD", 1, "Carte bancaire"),
}

PROVIDERS = {
    "pawapay": {"label": "Mobile Money (PawaPay)", "kind": "mobile_money"},
    "cinetpay": {"label": "Mobile Money (CinetPay)", "kind": "mobile_money"},
    "flutterwave": {"label": "Carte ou Mobile Money (Flutterwave)", "kind": "card"},
    "paystack": {"label": "Carte bancaire (Paystack)", "kind": "card"},
}


class PaymentError(RuntimeError):
    pass


def price(plan: str, period: str, country: str, seats: int = 1) -> tuple[float, str]:
    usd = PLANS[plan]["usd_month"] * seats
    if period == "year":
        usd = usd * 12 * (1 - ANNUAL_DISCOUNT)
    _, currency, rate, _ = COUNTRIES.get(country, COUNTRIES["OTHER"])
    amount = usd * rate
    if currency in ("XOF", "XAF", "CDF", "GNF", "RWF", "TZS", "UGX", "NGN", "KES"):
        amount = math.ceil(amount / 100) * 100  # montants ronds, sans centimes
    else:
        amount = round(amount, 2)
    return amount, currency


def available_providers() -> list[str]:
    if settings.mock_payments:
        return list(PROVIDERS)
    out = []
    if settings.pawapay_token:
        out.append("pawapay")
    if settings.cinetpay_apikey and settings.cinetpay_site_id:
        out.append("cinetpay")
    if settings.flutterwave_secret:
        out.append("flutterwave")
    if settings.paystack_secret:
        out.append("paystack")
    return out


def start_checkout(user: dict, plan: str, period: str, country: str, provider: str, seats: int = 1,
                   phone: str = "") -> str:
    """Crée le paiement et renvoie l'adresse de la page de paiement du prestataire."""
    if plan not in ("pro", "team", "business") or period not in ("month", "year"):
        raise PaymentError("Forfait inconnu.")
    seats = max(1, min(int(seats or 1), 500)) if plan != "pro" else 1
    amount, currency = price(plan, period, country, seats)
    ref = f"PAL-{uuid.uuid4().hex[:16]}" if provider != "pawapay" else str(uuid.uuid4())
    db.ex("INSERT INTO payments (user_id, provider, plan, period, seats, amount, currency, status, reference, created_at)"
          " VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
          (user["id"], provider, plan, period, seats, amount, currency, ref, db.now()))
    return_url = f"{settings.base_url}/paiement/retour?ref={ref}"
    label = f"{settings.brand_name} {PLANS[plan]['name']}"

    if settings.mock_payments:
        return f"{settings.base_url}/paiement/simulation?ref={ref}"

    if provider == "pawapay":
        r = httpx.post(f"{settings.pawapay_base}/v1/widget/sessions",
                       headers={"Authorization": f"Bearer {settings.pawapay_token}"},
                       json={"depositId": ref, "returnUrl": return_url, "amount": f"{amount:g}",
                             "country": country, "reason": label[:50], "statementDescription": settings.brand_name[:22],
                             "language": "FR" if user["language"] == "fr" else "EN",
                             **({"msisdn": phone} if phone else {})}, timeout=30)
        _ok(r, "PawaPay")
        return r.json()["redirectUrl"]
    if provider == "cinetpay":
        r = httpx.post("https://api-checkout.cinetpay.com/v2/payment",
                       json={"apikey": settings.cinetpay_apikey, "site_id": settings.cinetpay_site_id,
                             "transaction_id": ref, "amount": int(amount), "currency": currency,
                             "description": label, "notify_url": f"{settings.base_url}/webhooks/paiement/cinetpay",
                             "return_url": return_url, "channels": "ALL", "lang": user["language"]}, timeout=30)
        _ok(r, "CinetPay")
        return r.json()["data"]["payment_url"]
    if provider == "flutterwave":
        r = httpx.post("https://api.flutterwave.com/v3/payments",
                       headers={"Authorization": f"Bearer {settings.flutterwave_secret}"},
                       json={"tx_ref": ref, "amount": amount, "currency": currency, "redirect_url": return_url,
                             "customer": {"email": user["email"], "name": user["name"]},
                             "customizations": {"title": label}}, timeout=30)
        _ok(r, "Flutterwave")
        return r.json()["data"]["link"]
    if provider == "paystack":
        r = httpx.post("https://api.paystack.co/transaction/initialize",
                       headers={"Authorization": f"Bearer {settings.paystack_secret}"},
                       json={"email": user["email"], "amount": int(round(amount * 100)), "currency": currency,
                             "reference": ref, "callback_url": return_url}, timeout=30)
        _ok(r, "Paystack")
        return r.json()["data"]["authorization_url"]
    raise PaymentError("Moyen de paiement inconnu.")


def _ok(r: httpx.Response, name: str) -> None:
    if r.status_code >= 300:
        raise PaymentError(f"{name} a refusé la demande ({r.status_code}).")


def verify(ref: str) -> str:
    """Interroge le prestataire, active le forfait si payé. Renvoie le statut : paid | pending | failed."""
    p = db.q1("SELECT * FROM payments WHERE reference=?", (ref,))
    if not p:
        raise PaymentError("Paiement introuvable.")
    if p["status"] == "paid":
        return "paid"
    status = "pending"
    if settings.mock_payments:
        status = "pending"
    elif p["provider"] == "pawapay":
        r = httpx.get(f"{settings.pawapay_base}/deposits/{ref}",
                      headers={"Authorization": f"Bearer {settings.pawapay_token}"}, timeout=30)
        data = r.json() if r.status_code == 200 else []
        st = (data[0] if isinstance(data, list) and data else data if isinstance(data, dict) else {}).get("status", "")
        status = {"COMPLETED": "paid", "FAILED": "failed", "REJECTED": "failed"}.get(st, "pending")
    elif p["provider"] == "cinetpay":
        r = httpx.post("https://api-checkout.cinetpay.com/v2/payment/check",
                       json={"apikey": settings.cinetpay_apikey, "site_id": settings.cinetpay_site_id,
                             "transaction_id": ref}, timeout=30)
        st = (r.json().get("data") or {}).get("status", "")
        status = {"ACCEPTED": "paid", "REFUSED": "failed"}.get(st, "pending")
    elif p["provider"] == "flutterwave":
        r = httpx.get("https://api.flutterwave.com/v3/transactions/verify_by_reference",
                      params={"tx_ref": ref}, headers={"Authorization": f"Bearer {settings.flutterwave_secret}"}, timeout=30)
        d = r.json().get("data") or {}
        if d.get("status") == "successful" and float(d.get("amount", 0)) >= p["amount"] and d.get("currency") == p["currency"]:
            status = "paid"
        elif d.get("status") == "failed":
            status = "failed"
    elif p["provider"] == "paystack":
        r = httpx.get(f"https://api.paystack.co/transaction/verify/{ref}",
                      headers={"Authorization": f"Bearer {settings.paystack_secret}"}, timeout=30)
        d = r.json().get("data") or {}
        if d.get("status") == "success" and int(d.get("amount", 0)) >= int(round(p["amount"] * 100)):
            status = "paid"
        elif d.get("status") in ("failed", "abandoned"):
            status = "failed"
    if status == "paid":
        activate(p)
    elif status == "failed":
        db.ex("UPDATE payments SET status='failed' WHERE id=?", (p["id"],))
    return status


def activate(p: dict) -> None:
    days = 366 if p["period"] == "year" else 31
    user = db.q1("SELECT * FROM users WHERE id=?", (p["user_id"],))
    start = max(db.now(), user["plan_until"] or 0) if user["plan"] == p["plan"] else db.now()
    db.ex("UPDATE users SET plan=?, plan_until=? WHERE id=?", (p["plan"], start + days * 86400, p["user_id"]))
    db.ex("UPDATE payments SET status='paid' WHERE id=?", (p["id"],))
    if p["plan"] in ("team", "business") and not user["team_id"]:
        tid = db.ex("INSERT INTO teams (name, owner_id, created_at) VALUES (?, ?, ?)",
                    (f"Équipe de {user['name']}", user["id"], db.now()))
        db.ex("UPDATE users SET team_id=?, team_role='owner' WHERE id=?", (tid, user["id"]))


def effective_plan(user: dict) -> str:
    if user["plan"] != "free" and (user["plan_until"] or 0) < db.now():
        return "free"
    if user["plan"] == "free" and user["team_id"]:
        owner = db.q1("SELECT u.* FROM teams t JOIN users u ON u.id=t.owner_id WHERE t.id=?", (user["team_id"],))
        if owner and owner["id"] != user["id"]:
            return effective_plan(owner)
    return user["plan"]
