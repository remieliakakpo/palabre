"""Génération du rapport (à retenir, décisions, actions, points en suspens) avec Claude."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import anthropic

from .config import Settings


@dataclass
class Topic:
    title: str
    summary: str
    speakers: list[str] = field(default_factory=list)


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
    topics: list[Topic] = field(default_factory=list)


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
        "topics": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "summary": {"type": "string"},
                    "speakers": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title", "summary", "speakers"],
                "additionalProperties": False,
            },
        },
        "open_questions": {"type": "array", "items": {"type": "string"}},
        "audio_script": {"type": "string"},
    },
    "required": ["language", "title", "key_points", "topics", "decisions", "actions",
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
- topics : un élément par sujet abordé, dans l'ordre de la réunion. title = le sujet en quelques mots,
  summary = 2 à 4 phrases qui disent ce qui a été dit, par qui (nomme les intervenants), et la conclusion,
  speakers = les noms des personnes qui ont parlé de ce sujet.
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
            language="en", title="Management committee: Q3 and Dakar office",
            key_points=["Revenue up 12% this quarter, margin slightly down because of transport.",
                        "The Dakar office opens on March 1st.",
                        "Two sales reps to hire in Dakar, budget still to approve."],
            topics=[Topic("Quarterly results", "Fatou Diop reported revenue up 12%. The margin is slightly down "
                          "because of transport costs; Jacques Kouassi asked for an analysis.", ["Fatou Diop", "Jacques Kouassi"]),
                    Topic("Dakar office", "Serge Bamba confirmed the premises and the lease are ready. "
                          "The committee set the opening for March 1st.", ["Serge Bamba", "Jacques Kouassi"]),
                    Topic("Recruitment", "Aminata Traoré needs two sales reps in Dakar. The job offers go out on Friday; "
                          "the budget will be decided at the next committee.", ["Aminata Traoré", "Jacques Kouassi"])],
            decisions=["Open the Dakar office on March 1st.", "Publish the job offers on Friday."],
            actions=[Action("Fatou Diop", "Analyse transport costs", "Before the 15th"),
                     Action("Serge Bamba", "Sign the Dakar lease", "This week"),
                     Action("Aminata Traoré", "Publish the two job offers", "Friday")],
            open_questions=["Recruitment budget for Dakar: not yet approved."],
            audio_script="Here is the summary of your management committee. Revenue is up twelve percent, "
                         "but transport weighs on the margin. The Dakar office opens on March first, and "
                         "two sales reps will be hired there. Next steps: Fatou analyses transport costs, "
                         "Serge signs the lease this week, and Aminata publishes the offers on Friday.",
        )
    return Report(
        language="fr", title="Comité de direction : trimestre et bureau de Dakar",
        key_points=["Le chiffre d'affaires progresse de 12 % ; la marge recule à cause du transport.",
                    "Le bureau de Dakar ouvre le 1er mars.",
                    "Deux commerciaux à recruter à Dakar, budget encore à valider."],
        topics=[Topic("Résultats du trimestre", "Fatou Diop annonce un chiffre d'affaires en hausse de 12 %. "
                      "La marge recule à cause des coûts de transport ; Jacques Kouassi demande une analyse "
                      "pour le prochain comité.", ["Fatou Diop", "Jacques Kouassi"]),
                Topic("Ouverture du bureau de Dakar", "Serge Bamba confirme que le local est trouvé et le bail prêt. "
                      "Le comité fixe l'ouverture au 1er mars.", ["Serge Bamba", "Jacques Kouassi"]),
                Topic("Recrutement", "Aminata Traoré a besoin de deux commerciaux à Dakar. Les offres seront publiées "
                      "vendredi ; le budget sera tranché au prochain comité.", ["Aminata Traoré", "Jacques Kouassi"])],
        decisions=["Ouvrir le bureau de Dakar le 1er mars.", "Publier les offres d'emploi dès vendredi."],
        actions=[Action("Fatou Diop", "Analyser les coûts de transport", "Avant le 15"),
                 Action("Serge Bamba", "Signer le bail de Dakar", "Cette semaine"),
                 Action("Aminata Traoré", "Publier les deux offres d'emploi", "Vendredi")],
        open_questions=["Budget du recrutement à Dakar : pas encore validé."],
        audio_script="Voici le résumé de votre comité de direction. Le chiffre d'affaires progresse de douze pour cent, "
                     "mais le transport pèse sur la marge. Le bureau de Dakar ouvrira le premier mars, et deux commerciaux "
                     "y seront recrutés. Prochaines étapes : Fatou analyse les coûts de transport avant le quinze, "
                     "Serge signe le bail cette semaine, et Aminata publie les offres vendredi.",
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
        topics=[Topic(**t) for t in data.get("topics", [])],
    )
