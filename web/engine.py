"""Moteur : audio → transcription avec intervenants → rapport → voix.

Réutilise le pipeline du bot WhatsApp (bot_whatsapp.audio / report / tts / transcribe) et ajoute
ce dont la plateforme a besoin : les horodatages, qui parle quand, et le traitement en direct par morceaux.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

from bot_whatsapp import audio, report as bot_report, transcribe as bot_transcribe, tts as bot_tts

from . import db
from .config import settings

log = logging.getLogger("plateforme.engine")
executor = ThreadPoolExecutor(max_workers=settings.workers, thread_name_prefix="job")


@dataclass
class Segment:
    speaker: str
    start_s: float
    text: str


# ---------------------------------------------------------------- transcription

MOCK_SPEAKERS = ["Awa Diallo", "Koffi Mensah", "Aminata Traoré", "Moussa Keita"]


def _mock_segments(offset: float) -> list[Segment]:
    sentences = [s.strip() for s in re.split(r"(?<=[.?!])\s+", bot_transcribe.MOCK_TEXT) if s.strip()]
    out, t = [], offset
    for i, sentence in enumerate(sentences):
        out.append(Segment(MOCK_SPEAKERS[(i // 2) % len(MOCK_SPEAKERS)], round(t, 1), sentence))
        t += 4 + len(sentence) / 18
    return out


def _deepgram_segments(chunk: Path, offset: float) -> tuple[list[Segment], str | None]:
    resp = httpx.post(
        "https://api.deepgram.com/v1/listen",
        params={"model": settings.deepgram_model, "detect_language": "true", "smart_format": "true",
                "punctuate": "true", "diarize": "true", "utterances": "true"},
        headers={"Authorization": f"Token {settings.deepgram_api_key}", "Content-Type": "audio/mpeg"},
        content=chunk.read_bytes(), timeout=300,
    )
    if resp.status_code != 200:
        raise bot_transcribe.TranscriptionError(f"Deepgram {resp.status_code}: {resp.text[:300]}")
    body = resp.json()["results"]
    lang = body["channels"][0].get("detected_language")
    segs = [Segment(f"Intervenant {int(u.get('speaker', 0)) + 1}", round(offset + u["start"], 1),
                    u["transcript"].strip()) for u in body.get("utterances", []) if u.get("transcript")]
    return segs, lang


def _openai_segments(chunk: Path, offset: float) -> tuple[list[Segment], str | None]:
    with chunk.open("rb") as fh:
        resp = httpx.post(
            "https://api.openai.com/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {settings.openai_api_key}"},
            data={"model": settings.openai_diarize_model, "response_format": "diarized_json",
                  "chunking_strategy": "auto"},
            files={"file": (chunk.name, fh, "audio/mpeg")}, timeout=300,
        )
    if resp.status_code == 200:
        body = resp.json()
        segs = [Segment(f"Intervenant {s.get('speaker', 'A')}", round(offset + float(s.get("start", 0)), 1),
                        s.get("text", "").strip()) for s in body.get("segments", []) if s.get("text")]
        if segs:
            return segs, body.get("language")
    # Repli : transcription sans intervenants (modèle du bot), découpée en phrases.
    log.warning("Diarisation indisponible (%s), repli sur la transcription simple", resp.status_code)
    tr = bot_transcribe._openai(chunk, settings, "Réunion professionnelle en Afrique. Meeting in Africa.")
    sentences = [s for s in re.split(r"(?<=[.?!])\s+", tr.text) if s.strip()]
    dur = audio.duration_seconds(chunk)
    step = dur / max(len(sentences), 1)
    return [Segment("Intervenant", round(offset + i * step, 1), s) for i, s in enumerate(sentences)], tr.language


def transcribe_file(chunk: Path, offset: float = 0.0) -> tuple[list[Segment], str | None]:
    if settings.mock_providers:
        return _mock_segments(offset), "fr"
    if settings.stt_provider == "deepgram":
        return _deepgram_segments(chunk, offset)
    return _openai_segments(chunk, offset)


def transcript_text(meeting_id: int, with_times: bool = False) -> str:
    rows = db.q("SELECT speaker, start_s, text FROM segments WHERE meeting_id=? ORDER BY start_s, id", (meeting_id,))
    lines = []
    for r in rows:
        prefix = f"[{fmt_ts(r['start_s'])}] " if with_times else ""
        lines.append(f"{prefix}{r['speaker'] or 'Intervenant'} : {r['text']}")
    return "\n".join(lines)


def fmt_ts(seconds: float | None) -> str:
    s = int(seconds or 0)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


# ---------------------------------------------------------------- traitement complet

def _store_segments(meeting_id: int, segs: list[Segment]) -> None:
    c = db.conn()
    c.executemany("INSERT INTO segments (meeting_id, speaker, start_s, text) VALUES (?, ?, ?, ?)",
                  [(meeting_id, s.speaker, s.start_s, s.text) for s in segs])
    c.commit()


def finalize(meeting_id: int, with_voice: bool = True) -> None:
    """Rapport + voix + actions, puis flux de travail. Appelé après un import ou à la fin d'un direct."""
    from . import automations  # import tardif (évite une boucle)

    m = db.q1("SELECT * FROM meetings WHERE id=?", (meeting_id,))
    user = db.q1("SELECT * FROM users WHERE id=?", (m["user_id"],))
    text = transcript_text(meeting_id)
    if len(text.strip()) < 5:
        db.ex("UPDATE meetings SET status='error', error=? WHERE id=?", ("Aucune parole détectée.", meeting_id))
        return
    lang = m["language"] if m["language"] in ("fr", "en") else "auto"
    rep = bot_report.build_report(text, lang, settings)
    data = asdict(rep)
    db.ex("UPDATE meetings SET report_json=?, language=? WHERE id=?",
          (json.dumps(data, ensure_ascii=False), rep.language, meeting_id))
    if m["title"] in ("", "Nouvelle réunion", "Réunion importée", "Réunion en direct", "Note vocale WhatsApp"):
        db.ex("UPDATE meetings SET title=? WHERE id=?", (rep.title, meeting_id))
    db.ex("DELETE FROM action_items WHERE meeting_id=?", (meeting_id,))
    for a in rep.actions:
        db.ex("INSERT INTO action_items (meeting_id, owner, task, due, created_at) VALUES (?, ?, ?, ?, ?)",
              (meeting_id, a.owner, a.task, a.due, db.now()))
    if with_voice:
        try:
            make_voice(meeting_id, rep.audio_script, (user or {}).get("voice") or "female", rep.language)
        except Exception:  # noqa: BLE001 — la voix est un plus : la réunion reste utilisable sans
            log.exception("Voix impossible pour la réunion %s", meeting_id)
    db.ex("UPDATE meetings SET status='ready', error=NULL WHERE id=?", (meeting_id,))
    automations.on_meeting_ready(meeting_id)


def make_voice(meeting_id: int, script: str, voice: str, language: str) -> Path:
    work = Path(tempfile.mkdtemp(prefix="tts_"))
    try:
        bot_tts.synthesize(script, voice, language, settings, work)
        out_dir = settings.data_dir / "audio"
        out_dir.mkdir(parents=True, exist_ok=True)
        dst = out_dir / f"rapport_{meeting_id}.mp3"
        shutil.copy(work / "voice.mp3", dst)
        shutil.copy(work / "voice.ogg", out_dir / f"rapport_{meeting_id}.ogg")
        db.ex("UPDATE meetings SET audio_path=? WHERE id=?", (str(dst), meeting_id))
        return dst
    finally:
        shutil.rmtree(work, ignore_errors=True)


def process_upload(meeting_id: int, src: Path) -> None:
    """Fichier audio/vidéo importé (web, WhatsApp, robot) : tout le parcours, puis suppression de l'audio."""
    work = Path(tempfile.mkdtemp(prefix="up_", dir=settings.data_dir))
    try:
        seconds = audio.duration_seconds(src)
        db.ex("UPDATE meetings SET duration_s=? WHERE id=?", (seconds, meeting_id))
        if seconds > settings.max_audio_minutes * 60:
            raise ValueError(f"Enregistrement trop long (maximum {settings.max_audio_minutes} minutes).")
        chunks = audio.to_speech_chunks(src, work / "chunks")
        langs = []
        for i, chunk in enumerate(chunks):
            segs, lang = transcribe_file(chunk, offset=i * 600)
            _store_segments(meeting_id, segs)
            if lang:
                langs.append(lang[:2])
        m = db.q1("SELECT language FROM meetings WHERE id=?", (meeting_id,))
        if m["language"] == "auto" and langs:
            db.ex("UPDATE meetings SET language=? WHERE id=?", (langs[0], meeting_id))
        finalize(meeting_id)
    except Exception as exc:  # noqa: BLE001
        log.exception("Échec du traitement de la réunion %s", meeting_id)
        db.ex("UPDATE meetings SET status='error', error=? WHERE id=?", (str(exc)[:300], meeting_id))
    finally:
        shutil.rmtree(work, ignore_errors=True)
        try:
            src.unlink(missing_ok=True)
        except OSError:
            pass


def import_transcript_text(meeting_id: int, raw: str) -> None:
    """Transcription déjà écrite (.txt, .vtt, .srt, ou « Nom : texte » ligne par ligne)."""
    segs: list[Segment] = []
    t = 0.0
    current_ts = None
    for line in raw.splitlines():
        line = line.strip().lstrip("﻿")
        if not line or line == "WEBVTT" or line.isdigit():
            continue
        ts = re.match(r"(\d{1,2}:)?(\d{1,2}):(\d{2})([.,]\d+)?\s*-->", line)
        if ts:
            parts = [int(p) for p in re.findall(r"\d+", line.split("-->")[0])[:3]]
            current_ts = parts[0] * 3600 + parts[1] * 60 + parts[2] if len(parts) == 3 else parts[0] * 60 + parts[1]
            continue
        speaker, text = "Intervenant", line
        m = re.match(r"^(?:<v ([^>]+)>)?([^:]{2,40})\s*:\s+(.+)$", line)
        if m:
            speaker, text = (m.group(1) or m.group(2)).strip(), m.group(3).strip()
        text = re.sub(r"</?v[^>]*>", "", text)
        start = current_ts if current_ts is not None else t
        segs.append(Segment(speaker, start, text))
        t = start + 5
        current_ts = None
    _store_segments(meeting_id, segs)
    db.ex("UPDATE meetings SET duration_s=? WHERE id=?", (segs[-1].start_s + 5 if segs else 0, meeting_id))


# ---------------------------------------------------------------- direct (extension, enregistrement au téléphone)

def live_chunk(meeting_id: int, src: Path, offset: float, speaker: str | None = None) -> int:
    """Transcrit un morceau de 10 à 30 s pendant la réunion. Renvoie le nombre de segments ajoutés."""
    work = Path(tempfile.mkdtemp(prefix="live_", dir=settings.data_dir))
    try:
        chunks = audio.to_speech_chunks(src, work)
        segs, _ = transcribe_file(chunks[0], offset)
        if settings.mock_providers:  # en simulation, une seule phrase par morceau
            segs = segs[int(offset / settings.live_chunk_seconds) % len(segs):][:1]
            for s in segs:
                s.start_s = offset
        if speaker:
            for s in segs:
                if s.speaker.startswith("Intervenant"):
                    s.speaker = speaker
        _store_segments(meeting_id, segs)
        db.ex("UPDATE meetings SET duration_s=MAX(duration_s, ?) WHERE id=?", (offset + settings.live_chunk_seconds, meeting_id))
        return len(segs)
    except audio.AudioError:
        return 0  # morceau silencieux ou vide
    finally:
        shutil.rmtree(work, ignore_errors=True)
        src.unlink(missing_ok=True)


def add_caption_lines(meeting_id: int, lines: list[dict]) -> int:
    """Sous-titres lus directement dans Google Meet / Teams par l'extension (avec le nom de qui parle)."""
    segs = [Segment(str(l.get("speaker") or "Intervenant")[:60], float(l.get("t", 0)), str(l.get("text", ""))[:2000])
            for l in lines if str(l.get("text", "")).strip()]
    _store_segments(meeting_id, segs)
    if segs:
        db.ex("UPDATE meetings SET duration_s=MAX(duration_s, ?) WHERE id=?", (segs[-1].start_s, meeting_id))
    return len(segs)


def submit(fn, *args):
    return executor.submit(fn, *args)
