"""Configuration lue depuis les variables d'environnement (fichier .env possible)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    """Charge un fichier .env simple (CLE=valeur) sans dépendance externe."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, "1" if default else "0").lower() in {"1", "true", "yes", "oui"}


@dataclass
class Settings:
    # WhatsApp Business Cloud API (Meta)
    whatsapp_token: str = field(default_factory=lambda: os.getenv("WHATSAPP_TOKEN", ""))
    whatsapp_phone_number_id: str = field(default_factory=lambda: os.getenv("WHATSAPP_PHONE_NUMBER_ID", ""))
    whatsapp_verify_token: str = field(default_factory=lambda: os.getenv("WHATSAPP_VERIFY_TOKEN", ""))
    whatsapp_app_secret: str = field(default_factory=lambda: os.getenv("WHATSAPP_APP_SECRET", ""))
    graph_api_version: str = field(default_factory=lambda: os.getenv("GRAPH_API_VERSION", "v21.0"))
    # Certains comptes n'acceptent pas encore le champ "voice": on réessaie sans si besoin.
    whatsapp_voice_flag: bool = field(default_factory=lambda: _bool("WHATSAPP_VOICE_FLAG", True))

    # Rapport (Claude)
    anthropic_api_key: str = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", ""))
    report_model: str = field(default_factory=lambda: os.getenv("REPORT_MODEL", "claude-opus-5-5"))
    report_effort: str = field(default_factory=lambda: os.getenv("REPORT_EFFORT", "medium"))

    # Transcription
    stt_provider: str = field(default_factory=lambda: os.getenv("STT_PROVIDER", "openai"))  # openai | deepgram
    openai_api_key: str = field(default_factory=lambda: os.getenv("OPENAI_API_KEY", ""))
    openai_stt_model: str = field(default_factory=lambda: os.getenv("OPENAI_STT_MODEL", "gpt-4o-transcribe"))
    deepgram_api_key: str = field(default_factory=lambda: os.getenv("DEEPGRAM_API_KEY", ""))
    deepgram_model: str = field(default_factory=lambda: os.getenv("DEEPGRAM_MODEL", "nova-3"))

    # Voix (synthèse)
    tts_provider: str = field(default_factory=lambda: os.getenv("TTS_PROVIDER", ""))  # elevenlabs | openai ("" = auto)
    elevenlabs_api_key: str = field(default_factory=lambda: os.getenv("ELEVENLABS_API_KEY", ""))
    elevenlabs_model: str = field(default_factory=lambda: os.getenv("ELEVENLABS_MODEL", "eleven_multilingual_v2"))
    elevenlabs_voice_female: str = field(default_factory=lambda: os.getenv("ELEVENLABS_VOICE_FEMALE", ""))
    elevenlabs_voice_male: str = field(default_factory=lambda: os.getenv("ELEVENLABS_VOICE_MALE", ""))
    openai_tts_model: str = field(default_factory=lambda: os.getenv("OPENAI_TTS_MODEL", "gpt-4o-mini-tts"))
    openai_voice_female: str = field(default_factory=lambda: os.getenv("OPENAI_VOICE_FEMALE", "nova"))
    openai_voice_male: str = field(default_factory=lambda: os.getenv("OPENAI_VOICE_MALE", "onyx"))

    # Divers
    mock_providers: bool = field(default_factory=lambda: _bool("MOCK_PROVIDERS", False))
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("DATA_DIR", "./data")))
    default_language: str = field(default_factory=lambda: os.getenv("DEFAULT_LANGUAGE", "auto"))  # auto | fr | en
    default_voice: str = field(default_factory=lambda: os.getenv("DEFAULT_VOICE", "female"))  # female | male
    max_audio_minutes: int = field(default_factory=lambda: int(os.getenv("MAX_AUDIO_MINUTES", "120")))

    @property
    def resolved_tts_provider(self) -> str:
        if self.tts_provider:
            return self.tts_provider
        return "elevenlabs" if self.elevenlabs_api_key else "openai"

    def missing_keys(self) -> list[str]:
        """Liste les clés manquantes pour fonctionner en mode réel."""
        if self.mock_providers:
            return []
        missing = []
        for name in ("whatsapp_token", "whatsapp_phone_number_id", "whatsapp_verify_token", "anthropic_api_key"):
            if not getattr(self, name):
                missing.append(name.upper())
        if self.stt_provider == "openai" and not self.openai_api_key:
            missing.append("OPENAI_API_KEY")
        if self.stt_provider == "deepgram" and not self.deepgram_api_key:
            missing.append("DEEPGRAM_API_KEY")
        tts = self.resolved_tts_provider
        if tts == "openai" and not self.openai_api_key and "OPENAI_API_KEY" not in missing:
            missing.append("OPENAI_API_KEY")
        if tts == "elevenlabs" and not (self.elevenlabs_voice_female and self.elevenlabs_voice_male):
            missing.append("ELEVENLABS_VOICE_FEMALE / ELEVENLABS_VOICE_MALE")
        return missing


settings = Settings()
