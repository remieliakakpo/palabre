"""Le parcours complet : audio reçu → transcription → rapport → texte + note vocale."""
from __future__ import annotations

import logging
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import audio, report, transcribe, tts
from .config import Settings
from .store import Store
from .texts import fmt_minutes, format_report, t, ui_lang
from .whatsapp import WhatsAppClient

log = logging.getLogger("bot.pipeline")


@dataclass
class Result:
    seconds: float
    transcript: transcribe.Transcript
    report: report.Report
    text: str
    voice_path: Path | None


class TooLong(Exception):
    def __init__(self, seconds: float):
        self.seconds = seconds


class NoSpeech(Exception):
    pass


def process_file(src: Path, workdir: Path, s: Settings, language: str, voice: str,
                 with_audio: bool = True, on_duration=None) -> Result:
    """Traite un fichier local. Utilisé par le webhook et par l'outil en ligne de commande."""
    seconds = audio.duration_seconds(src)
    if on_duration:
        on_duration(seconds)
    if seconds > s.max_audio_minutes * 60:
        raise TooLong(seconds)

    chunks = audio.to_speech_chunks(src, workdir / "chunks")
    tr = transcribe.transcribe(chunks, s)
    if len(tr.text.strip()) < 5:
        raise NoSpeech()

    rep = report.build_report(tr.text, language, s)
    voice_path = None
    if with_audio:
        voice_path = tts.synthesize(rep.audio_script, voice, rep.language, s, workdir / "tts")
    return Result(seconds, tr, rep, format_report(rep), voice_path)


def handle_media(wa: WhatsAppClient, store: Store, s: Settings,
                 sender: str, message_id: str, media_id: str) -> None:
    prefs = store.prefs(sender, s.default_language, s.default_voice)
    lang = ui_lang(prefs["language"])
    workdir = Path(tempfile.mkdtemp(prefix="wa_", dir=s.data_dir))
    seconds, status, error, result = 0.0, "ok", "", None
    try:
        src = wa.download_media(media_id, workdir / "input")

        def announce(sec: float) -> None:
            nonlocal seconds
            seconds = sec
            if sec <= s.max_audio_minutes * 60:
                wa.send_text(sender, t(lang, "received", minutes=fmt_minutes(sec, lang)), reply_to=message_id)

        result = process_file(src, workdir, s, prefs["language"], prefs["voice"],
                              with_audio=prefs["audio_on"], on_duration=announce)
        footer = f"\n\n{t(result.report.language, 'footer')}" if result.voice_path else ""
        wa.send_text(sender, result.text + footer, reply_to=message_id)
        if result.voice_path:
            wa.send_voice(sender, result.voice_path)
    except TooLong as exc:
        status = "too_long"
        wa.send_text(sender, t(lang, "too_long", minutes=fmt_minutes(exc.seconds, lang),
                               max=s.max_audio_minutes))
    except NoSpeech:
        status = "empty"
        wa.send_text(sender, t(lang, "empty"))
    except Exception as exc:  # noqa: BLE001 — on prévient toujours l'utilisateur
        status, error = "error", repr(exc)
        log.exception("Échec du traitement de %s", message_id)
        try:
            wa.send_text(sender, t(lang, "error"))
        except Exception:  # noqa: BLE001
            log.exception("Impossible de prévenir l'utilisateur")
    finally:
        store.log_job(
            sender, seconds,
            len(result.transcript.text) if result else 0,
            len(result.report.audio_script) if result else 0,
            status, error,
        )
        shutil.rmtree(workdir, ignore_errors=True)  # on ne garde pas les audios
