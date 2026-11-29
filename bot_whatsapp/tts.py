"""Synthèse vocale naturelle (voix masculine ou féminine)."""
from __future__ import annotations

from pathlib import Path

import httpx

from . import audio
from .config import Settings


class TTSError(RuntimeError):
    pass


OPENAI_INSTRUCTIONS = {
    "fr": ("Parle en français, d'une voix chaleureuse et posée, comme une collègue qui fait le point "
           "à l'oral. Rythme naturel, petites pauses entre les idées, jamais robotique."),
    "en": ("Speak in English with a warm, calm voice, like a colleague giving a quick spoken update. "
           "Natural rhythm, short pauses between ideas, never robotic."),
}


def _elevenlabs(text: str, voice: str, s: Settings, out_mp3: Path) -> None:
    voice_id = s.elevenlabs_voice_male if voice == "male" else s.elevenlabs_voice_female
    resp = httpx.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
        params={"output_format": "mp3_44100_128"},
        headers={"xi-api-key": s.elevenlabs_api_key, "Content-Type": "application/json"},
        json={
            "text": text,
            "model_id": s.elevenlabs_model,
            "voice_settings": {"stability": 0.45, "similarity_boost": 0.8, "style": 0.2,
                               "use_speaker_boost": True},
        },
        timeout=180,
    )
    if resp.status_code != 200:
        raise TTSError(f"ElevenLabs {resp.status_code}: {resp.text[:300]}")
    out_mp3.write_bytes(resp.content)


def _openai(text: str, voice: str, language: str, s: Settings, out_mp3: Path) -> None:
    resp = httpx.post(
        "https://api.openai.com/v1/audio/speech",
        headers={"Authorization": f"Bearer {s.openai_api_key}"},
        json={
            "model": s.openai_tts_model,
            "voice": s.openai_voice_male if voice == "male" else s.openai_voice_female,
            "input": text,
            "instructions": OPENAI_INSTRUCTIONS.get(language, OPENAI_INSTRUCTIONS["fr"]),
            "response_format": "mp3",
        },
        timeout=180,
    )
    if resp.status_code != 200:
        raise TTSError(f"OpenAI TTS {resp.status_code}: {resp.text[:300]}")
    out_mp3.write_bytes(resp.content)


def synthesize(text: str, voice: str, language: str, s: Settings, workdir: Path) -> Path:
    """Renvoie le chemin d'un fichier OGG/Opus prêt à envoyer en note vocale."""
    workdir.mkdir(parents=True, exist_ok=True)
    mp3 = workdir / "voice.mp3"
    if s.mock_providers:
        audio.make_test_tone(mp3)
    elif s.resolved_tts_provider == "elevenlabs":
        _elevenlabs(text, voice, s, mp3)
    else:
        _openai(text, voice, language, s, mp3)
    return audio.to_whatsapp_voice(mp3, workdir / "voice.ogg")
