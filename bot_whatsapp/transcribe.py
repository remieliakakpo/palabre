"""Transcription de la parole (français et anglais, accents africains)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import httpx

from .config import Settings


@dataclass
class Transcript:
    text: str
    language: str | None  # "fr", "en"… si le fournisseur la détecte


class TranscriptionError(RuntimeError):
    pass


def _openai(chunk: Path, s: Settings, prompt: str) -> Transcript:
    with chunk.open("rb") as fh:
        resp = httpx.post(
            "https://api.openai.com/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {s.openai_api_key}"},
            data={"model": s.openai_stt_model, "response_format": "json", "prompt": prompt},
            files={"file": (chunk.name, fh, "audio/mpeg")},
            timeout=300,
        )
    if resp.status_code != 200:
        raise TranscriptionError(f"OpenAI {resp.status_code}: {resp.text[:300]}")
    body = resp.json()
    return Transcript(text=body.get("text", "").strip(), language=body.get("language"))


def _deepgram(chunk: Path, s: Settings, prompt: str) -> Transcript:
    resp = httpx.post(
        "https://api.deepgram.com/v1/listen",
        params={"model": s.deepgram_model, "detect_language": "true",
                "smart_format": "true", "punctuate": "true"},
        headers={"Authorization": f"Token {s.deepgram_api_key}", "Content-Type": "audio/mpeg"},
        content=chunk.read_bytes(),
        timeout=300,
    )
    if resp.status_code != 200:
        raise TranscriptionError(f"Deepgram {resp.status_code}: {resp.text[:300]}")
    channel = resp.json()["results"]["channels"][0]
    return Transcript(
        text=channel["alternatives"][0].get("transcript", "").strip(),
        language=channel.get("detected_language"),
    )


MOCK_TEXT = (
    "Bonjour à tous. Merci d'être venus pour cette réunion de chantier. "
    "Aminata, tu confirmes que le ciment arrive jeudi ? Oui, le fournisseur a promis jeudi matin. "
    "Très bien. On décide donc de couler la dalle vendredi. Koffi, tu prépares l'équipe pour vendredi sept heures. "
    "Il reste la question du budget pour l'électricité, on n'a pas encore le devis. "
    "Moussa, tu relances l'électricien avant mercredi."
)


def transcribe(chunks: list[Path], s: Settings) -> Transcript:
    if s.mock_providers:
        return Transcript(text=MOCK_TEXT, language="fr")
    # Le "prompt" aide le modèle sur le style et les noms propres (lexique à enrichir).
    prompt = "Réunion professionnelle en Afrique, en français ou en anglais. Meeting in Africa."
    fn = _deepgram if s.stt_provider == "deepgram" else _openai
    parts = [fn(c, s, prompt) for c in chunks]
    text = "\n".join(p.text for p in parts if p.text)
    language = next((p.language for p in parts if p.language), None)
    return Transcript(text=text, language=language)
