"""Textes du bot en français et en anglais, et mise en forme du rapport pour WhatsApp."""
from __future__ import annotations

from .report import Report

T = {
    "fr": {
        "welcome": ("👋 Bienvenue ! Transférez-moi une note vocale, un audio ou une vidéo de réunion, "
                    "et je vous renvoie un rapport : l'essentiel, les décisions et les actions, "
                    "en texte et en note vocale.\n\nTapez *aide* pour les réglages."),
        "help": ("*Comment ça marche*\n"
                 "Transférez une note vocale, un fichier audio ou une vidéo. Le rapport arrive en quelques minutes.\n\n"
                 "*Réglages*\n"
                 "• *langue fr* / *langue en* / *langue auto* : langue du rapport\n"
                 "• *voix féminine* / *voix masculine* : voix de la note vocale\n"
                 "• *audio non* / *audio oui* : recevoir ou non la note vocale\n\n"
                 "⚠️ Prévenez toujours les participants avant d'enregistrer une réunion."),
        "received": "🎧 Bien reçu ({minutes}). Je prépare votre rapport, cela prend en général 1 à 3 minutes.",
        "too_long": "Cet audio dure {minutes} : le maximum est de {max} minutes pour le moment.",
        "empty": "Je n'ai entendu aucune parole dans cet audio. Pouvez-vous vérifier le fichier ?",
        "error": "😕 Désolé, je n'ai pas pu traiter cet audio. Réessayez dans un instant.",
        "unsupported": "Je traite les notes vocales, les fichiers audio et les vidéos. Tapez *aide* pour en savoir plus.",
        "set_language": "C'est noté : rapports en {value}.",
        "set_voice": "C'est noté : voix {value}.",
        "set_audio_on": "C'est noté : vous recevrez la note vocale.",
        "set_audio_off": "C'est noté : rapport en texte uniquement.",
        "lang_names": {"fr": "français", "en": "anglais", "auto": "langue de l'audio"},
        "voice_names": {"female": "féminine", "male": "masculine"},
        "h_key": "À retenir", "h_dec": "Décisions", "h_act": "Actions", "h_open": "Points en suspens",
        "none": "Aucune", "due": "pour",
        "footer": "🔊 La version audio suit. Tapez *aide* pour les réglages.",
    },
    "en": {
        "welcome": ("👋 Welcome! Forward me a voice note, an audio file or a meeting video, and I'll send "
                    "back a report: the key points, decisions and action items, as text and as a voice note."
                    "\n\nType *help* for settings."),
        "help": ("*How it works*\n"
                 "Forward a voice note, an audio file or a video. Your report arrives within a few minutes.\n\n"
                 "*Settings*\n"
                 "• *language en* / *language fr* / *language auto*: report language\n"
                 "• *voice female* / *voice male*: voice of the voice note\n"
                 "• *audio off* / *audio on*: receive the voice note or not\n\n"
                 "⚠️ Always tell participants before recording a meeting."),
        "received": "🎧 Got it ({minutes}). Preparing your report, this usually takes 1 to 3 minutes.",
        "too_long": "This audio lasts {minutes}: the limit is {max} minutes for now.",
        "empty": "I couldn't hear any speech in this audio. Could you check the file?",
        "error": "😕 Sorry, I couldn't process this audio. Please try again in a moment.",
        "unsupported": "I handle voice notes, audio files and videos. Type *help* to learn more.",
        "set_language": "Done: reports in {value}.",
        "set_voice": "Done: {value} voice.",
        "set_audio_on": "Done: you'll get the voice note.",
        "set_audio_off": "Done: text report only.",
        "lang_names": {"fr": "French", "en": "English", "auto": "the audio's language"},
        "voice_names": {"female": "female", "male": "male"},
        "h_key": "Key points", "h_dec": "Decisions", "h_act": "Action items", "h_open": "Open questions",
        "none": "None", "due": "by",
        "footer": "🔊 Audio version coming next. Type *help* for settings.",
    },
}


def t(lang: str, key: str, **kw) -> str:
    lang = lang if lang in T else "fr"
    return T[lang][key].format(**kw) if kw else T[lang][key]


def ui_lang(pref: str) -> str:
    return pref if pref in ("fr", "en") else "fr"


def fmt_minutes(seconds: float, lang: str) -> str:
    m, s = divmod(int(round(seconds)), 60)
    if m == 0:
        return f"{s} s"
    return f"{m} min {s:02d}" if lang == "fr" else f"{m} min {s:02d} s"


def format_report(r: Report) -> str:
    L = T.get(r.language, T["fr"])
    lines = [f"📝 *{r.title}*", "", f"*{L['h_key']}*"]
    lines += [f"• {p}" for p in r.key_points]
    lines += ["", f"✅ *{L['h_dec']}*"]
    lines += [f"• {d}" for d in r.decisions] or [f"• {L['none']}"]
    lines += ["", f"📌 *{L['h_act']}*"]
    sep = " :" if r.language == "fr" else ":"
    lines += [f"• *{a.owner}*{sep} {a.task} · 📅 {a.due}" for a in r.actions] or [f"• {L['none']}"]
    if r.open_questions:
        lines += ["", f"❓ *{L['h_open']}*"]
        lines += [f"• {q}" for q in r.open_questions]
    return "\n".join(lines)


def parse_command(text: str) -> tuple[str, str] | None:
    """Reconnaît les réglages. Renvoie (clé, valeur) ou None."""
    words = text.strip().lower().replace("/", "").split()
    if not words:
        return None
    if words[0] in {"aide", "help", "menu", "?"}:
        return ("help", "fr" if words[0] == "aide" else "en")
    if words[0] in {"bonjour", "salut", "hello", "hi", "start"}:
        return ("welcome", "en" if words[0] in {"hello", "hi"} else "fr")
    if len(words) < 2:
        return None
    key, value = words[0], words[1]
    if key in {"langue", "language", "lang"}:
        mapping = {"fr": "fr", "francais": "fr", "français": "fr", "french": "fr",
                   "en": "en", "anglais": "en", "english": "en", "auto": "auto"}
        return ("language", mapping[value]) if value in mapping else None
    if key in {"voix", "voice"}:
        mapping = {"femme": "female", "feminine": "female", "féminine": "female", "female": "female", "woman": "female",
                   "homme": "male", "masculine": "male", "male": "male", "man": "male"}
        return ("voice", mapping[value]) if value in mapping else None
    if key == "audio":
        if value in {"oui", "on", "yes"}:
            return ("audio_on", "1")
        if value in {"non", "off", "no"}:
            return ("audio_on", "0")
    return None
