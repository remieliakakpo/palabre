"""Fonctions IA sur les réunions : résumés, décisions, tâches, courriels, questions, chat multi-réunions."""
from __future__ import annotations

import json

import anthropic

from . import db
from .config import settings
from .engine import fmt_ts, transcript_text


class AIError(RuntimeError):
    pass


LANG_NAMES = {"fr": "français", "en": "anglais (English)", "sw": "swahili", "wo": "wolof"}

# Les raccourcis de la page réunion. (clé, libellé, consigne)
QUICK_PROMPTS = [
    ("express", "Résumé express", "Fais un résumé très court (3 à 5 phrases) de la réunion."),
    ("detaille", "Résumé détaillé", "Fais un résumé détaillé, organisé par sujet abordé, avec des titres."),
    ("citations", "Résumé avec citations",
     "Fais un résumé détaillé par sujet. Pour chaque point, ajoute une courte citation exacte entre guillemets "
     "avec son horodatage [mm:ss] et le nom de la personne."),
    ("actions", "Résumé et actions à mener",
     "Fais un résumé court, puis la liste des actions à mener sous forme de tableau : Qui | Quoi | Pour quand."),
    ("decisions", "Lister les décisions", "Liste uniquement les décisions prises, avec qui les a prises si on le sait."),
    ("points", "Points clés en puces", "Rédige les points clés de la réunion en puces courtes."),
    ("taches", "Générer des tâches",
     "Transforme la réunion en tâches concrètes (cases à cocher Markdown « - [ ] »), avec responsable et échéance."),
    ("courriel", "Brouillon de courriel",
     "Rédige un courriel de suivi à envoyer aux participants : objet, remerciement, résumé, décisions, "
     "actions avec responsables, prochaine étape. Ton professionnel et chaleureux."),
    ("diapositives", "Préparer des diapositives",
     "Propose le plan d'une présentation de 5 à 8 diapositives qui restitue la réunion : pour chaque diapositive "
     "un titre et 3 puces maximum."),
    ("questions", "Questions en suspens", "Liste les questions restées sans réponse et les points à trancher."),
    ("crm", "Notes pour le CRM",
     "Rédige une note commerciale pour un CRM : client, besoins exprimés, objections, budget, prochaines étapes."),
]
QUICK = {k: (label, prompt) for k, label, prompt in QUICK_PROMPTS}
# Invites rapides montrées dans la page d'une réunion (les autres restent dans « Exemples » de l'Assistant IA).
SHOWN_QUICK = ("express", "detaille", "decisions", "taches", "courriel")
QUICK_SHOWN = [q for q in QUICK_PROMPTS if q[0] in SHOWN_QUICK]

SYSTEM = """Tu es l'assistant de {brand}, une plateforme de transcription de réunions pour les entreprises africaines.
Tu réponds à partir des transcriptions fournies, et seulement d'elles. N'invente ni nom, ni chiffre, ni date, ni décision :
si l'information n'est pas dans la transcription, dis-le simplement. Les transcriptions peuvent contenir des erreurs de
reconnaissance, des accents variés et des mots de langues locales : interprète avec bon sens et signale les passages douteux.
Réponds en Markdown simple (titres ##, puces, gras, tableaux si utile), sans phrase d'introduction inutile.
Langue de la réponse : {lang}."""


def _client() -> anthropic.Anthropic:
    if not settings.anthropic_api_key:
        raise AIError("La clé Anthropic n'est pas configurée.")
    return anthropic.Anthropic(api_key=settings.anthropic_api_key)


def _call(system: str, messages: list[dict]) -> str:
    try:
        resp = _client().beta.messages.create(
            model=settings.report_model,
            max_tokens=16000,
            system=system,
            output_config={"effort": settings.report_effort},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=messages,
        )
    except anthropic.RateLimitError as exc:
        raise AIError("Trop de demandes en ce moment, réessayez dans une minute.") from exc
    except anthropic.APIStatusError as exc:
        raise AIError(f"Erreur du service IA ({exc.status_code}).") from exc
    except anthropic.APIConnectionError as exc:
        raise AIError("Connexion impossible au service IA.") from exc
    if resp.stop_reason == "refusal":
        raise AIError("Le service IA a refusé de traiter cette demande.")
    return "".join(b.text for b in resp.content if b.type == "text").strip()


def meeting_context(meeting_ids: list[int]) -> str:
    parts = []
    for mid in meeting_ids:
        m = db.q1("SELECT id, title, started_at, duration_s FROM meetings WHERE id=?", (mid,))
        if not m:
            continue
        import time as _t
        date = _t.strftime("%d/%m/%Y %H:%M", _t.localtime(m["started_at"] or 0))
        parts.append(f'<reunion titre="{m["title"]}" date="{date}" duree="{fmt_ts(m["duration_s"])}">\n'
                     f"{transcript_text(mid, with_times=True)}\n</reunion>")
    return "\n\n".join(parts)


def _mock_answer(kind: str, meeting_ids: list[int], question: str = "") -> str:
    m = db.q1("SELECT report_json, title FROM meetings WHERE id=?", (meeting_ids[0],)) if meeting_ids else None
    rep = db.jload(m["report_json"], {}) if m else {}
    label = QUICK.get(kind, ("Réponse", ""))[0]
    lines = [f"## {label}", "", f"*Réponse simulée (mode sans clé)* — réunion « {m['title'] if m else '?'} ».", ""]
    if question:
        lines += [f"> {question}", ""]
    lines += [f"- {p}" for p in rep.get("key_points", [])]
    if rep.get("decisions"):
        lines += ["", "**Décisions**", *[f"- {d}" for d in rep["decisions"]]]
    if rep.get("actions"):
        lines += ["", "| Qui | Quoi | Pour quand |", "|---|---|---|",
                  *[f"| {a['owner']} | {a['task']} | {a['due']} |" for a in rep["actions"]]]
    return "\n".join(lines)


def run_prompt(meeting_ids: list[int], kind: str, question: str = "", language: str = "fr") -> str:
    """Raccourci (kind dans QUICK) ou question libre (kind='question'/'custom')."""
    instruction = QUICK[kind][1] if kind in QUICK else question
    if not instruction.strip():
        raise AIError("Posez une question ou choisissez un raccourci.")
    if settings.mock_providers:
        return _mock_answer(kind, meeting_ids, question)
    system = SYSTEM.format(brand=settings.brand_name, lang=LANG_NAMES.get(language, "français"))
    content = f"{meeting_context(meeting_ids)}\n\nDemande : {instruction}"
    return _call(system, [{"role": "user", "content": content}])


def chat(chat_id: int, question: str, language: str = "fr") -> str:
    c = db.q1("SELECT * FROM chats WHERE id=?", (chat_id,))
    meeting_ids = [int(x) for x in json.loads(c["meeting_ids"] or "[]")]
    history = db.q("SELECT role, content FROM chat_messages WHERE chat_id=? ORDER BY id", (chat_id,))
    if settings.mock_providers:
        return _mock_answer("question", meeting_ids, question) if meeting_ids else \
            "*Réponse simulée.* Ajoutez des réunions pour que je puisse répondre à partir de leurs transcriptions."
    system = SYSTEM.format(brand=settings.brand_name, lang=LANG_NAMES.get(language, "français"))
    system += "\n\nVoici les réunions sélectionnées par l'utilisateur :\n\n" + (meeting_context(meeting_ids) or "(aucune)")
    messages = [{"role": h["role"], "content": h["content"]} for h in history]
    messages.append({"role": "user", "content": question})
    return _call(system, messages)


def improve_prompt(idea: str, language: str = "fr") -> str:
    """« Aidez-moi à créer une invite » : transforme une idée en consigne réutilisable."""
    if settings.mock_providers:
        return f"À partir de la transcription, {idea.strip().rstrip('.')}. Présente le résultat en puces claires, " \
               "cite le nom des personnes concernées et termine par les prochaines étapes."
    system = ("Tu aides à écrire des consignes (prompts) réutilisables pour analyser des transcriptions de réunions. "
              "Réponds uniquement par la consigne, en une à quatre phrases, à l'impératif, en "
              f"{LANG_NAMES.get(language, 'français')}.")
    return _call(system, [{"role": "user", "content": f"Mon idée : {idea}"}])
