"""Réglages de la plateforme web. Les clés partagées avec le bot WhatsApp viennent de bot_whatsapp.config."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from bot_whatsapp.config import Settings as BotSettings  # charge aussi le fichier .env


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default)


@dataclass
class Settings(BotSettings):
    # Marque : le nom et la signature sont modifiables sans toucher au code.
    brand_name: str = field(default_factory=lambda: _env("BRAND_NAME", "Palabre"))
    brand_tagline: str = field(default_factory=lambda: _env(
        "BRAND_TAGLINE", "Vos réunions, transcrites, résumées et lues à voix haute."))
    base_url: str = field(default_factory=lambda: _env("BASE_URL", "http://localhost:8000").rstrip("/"))
    secret_key: str = field(default_factory=lambda: _env("SECRET_KEY", "dev-secret-a-changer"))
    database_path: Path = field(default_factory=lambda: Path(
        _env("DATABASE_PATH") or str(Path(_env("DATA_DIR", "./data")) / "plateforme.sqlite3")))
    workers: int = field(default_factory=lambda: int(_env("WORKERS", "3")))

    # Transcription avec qui-parle-quand (diarisation)
    openai_diarize_model: str = field(default_factory=lambda: _env("OPENAI_DIARIZE_MODEL", "gpt-4o-transcribe-diarize"))
    live_chunk_seconds: int = field(default_factory=lambda: int(_env("LIVE_CHUNK_SECONDS", "15")))

    # Robot qui rejoint les réunions Zoom / Meet / Teams (Recall.ai)
    recall_api_key: str = field(default_factory=lambda: _env("RECALL_API_KEY"))
    recall_region: str = field(default_factory=lambda: _env("RECALL_REGION", "us-west-2"))

    # Courriel (envoi des résumés, invitations, partages)
    smtp_host: str = field(default_factory=lambda: _env("SMTP_HOST"))
    smtp_port: int = field(default_factory=lambda: int(_env("SMTP_PORT", "587")))
    smtp_user: str = field(default_factory=lambda: _env("SMTP_USER"))
    smtp_password: str = field(default_factory=lambda: _env("SMTP_PASSWORD"))
    mail_from: str = field(default_factory=lambda: _env("MAIL_FROM", "no-reply@example.com"))

    # Paiements
    pawapay_token: str = field(default_factory=lambda: _env("PAWAPAY_API_TOKEN"))
    pawapay_base: str = field(default_factory=lambda: _env("PAWAPAY_BASE_URL", "https://api.sandbox.pawapay.io"))
    cinetpay_apikey: str = field(default_factory=lambda: _env("CINETPAY_API_KEY"))
    cinetpay_site_id: str = field(default_factory=lambda: _env("CINETPAY_SITE_ID"))
    flutterwave_secret: str = field(default_factory=lambda: _env("FLUTTERWAVE_SECRET_KEY"))
    paystack_secret: str = field(default_factory=lambda: _env("PAYSTACK_SECRET_KEY"))

    # Quotas du forfait gratuit (par mois)
    free_meetings: int = field(default_factory=lambda: int(_env("FREE_MEETINGS_PER_MONTH", "10")))
    free_ai_credits: int = field(default_factory=lambda: int(_env("FREE_AI_CREDITS_PER_MONTH", "5")))
    # Code d'activation du forfait gratuit par WhatsApp : modèle de message « authentification » validé par Meta
    # (nom du modèle, langue). Sans modèle, le code part en message simple (ne marche que si la personne a
    # écrit au numéro dans les dernières 24 h).
    whatsapp_otp_template: str = field(default_factory=lambda: _env("WHATSAPP_OTP_TEMPLATE"))
    whatsapp_otp_lang: str = field(default_factory=lambda: _env("WHATSAPP_OTP_LANG", "fr"))

    @property
    def mock_payments(self) -> bool:
        return self.mock_providers or not any(
            (self.pawapay_token, self.cinetpay_apikey, self.flutterwave_secret, self.paystack_secret))

    def platform_status(self) -> dict:
        """Ce qui est branché ou non, affiché dans Paramètres > Intégrations et sur /sante."""
        return {
            "simulation": self.mock_providers,
            "transcription": bool(self.openai_api_key or self.deepgram_api_key) or self.mock_providers,
            "ia": bool(self.anthropic_api_key) or self.mock_providers,
            "voix": bool(self.elevenlabs_api_key or self.openai_api_key) or self.mock_providers,
            "whatsapp": bool(self.whatsapp_token and self.whatsapp_phone_number_id),
            "robot_reunion": bool(self.recall_api_key),
            "courriel": bool(self.smtp_host),
            "mobile_money": bool(self.pawapay_token or self.cinetpay_apikey),
            "carte": bool(self.flutterwave_secret or self.paystack_secret),
        }


settings = Settings()
