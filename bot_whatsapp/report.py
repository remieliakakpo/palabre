"""Génération du rapport (à retenir, décisions, actions, points en suspens) avec Claude."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import anthropic

from .config import Settings


@dataclass
class Action:
    owner: str
    task: str
    due: str


@dataclass
class Report:
    language: str
    title: str
    key_points: list[str]
    decisions: list[str]
    actions: list[Action]
    open_questions: list[str]
    audio_script: str
    extra: dict = field(default_factory=dict)


class ReportError(RuntimeError):
    pass


SCHEMA = {
    "type": "object",
    "properties": {
        "language": {"type": "string", "enum": ["fr", "en"]},
        "title": {"type": "string"},
        "key_points": {"type": "array", "items": {"type": "string"}},
        "decisions": {"type": "array", "items": {"type": "string"}},
        "actions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "owner": {"type": "string"},
                    "task": {"type": "string"},
                    "due": {"type": "string"},
                },
                "required": ["owner", "task", "due"],
                "additionalProperties": False,
            },
        },
        "open_questions": {"type": "array", "items": {"type": "string"}},
        "audio_script": {"type": "string"},
    },
    "required": ["language", "title", "key_points", "decisions", "actions",
                 "open_questions", "audio_script"],
    "additionalProperties": False,
}

SYSTEM = """Tu rédiges des comptes rendus de réunions et de notes vocales pour des entreprises africaines.
Les enregistrements viennent de WhatsApp, de réunions en présentiel ou d'appels ; le son peut être
imparfait, avec des accents variés et parfois des mots de langues locales mêlés au français ou à l'anglais.

Règles :
- Rédige tout le rapport dans la langue demandée.
- Reste fidèle à la transcription : n'invente ni décision, ni responsable, ni date. Si une information
  manque, écris "non précisé" (ou "not specified" en anglais).
- title : 3 à 8 mots qui disent de quoi il s'agit.
- key_points : 3 à 5 phrases courtes, l'essentiel à retenir, du plus important au moins important.
- decisions : uniquement ce qui a été clairement décidé. Liste vide s'il n'y en a pas.
- actions : qui fait quoi, pour quand. owner = le nom tel qu'il est prononcé.
- open_questions : questions sans réponse, points à trancher, informations attendues.
- Si l'audio est court ou n'est pas une réunion (simple message vocal), adapte : peu de points, listes vides si besoin.
- audio_script : le même contenu réécrit pour être écouté, lu par une voix naturelle en 60 à 90 secondes
  (environ 150 à 220 mots). Phrases courtes et naturelles, ton chaleureux et professionnel, aucun
  symbole, aucune puce, aucun emoji, dates et chiffres écrits comme on les dit. Commence par une phrase
  qui annonce le sujet, termine par les prochaines actions."""


def _mock(language: str) -> Report:
    if language == "en":
        return Report(
            language="en", title="Site meeting: slab pouring",
            key_points=["Cement arrives Thursday morning.", "Slab will be poured on Friday.",
                        "Electrical budget still unknown."],
            decisions=["Pour the slab on Friday."],
            actions=[Action("Koffi", "Prepare the team", "Friday 7 am"),
                     Action("Moussa", "Chase the electrician for a quote", "Before Wednesday")],
            open_questions=["Electrical budget: quote not received yet."],
            audio_script="Here is the summary of your site meeting. The cement arrives on Thursday morning, "
                         "and the team decided to pour the slab on Friday. Koffi prepares the team for seven am. "
                         "Moussa will chase the electrician before Wednesday.",
        )
    return Report(
        language="fr", title="Réunion de chantier : coulage de la dalle",
        key_points=["Le ciment arrive jeudi matin.", "La dalle sera coulée vendredi.",
                    "Le budget de l'électricité reste inconnu, faute de devis."],
        decisions=["Couler la dalle vendredi."],
        actions=[Action("Koffi", "Préparer l'équipe", "Vendredi 7 h"),
                 Action("Moussa", "Relancer l'électricien pour le devis", "Avant mercredi")],
        open_questions=["Budget de l'électricité : devis pas encore reçu."],
        audio_script="Voici le résumé de votre réunion de chantier. Le ciment arrive jeudi matin, "
                     "et vous avez décidé de couler la dalle vendredi. Koffi prépare l'équipe pour sept heures. "
                     "Il manque encore le devis de l'électricité : Moussa relance l'électricien avant mercredi.",
    )


def build_report(transcript: str, language: str, s: Settings) -> Report:
    """language : "fr", "en" ou "auto" (même langue que l'audio, français par défaut)."""
    if s.mock_providers:
        return _mock("fr" if language == "auto" else language)

    lang_name = {
        "fr": "français",
        "en": "anglais (English)",
    }.get(language, "la langue principale de la transcription si c'est le français ou l'anglais, sinon le français")
    client = anthropic.Anthropic(api_key=s.anthropic_api_key)
    try:
        response = client.beta.messages.create(
            model=s.report_model,
            max_tokens=16000,
            system=SYSTEM,
            output_config={
                "effort": s.report_effort,
                "format": {"type": "json_schema", "schema": SCHEMA},
            },
            # Si le modèle refuse pour une raison de sécurité, l'API bascule seule sur un autre modèle.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{
                "role": "user",
                "content": f"Langue du rapport : {lang_name}.\n\n<transcription>\n{transcript}\n</transcription>",
            }],
        )
    except anthropic.RateLimitError as exc:
        raise ReportError("Trop de demandes en ce moment, réessayez dans une minute.") from exc
    except anthropic.APIStatusError as exc:
        raise ReportError(f"Erreur Claude {exc.status_code}: {exc.message}") from exc
    except anthropic.APIConnectionError as exc:
        raise ReportError("Connexion impossible au service de rapport.") from exc

    if response.stop_reason == "refusal":
        raise ReportError("Le service a refusé de traiter cet enregistrement.")
    if response.stop_reason == "max_tokens":
        raise ReportError("Le rapport a été coupé (enregistrement trop long).")

    text = next((b.text for b in response.content if b.type == "text"), "")
    data = json.loads(text)
    return Report(
        language=data["language"],
        title=data["title"],
        key_points=data["key_points"],
        decisions=data["decisions"],
        actions=[Action(**a) for a in data["actions"]],
        open_questions=data["open_questions"],
        audio_script=data["audio_script"],
    )
