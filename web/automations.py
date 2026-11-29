"""Après chaque réunion : rangement automatique dans les espaces, flux de travail, envoi WhatsApp."""
from __future__ import annotations

import json
import logging
import smtplib
import time
from email.message import EmailMessage
from pathlib import Path

import httpx

from . import ai, db
from .config import settings

log = logging.getLogger("plateforme.automations")

# ------------------------------------------------------------------ courriel

def send_mail(to: list[str] | str, subject: str, body: str, html: str | None = None,
              attachments: list[tuple[str, bytes, str]] | None = None) -> None:
    """attachments : liste de (nom du fichier, contenu, type MIME)."""
    recipients = [to] if isinstance(to, str) else [t for t in to if t]
    if not recipients:
        return
    if not settings.smtp_host:
        # Sans serveur d'envoi, les courriels sont déposés dans data/outbox (visible en développement).
        out = settings.data_dir / "outbox"
        out.mkdir(parents=True, exist_ok=True)
        names = ", ".join(a[0] for a in attachments or [])
        (out / f"{time.time():.3f}.txt").write_text(f"To: {', '.join(recipients)}\nSubject: {subject}\n"
                                                    + (f"Attachments: {names}\n" if names else "") + f"\n{body}",
                                                    encoding="utf-8")
        return
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = settings.mail_from, ", ".join(recipients), subject
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    for name, data, mime in attachments or []:
        main, sub = mime.split("/", 1)
        msg.add_attachment(data, maintype=main, subtype=sub, filename=name)
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as smtp:
        smtp.starttls()
        if settings.smtp_user:
            smtp.login(settings.smtp_user, settings.smtp_password)
        smtp.send_message(msg)


def report_markdown(meeting: dict) -> str:
    rep = db.jload(meeting.get("report_json"), {})
    en = rep.get("language") == "en"
    lines = [f"# {meeting['title']}", ""]
    lines += [f"## {'Key points' if en else 'À retenir'}", *[f"- {p}" for p in rep.get("key_points", [])], ""]
    if rep.get("topics"):
        lines += [f"## {'Topics discussed' if en else 'Sujets abordés'}", ""]
        for i, t in enumerate(rep["topics"], 1):
            who = f" ({', '.join(t.get('speakers') or [])})" if t.get("speakers") else ""
            lines += [f"### {i}. {t['title']}{who}", t["summary"], ""]
    lines += [f"## {'Decisions' if en else 'Décisions'}", *([f"- {d}" for d in rep.get("decisions", [])] or ["- —"]), ""]
    lines += [f"## {'Action items' if en else 'Actions'}",
              *([f"- **{a['owner']}** : {a['task']} ({a['due']})" for a in rep.get("actions", [])] or ["- —"])]
    if rep.get("open_questions"):
        lines += ["", f"## {'Open questions' if en else 'Points en suspens'}", *[f"- {q}" for q in rep["open_questions"]]]
    lines += ["", f"{settings.base_url}/reunions/{meeting['id']}"]
    return "\n".join(lines)


# ------------------------------------------------------------------ modèles de flux de travail

TEMPLATES = [
    {"key": "mail_moi", "integration": "Courriel", "title": "M'envoyer le rapport par courriel après chaque réunion",
     "steps": [{"type": "email", "to": "moi", "content": "rapport"}]},
    {"key": "mail_participants", "integration": "Courriel", "title": "Envoyer un résumé par courriel aux participants",
     "steps": [{"type": "email", "to": "", "content": "ai:courriel"}]},
    {"key": "mail_equipier", "integration": "Courriel", "title": "Envoyer un résumé par courriel à un coéquipier",
     "steps": [{"type": "email", "to": "", "content": "ai:express"}]},
    {"key": "whatsapp", "integration": "WhatsApp", "title": "Recevoir le rapport et la note vocale sur WhatsApp",
     "steps": [{"type": "whatsapp", "to": "moi"}]},
    {"key": "slack", "integration": "Slack", "title": "Rédiger un résumé, puis l'envoyer sur Slack",
     "steps": [{"type": "ai", "content": "ai:express"}, {"type": "slack", "url": ""}]},
    {"key": "standup", "integration": "Slack", "title": "Réunion quotidienne debout (stand-up) : qui fait quoi aujourd'hui",
     "condition": {"title_contains": "stand"},
     "steps": [{"type": "ai", "content": "custom:Pour chaque personne : ce qui a été fait hier, ce qui est prévu "
                                         "aujourd'hui, les blocages."}, {"type": "slack", "url": ""}]},
    {"key": "drive", "integration": "Google Drive", "title": "Enregistrer le résumé IA dans Google Drive",
     "steps": [{"type": "webhook", "url": "", "content": "ai:detaille", "hint": "Scénario Make, Zapier ou n8n vers Google Drive"}]},
    {"key": "onedrive", "integration": "Microsoft OneDrive", "title": "Envoyer le résumé IA à OneDrive",
     "steps": [{"type": "webhook", "url": "", "content": "ai:detaille", "hint": "Scénario Make, Zapier ou n8n vers OneDrive"}]},
    {"key": "dropbox", "integration": "Dropbox", "title": "Archiver la transcription dans Dropbox",
     "steps": [{"type": "webhook", "url": "", "content": "transcription", "hint": "Scénario Make, Zapier ou n8n vers Dropbox"}]},
    {"key": "notion", "integration": "Notion", "title": "Créer une page récapitulative dans une base Notion",
     "steps": [{"type": "webhook", "url": "", "content": "rapport", "hint": "Scénario Make, Zapier ou n8n vers Notion"}]},
    {"key": "linear", "integration": "Linear", "title": "Créer des tickets Linear à partir des actions",
     "steps": [{"type": "webhook", "url": "", "content": "actions", "hint": "Scénario vers Linear (un ticket par action)"}]},
    {"key": "hubspot", "integration": "HubSpot", "title": "Ajouter les notes de l'appel commercial dans HubSpot",
     "steps": [{"type": "webhook", "url": "", "content": "ai:crm", "hint": "Scénario vers HubSpot"}]},
    {"key": "pipedrive", "integration": "Pipedrive", "title": "Ajouter les notes de l'appel commercial dans Pipedrive",
     "steps": [{"type": "webhook", "url": "", "content": "ai:crm", "hint": "Scénario vers Pipedrive"}]},
    {"key": "coaching", "integration": "Courriel", "title": "Obtenir des conseils pour améliorer la communication",
     "steps": [{"type": "email", "to": "moi", "content": "custom:Donne-moi 3 conseils concrets pour mieux animer "
                                                        "cette réunion la prochaine fois (temps de parole, clarté, décisions)."}]},
    {"key": "recrutement", "integration": "Courriel", "title": "Extraire les attentes salariales des candidats",
     "condition": {"title_contains": "entretien"},
     "steps": [{"type": "email", "to": "moi", "content": "custom:Extrais les attentes salariales du candidat "
                                                        "(montant, devise, avantages), sous forme de chiffres."}]},
    {"key": "one_on_one", "integration": "Courriel", "title": "Notes de réunion individuelle (1:1)",
     "condition": {"title_contains": "1:1"},
     "steps": [{"type": "email", "to": "moi", "content": "custom:Notes de réunion individuelle : humeur, réussites, "
                                                        "difficultés, objectifs, engagements de chacun."}]},
    {"key": "ordre_du_jour", "integration": "Courriel", "title": "Prendre des notes selon l'ordre du jour",
     "steps": [{"type": "email", "to": "moi", "content": "custom:Retrouve l'ordre du jour annoncé en début de réunion "
                                                        "et fais des notes point par point."}]},
]
TEMPLATES_BY_KEY = {t["key"]: t for t in TEMPLATES}
# Les 5 modèles proposés par défaut ; les autres restent accessibles en filtrant par intégration.
FEATURED = ("mail_participants", "whatsapp", "slack", "drive", "hubspot")
INTEGRATIONS = ["Courriel", "WhatsApp", "Slack", "Notion", "Linear", "HubSpot", "Pipedrive",
                "Google Drive", "Microsoft OneDrive", "Dropbox"]


def _matches(cond: dict, meeting: dict) -> bool:
    title = meeting["title"].lower()
    if cond.get("title_contains") and cond["title_contains"].lower() not in title:
        return False
    if cond.get("platform") and cond["platform"] != meeting["platform"]:
        return False
    if cond.get("participant"):
        speakers = {r["speaker"].lower() for r in db.q("SELECT DISTINCT speaker FROM segments WHERE meeting_id=?",
                                                         (meeting["id"],))}
        if not any(cond["participant"].lower() in s for s in speakers):
            return False
    if cond.get("tag"):
        if not db.q1("SELECT 1 FROM tags WHERE meeting_id=? AND label=?", (meeting["id"], cond["tag"])):
            return False
    return True


def _content(spec: str, meeting: dict, previous: str, language: str) -> str:
    if not spec or spec == "rapport":
        return report_markdown(meeting)
    if spec == "precedent":
        return previous or report_markdown(meeting)
    if spec == "transcription":
        from .engine import transcript_text
        return transcript_text(meeting["id"], with_times=True)
    if spec == "actions":
        return "\n".join(f"- {a['owner']} : {a['task']} ({a['due']})"
                         for a in db.q("SELECT * FROM action_items WHERE meeting_id=?", (meeting["id"],)))
    if spec.startswith("ai:"):
        return ai.run_prompt([meeting["id"]], spec[3:], language=language)
    if spec.startswith("custom:"):
        return ai.run_prompt([meeting["id"]], "custom", question=spec[7:], language=language)
    return report_markdown(meeting)


def run_workflow(wf: dict, meeting: dict, force: bool = False) -> tuple[str, str]:
    user = db.q1("SELECT * FROM users WHERE id=?", (meeting["user_id"],))
    if not force and not _matches(db.jload(wf["condition_json"], {}), meeting):
        return "skipped", "Condition non remplie."
    previous, log_lines = "", []
    for step in db.jload(wf["steps_json"], []):
        kind = step.get("type")
        if kind == "ai":
            previous = _content(step.get("content", "ai:express"), meeting, previous, user["language"])
            db.ex("INSERT INTO ai_outputs (meeting_id, user_id, kind, prompt, content, language, created_at)"
                  " VALUES (?, ?, 'workflow', ?, ?, ?, ?)",
                  (meeting["id"], user["id"], wf["name"], previous, user["language"], db.now()))
            log_lines.append("IA : texte généré.")
        elif kind == "email":
            body = previous if step.get("content") == "precedent" else _content(step.get("content"), meeting, previous, user["language"])
            to = [user["email"] if x.strip() == "moi" else x.strip() for x in (step.get("to") or "moi").split(",")]
            send_mail(to, f"{settings.brand_name} · {meeting['title']}", body)
            log_lines.append(f"Courriel envoyé à {', '.join(to)}.")
        elif kind == "slack":
            if not step.get("url"):
                raise ValueError("Adresse du webhook Slack manquante.")
            text = previous or _content(step.get("content"), meeting, previous, user["language"])
            r = httpx.post(step["url"], json={"text": f"*{meeting['title']}*\n{text}"}, timeout=30)
            r.raise_for_status()
            log_lines.append("Message Slack envoyé.")
        elif kind == "webhook":
            if not step.get("url"):
                raise ValueError("Adresse du webhook manquante.")
            payload = {
                "meeting": {"id": meeting["id"], "title": meeting["title"], "platform": meeting["platform"],
                            "started_at": meeting["started_at"], "duration_s": meeting["duration_s"],
                            "url": f"{settings.base_url}/reunions/{meeting['id']}"},
                "report": db.jload(meeting["report_json"], {}),
                "actions": db.q("SELECT owner, task, due, done FROM action_items WHERE meeting_id=?", (meeting["id"],)),
                "content": previous or _content(step.get("content"), meeting, previous, user["language"]),
            }
            r = httpx.post(step["url"], json=payload, timeout=30)
            r.raise_for_status()
            log_lines.append("Webhook appelé.")
        elif kind == "whatsapp":
            phone = user["phone"] if (step.get("to") or "moi") == "moi" else step["to"]
            send_whatsapp_report(meeting, phone)
            log_lines.append(f"Rapport envoyé sur WhatsApp ({phone}).")
        elif kind == "tag":
            db.ex("INSERT OR IGNORE INTO tags VALUES (?, ?)", (meeting["id"], step.get("label", "")[:40]))
        elif kind == "space":
            db.ex("INSERT OR IGNORE INTO space_meetings VALUES (?, ?)", (int(step["space_id"]), meeting["id"]))
    return "ok", " ".join(log_lines)


def send_whatsapp_report(meeting: dict, phone: str | None) -> None:
    from bot_whatsapp.report import Action, Report, Topic
    from bot_whatsapp.texts import format_report
    from bot_whatsapp.whatsapp import WhatsAppClient

    if not phone:
        raise ValueError("Aucun numéro WhatsApp n'est relié au compte.")
    rep = db.jload(meeting["report_json"], {})
    if not rep:
        raise ValueError("Le rapport n'est pas encore prêt.")
    r = Report(**{**rep, "actions": [Action(**a) for a in rep.get("actions", [])],
                  "topics": [Topic(**t) for t in rep.get("topics", [])]})
    text = format_report(r) + f"\n\n🔗 {settings.base_url}/reunions/{meeting['id']}"
    if settings.mock_providers or not settings.whatsapp_token:
        log.info("[simulation WhatsApp → %s] %s", phone, text[:120])
        return
    wa = WhatsAppClient(settings)
    wa.send_text(phone, text)
    ogg = Path(meeting["audio_path"] or "").with_suffix(".ogg")
    if ogg.exists():
        wa.send_voice(phone, ogg)


def email_report(meeting: dict, recipients: list[str]) -> None:
    """Rapport par e-mail : le résumé dans le message, le rapport complet en PDF joint."""
    from . import exports
    rep = db.jload(meeting.get("report_json"), {})
    if not rep or not recipients:
        return
    en = rep.get("language") == "en"
    link = f"{settings.base_url}/reunions/{meeting['id']}"
    body = report_markdown(meeting).replace("**", "")
    esc = lambda t: (str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))  # noqa: E731
    li = lambda items: "".join(f"<li>{esc(x)}</li>" for x in items)  # noqa: E731
    topics = "".join(f"<p><b>{esc(t['title'])}</b><br>{esc(t['summary'])}</p>" for t in rep.get("topics", []))
    acts = "".join(f"<li><b>{esc(a['owner'])}</b> : {esc(a['task'])} ({esc(a['due'])})</li>" for a in rep.get("actions", []))
    html = (f"<div style='font-family:Arial,sans-serif;color:#1c1e2e;max-width:620px'>"
            f"<h2 style='color:#33389A;font-family:Montserrat,Arial,sans-serif'>{esc(meeting['title'])}</h2>"
            f"<h3>{'Key points' if en else 'À retenir'}</h3><ul>{li(rep.get('key_points', []))}</ul>"
            + (f"<h3>{'Topics discussed' if en else 'Sujets abordés'}</h3>{topics}" if topics else "")
            + (f"<h3>{'Decisions' if en else 'Décisions'}</h3><ul>{li(rep['decisions'])}</ul>" if rep.get("decisions") else "")
            + (f"<h3>{'Action items' if en else 'Actions à suivre'}</h3><ul>{acts}</ul>" if acts else "")
            + f"<p><a href='{link}' style='background:#33389A;color:#fff;padding:10px 16px;border-radius:6px;"
              f"text-decoration:none'>{'Open the meeting' if en else 'Ouvrir la réunion'}</a></p>"
              f"<p style='color:#6e7287;font-size:12px'>{'Full report attached (PDF).' if en else 'Rapport complet en pièce jointe (PDF).'}</p></div>")
    segs = db.q("SELECT * FROM segments WHERE meeting_id=? ORDER BY start_s, id", (meeting["id"],))
    safe = "".join(c for c in meeting["title"] if c.isalnum() or c in " -_")[:60].strip() or "rapport"
    pdf = exports.meeting_pdf(meeting, segs)
    send_mail(recipients, f"{'Report' if en else 'Compte rendu'} : {meeting['title']}", body, html,
              attachments=[(f"{safe}.pdf", pdf, "application/pdf")])


def _auto_send(meeting: dict) -> None:
    """Envois automatiques choisis dans les paramètres : e-mail (activé par défaut) et WhatsApp."""
    user = db.q1("SELECT * FROM users WHERE id=?", (meeting["user_id"],))
    if not user:
        return
    prefs = db.jload(user["settings_json"], {})
    if prefs.get("email_report", True):
        extra = [e.strip() for e in (prefs.get("email_report_to") or "").replace(";", ",").split(",") if "@" in e]
        try:
            email_report(meeting, [user["email"], *extra])
        except Exception:  # noqa: BLE001 — un envoi raté ne bloque pas la réunion
            log.exception("Envoi du rapport par e-mail en échec (réunion %s)", meeting["id"])
    if prefs.get("whatsapp_auto") and user["phone"] and meeting.get("platform") != "whatsapp":
        try:
            send_whatsapp_report(meeting, user["phone"])
        except Exception:  # noqa: BLE001
            log.exception("Envoi WhatsApp automatique en échec (réunion %s)", meeting["id"])


def on_meeting_ready(meeting_id: int) -> None:
    meeting = db.q1("SELECT * FROM meetings WHERE id=?", (meeting_id,))
    _auto_send(meeting)
    # 1. Rangement automatique dans les espaces
    for sp in db.q("SELECT * FROM spaces WHERE owner_id=? AND auto_rule IS NOT NULL AND auto_rule != ''",
                   (meeting["user_id"],)):
        if _matches({"title_contains": sp["auto_rule"]}, meeting) or _matches({"participant": sp["auto_rule"]}, meeting):
            db.ex("INSERT OR IGNORE INTO space_meetings VALUES (?, ?)", (sp["id"], meeting_id))
    # 2. Flux de travail actifs
    for wf in db.q("SELECT * FROM workflows WHERE user_id=? AND enabled=1", (meeting["user_id"],)):
        try:
            status, msg = run_workflow(wf, meeting)
        except Exception as exc:  # noqa: BLE001 — un flux en erreur ne bloque pas les autres
            log.exception("Flux %s en échec", wf["id"])
            status, msg = "error", str(exc)[:300]
        if status != "skipped":
            db.ex("INSERT INTO workflow_runs (workflow_id, meeting_id, status, log, created_at) VALUES (?, ?, ?, ?, ?)",
                  (wf["id"], meeting_id, status, msg, db.now()))
            db.ex("UPDATE workflows SET last_run=? WHERE id=?", (db.now(), wf["id"]))
