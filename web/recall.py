"""Robot de réunion (Recall.ai) : il rejoint Zoom, Google Meet ou Teams à partir d'un lien, enregistre,
puis la plateforme récupère la transcription (avec les vrais noms des participants) ou l'audio.

Documentation : https://docs.recall.ai — configurer le webhook « bot.done » vers {BASE_URL}/webhooks/recall.
"""
from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import time

import httpx

from . import db, engine
from .config import settings

log = logging.getLogger("plateforme.recall")


class RecallError(RuntimeError):
    pass


def _base() -> str:
    return f"https://{settings.recall_region}.recall.ai/api/v1"


def _headers() -> dict:
    return {"Authorization": f"Token {settings.recall_api_key}", "Content-Type": "application/json"}


def platform_of(url: str) -> str:
    u = url.lower()
    if "zoom." in u:
        return "zoom"
    if "meet.google." in u:
        return "meet"
    if "teams." in u or "teams.live" in u:
        return "teams"
    return "bot"


def send_bot(meeting_id: int, meeting_url: str, bot_name: str, join_at: float | None = None) -> str:
    """join_at (horodatage) : le robot est programmé et rejoint la réunion tout seul à l'heure prévue."""
    if settings.mock_providers or not settings.recall_api_key:
        bot_id = f"simulation-{meeting_id}"
        db.ex("UPDATE meetings SET bot_id=? WHERE id=?", (bot_id, meeting_id))
        if settings.mock_providers and join_at:
            return bot_id  # en simulation, la réunion prévue attend dans l'Agenda
        if settings.mock_providers:
            # En simulation, on « termine » tout de suite avec la transcription d'exemple.
            engine.submit(_mock_done, meeting_id)
            return bot_id
        raise RecallError("Le robot de réunion n'est pas encore configuré (clé RECALL_API_KEY manquante).")
    payload = {
        "meeting_url": meeting_url,
        "bot_name": bot_name[:100],
        "recording_config": {"transcript": {"provider": {"meeting_captions": {}}}},
        "metadata": {"meeting_id": str(meeting_id)},
    }
    if join_at:
        payload["join_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(join_at))
    r = httpx.post(f"{_base()}/bot/", headers=_headers(), timeout=30, json=payload)
    if r.status_code >= 300:
        raise RecallError(f"Le robot n'a pas pu être envoyé ({r.status_code}) : {r.text[:200]}")
    bot_id = r.json()["id"]
    db.ex("UPDATE meetings SET bot_id=? WHERE id=?", (bot_id, meeting_id))
    return bot_id


def _mock_done(meeting_id: int) -> None:
    segs, _ = engine.transcribe_file(Path("/dev/null"), 0)
    engine._store_segments(meeting_id, segs)
    db.ex("UPDATE meetings SET duration_s=? WHERE id=?", (segs[-1].start_s + 5, meeting_id))
    engine.finalize(meeting_id)


def on_bot_done(bot_id: str) -> None:
    """Appelé par le webhook : on relit le robot côté Recall (source fiable), puis on importe."""
    m = db.q1("SELECT * FROM meetings WHERE bot_id=?", (bot_id,))
    if not m or m["status"] == "ready":
        return
    r = httpx.get(f"{_base()}/bot/{bot_id}/", headers=_headers(), timeout=30)
    r.raise_for_status()
    bot = r.json()
    recordings = bot.get("recordings") or []
    shortcuts = (recordings[0].get("media_shortcuts") or {}) if recordings else {}
    transcript_url = (((shortcuts.get("transcript") or {}).get("data")) or {}).get("download_url")
    if transcript_url:
        data = httpx.get(transcript_url, timeout=120).json()
        segs = []
        for part in data:
            words = part.get("words") or []
            if not words:
                continue
            name = (part.get("participant") or {}).get("name") or "Intervenant"
            start = ((words[0].get("start_timestamp") or {}).get("relative")) or 0
            segs.append(engine.Segment(name, float(start), " ".join(w.get("text", "") for w in words).strip()))
        if segs:
            engine._store_segments(m["id"], segs)
            db.ex("UPDATE meetings SET duration_s=? WHERE id=?", (segs[-1].start_s + 5, m["id"]))
            engine.finalize(m["id"])
            return
    media_url = (((shortcuts.get("video_mixed") or shortcuts.get("audio_mixed") or {}).get("data")) or {}).get("download_url")
    if not media_url:
        db.ex("UPDATE meetings SET status='error', error=? WHERE id=?",
              ("Le robot n'a rien pu enregistrer (accès refusé à la réunion ?).", m["id"]))
        return
    dst = Path(tempfile.mkstemp(suffix=".mp4", dir=settings.data_dir)[1])
    with httpx.stream("GET", media_url, timeout=600) as resp, dst.open("wb") as fh:
        for chunk in resp.iter_bytes():
            fh.write(chunk)
    engine.process_upload(m["id"], dst)


def cancel_bot(bot_id: str | None) -> None:
    """Annule un robot programmé (Agenda)."""
    if not bot_id or bot_id.startswith("simulation-") or not settings.recall_api_key:
        return
    httpx.delete(f"{_base()}/bot/{bot_id}/", headers=_headers(), timeout=30)
