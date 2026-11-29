"""Conversions audio avec ffmpeg (doit être installé sur le serveur)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path


class AudioError(RuntimeError):
    pass


def _run(args: list[str]) -> str:
    proc = subprocess.run(args, capture_output=True, text=True)
    if proc.returncode != 0:
        raise AudioError(proc.stderr[-800:])
    return proc.stdout


def duration_seconds(path: Path) -> float:
    out = _run([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "json", str(path),
    ])
    try:
        return float(json.loads(out)["format"]["duration"])
    except (KeyError, ValueError) as exc:
        raise AudioError("Durée illisible : le fichier n'est peut-être pas un audio.") from exc


def to_speech_chunks(src: Path, workdir: Path, chunk_minutes: int = 10) -> list[Path]:
    """Convertit n'importe quel audio/vidéo en MP3 mono 16 kHz léger, découpé en morceaux.

    Les API de transcription limitent la taille des fichiers (25 Mo chez OpenAI) :
    à 32 kb/s, 10 minutes font environ 2,4 Mo.
    """
    workdir.mkdir(parents=True, exist_ok=True)
    pattern = workdir / "chunk_%03d.mp3"
    _run([
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(src),
        "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k",
        "-f", "segment", "-segment_time", str(chunk_minutes * 60),
        "-reset_timestamps", "1", str(pattern),
    ])
    chunks = sorted(workdir.glob("chunk_*.mp3"))
    if not chunks:
        raise AudioError("Aucun son exploitable dans le fichier.")
    return chunks


def to_whatsapp_voice(src: Path, dst: Path) -> Path:
    """Convertit en OGG/Opus mono, le format des notes vocales WhatsApp (~150 Ko par minute)."""
    _run([
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(src),
        "-vn", "-ac", "1", "-ar", "48000", "-c:a", "libopus", "-b:a", "24k",
        "-application", "voip", str(dst),
    ])
    return dst


def make_test_tone(dst: Path, seconds: int = 3) -> Path:
    """Son de test (utilisé en mode simulation)."""
    _run([
        "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
        "-i", f"sine=frequency=440:duration={seconds}", str(dst),
    ])
    return dst
