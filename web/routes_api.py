"""API JSON utilisée par les pages (boutons interactifs), l'enregistreur web et l'extension navigateur."""
from __future__ import annotations

import json
import re
import secrets
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel

from . import account, ai, automations, db, engine, queries, recall
from .config import settings

router = APIRouter(prefix="/api")


def _owner(request: Request, meeting_id: int, allow_editor: bool = False) -> tuple[dict, dict]:
    user = account.require_user(request)
    m, role = account.meeting_access(user, meeting_id)
    if role != "owner" and not (allow_editor and role == "editor"):
        raise HTTPException(403, "Seul le propriétaire peut faire cela")
    return user, m


def _reader(request: Request, meeting_id: int) -> tuple[dict, dict]:
    user = account.require_user(request)
    m, _ = account.meeting_access(user, meeting_id)
    return user, m


# ------------------------------------------------------------------ compte (extension)

@router.get("/moi")
def me(request: Request):
    user = account.require_user(request)
    return {"name": user["name"], "email": user["email"], "language": user["language"],
            "limits": account.limits(user), "usage": account.usage(user), "brand": settings.brand_name}


# ------------------------------------------------------------------ IA sur une réunion

class AIRequest(BaseModel):
    kind: str = "question"
    question: str = ""
    language: str = "fr"
    include_related: bool = False
    prompt_id: int | None = None


@router.post("/reunions/{meeting_id}/ia")
def meeting_ai(request: Request, meeting_id: int, body: AIRequest):
    user, m = _reader(request, meeting_id)
    question = body.question
    kind = body.kind
    if body.prompt_id:
        p = db.q1("SELECT * FROM prompts WHERE id=? AND (user_id=? OR (shared=1 AND team_id=?))",
                  (body.prompt_id, user["id"], user["team_id"] or -1))
        if not p:
            raise HTTPException(404, "Invite introuvable")
        kind, question = "custom", p["prompt"]
    ids = [meeting_id]
    if body.include_related:
        ids += [r["id"] for r in queries.related(m, limit=5)]
    account.use_credit(user)
    try:
        content = ai.run_prompt(ids, kind, question, body.language)
    except ai.AIError as exc:
        raise HTTPException(502, str(exc)) from exc
    label = ai.QUICK.get(kind, (question[:80] or "Question",))[0]
    oid = db.ex("INSERT INTO ai_outputs (meeting_id, user_id, kind, prompt, content, language, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)", (meeting_id, user["id"], kind, label, content, body.language, db.now()))
    from .main import _md
    return {"id": oid, "title": label, "content": content, "html": _md(content)}


@router.delete("/ia/{output_id}")
def delete_output(request: Request, output_id: int):
    user = account.require_user(request)
    db.ex("DELETE FROM ai_outputs WHERE id=? AND user_id=?", (output_id, user["id"]))
    return {"ok": True}


# ------------------------------------------------------------------ gestion de la réunion

class Patch(BaseModel):
    title: str | None = None
    private: bool | None = None
    archived: bool | None = None
    language: str | None = None


@router.patch("/reunions/{meeting_id}")
def patch_meeting(request: Request, meeting_id: int, body: Patch):
    _, m = _owner(request, meeting_id)
    if body.title is not None and body.title.strip():
        db.ex("UPDATE meetings SET title=? WHERE id=?", (body.title.strip()[:200], meeting_id))
    if body.private is not None:
        db.ex("UPDATE meetings SET private=? WHERE id=?", (1 if body.private else 0, meeting_id))
    if body.archived is not None:
        db.ex("UPDATE meetings SET archived=? WHERE id=?", (1 if body.archived else 0, meeting_id))
    if body.language in ("fr", "en", "auto"):
        db.ex("UPDATE meetings SET language=? WHERE id=?", (body.language, meeting_id))
    return {"ok": True}


@router.delete("/reunions/{meeting_id}")
def delete_meeting(request: Request, meeting_id: int):
    _owner(request, meeting_id)
    from .routes_pages import _delete_meeting_rows
    _delete_meeting_rows(meeting_id)
    return {"ok": True}


@router.get("/reunions/{meeting_id}/etat")
def meeting_state(request: Request, meeting_id: int, apres: int = 0):
    _, m = _reader(request, meeting_id)
    segs = db.q("SELECT id, speaker, start_s, text FROM segments WHERE meeting_id=? AND id>? ORDER BY start_s, id",
                (meeting_id, apres))
    return {"status": m["status"], "error": m["error"], "title": m["title"], "segments": segs,
            "has_report": bool(m["report_json"]), "duration_s": m["duration_s"]}


@router.post("/reunions/{meeting_id}/regenerer")
def regenerate(request: Request, meeting_id: int):
    user, _ = _owner(request, meeting_id)
    account.use_credit(user)
    db.ex("UPDATE meetings SET status='processing' WHERE id=?", (meeting_id,))
    engine.submit(engine.finalize, meeting_id)
    return {"ok": True}


class VoiceReq(BaseModel):
    voice: str = "female"


@router.post("/reunions/{meeting_id}/voix")
def regenerate_voice(request: Request, meeting_id: int, body: VoiceReq):
    _, m = _owner(request, meeting_id)
    rep = db.jload(m["report_json"], {})
    if not rep:
        raise HTTPException(409, "Le rapport n'est pas encore prêt")
    engine.make_voice(meeting_id, rep["audio_script"], "male" if body.voice == "male" else "female", rep["language"])
    return {"ok": True, "url": f"/reunions/{meeting_id}/audio?v={secrets.token_hex(3)}"}


class Label(BaseModel):
    label: str


@router.post("/reunions/{meeting_id}/etiquettes")
def add_tag(request: Request, meeting_id: int, body: Label):
    _owner(request, meeting_id, allow_editor=True)
    label = body.label.strip()[:40]
    if label:
        db.ex("INSERT OR IGNORE INTO tags VALUES (?, ?)", (meeting_id, label))
    return {"ok": True}


@router.delete("/reunions/{meeting_id}/etiquettes/{label}")
def remove_tag(request: Request, meeting_id: int, label: str):
    _owner(request, meeting_id, allow_editor=True)
    db.ex("DELETE FROM tags WHERE meeting_id=? AND label=?", (meeting_id, label))
    return {"ok": True}


class SpaceToggle(BaseModel):
    space_id: int
    on: bool = True


@router.post("/reunions/{meeting_id}/espaces")
def toggle_space(request: Request, meeting_id: int, body: SpaceToggle):
    user, _ = _reader(request, meeting_id)
    sp = queries.can_open_space(user, body.space_id)
    if not sp or (sp["owner_id"] != user["id"] and not sp["members_can_add"]):
        raise HTTPException(403, "Vous ne pouvez pas ajouter de réunion à cet espace")
    if body.on:
        db.ex("INSERT OR IGNORE INTO space_meetings VALUES (?, ?)", (body.space_id, meeting_id))
    else:
        db.ex("DELETE FROM space_meetings WHERE space_id=? AND meeting_id=?", (body.space_id, meeting_id))
    return {"ok": True}


class ShareReq(BaseModel):
    emails: list[str] = []
    mode: str | None = None  # invite | link
    message: str = ""


@router.post("/reunions/{meeting_id}/partage")
def share(request: Request, meeting_id: int, body: ShareReq):
    user, m = _owner(request, meeting_id)
    token = m["share_token"] or secrets.token_urlsafe(16)
    mode = body.mode if body.mode in ("invite", "link") else m["share_mode"]
    db.ex("UPDATE meetings SET share_token=?, share_mode=? WHERE id=?", (token, mode, meeting_id))
    sent = []
    for email in {e.strip().lower() for e in body.emails if "@" in e}:
        db.ex("INSERT OR IGNORE INTO shares VALUES (?, ?, ?)", (meeting_id, email, db.now()))
        automations.send_mail(email, f"{user['name']} a partagé « {m['title']} » avec vous",
                              (body.message + "\n\n" if body.message else "") +
                              f"Ouvrir la réunion : {settings.base_url}/reunions/{meeting_id}")
        sent.append(email)
    return {"ok": True, "sent": sent, "mode": mode,
            "link": f"{settings.base_url}/r/{token}" if mode == "link" else f"{settings.base_url}/reunions/{meeting_id}"}


@router.delete("/reunions/{meeting_id}/partage/{email}")
def unshare(request: Request, meeting_id: int, email: str):
    _owner(request, meeting_id)
    db.ex("DELETE FROM shares WHERE meeting_id=? AND email=?", (meeting_id, email.lower()))
    return {"ok": True}


class MailReq(BaseModel):
    to: list[str]
    content: str = "rapport"  # rapport | sortie IA (id)
    output_id: int | None = None


@router.post("/reunions/{meeting_id}/courriel")
def email_meeting(request: Request, meeting_id: int, body: MailReq):
    user, m = _reader(request, meeting_id)
    text = automations.report_markdown(m)
    if body.output_id:
        o = db.q1("SELECT content FROM ai_outputs WHERE id=? AND meeting_id=?", (body.output_id, meeting_id))
        text = (o or {}).get("content", text) + f"\n\n{settings.base_url}/reunions/{meeting_id}"
    to = [user["email"] if t == "moi" else t.strip() for t in body.to if t.strip()]
    if not to:
        raise HTTPException(400, "Ajoutez au moins un destinataire")
    automations.send_mail(to, f"{settings.brand_name} · {m['title']}", text)
    return {"ok": True, "sent": to}


@router.post("/reunions/{meeting_id}/whatsapp")
def whatsapp_meeting(request: Request, meeting_id: int):
    user, m = _reader(request, meeting_id)
    try:
        automations.send_whatsapp_report(m, user["phone"])
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


# ------------------------------------------------------------------ transcription

class SegPatch(BaseModel):
    mark: str | None = None
    comment: str | None = None
    text: str | None = None
    speaker: str | None = None


MARKS = {"", "bookmark", "action", "question", "decision", "idea", "important"}


@router.patch("/segments/{seg_id}")
def patch_segment(request: Request, seg_id: int, body: SegPatch):
    seg = db.q1("SELECT * FROM segments WHERE id=?", (seg_id,))
    if not seg:
        raise HTTPException(404, "Ligne introuvable")
    user, m = _owner(request, seg["meeting_id"], allow_editor=True)
    if body.mark is not None:
        if body.mark not in MARKS:
            raise HTTPException(400, "Marque inconnue")
        db.ex("UPDATE segments SET mark=? WHERE id=?", (body.mark or None, seg_id))
        if body.mark == "action":  # une ligne marquée « action » rejoint la liste des actions
            db.ex("INSERT INTO action_items (meeting_id, owner, task, due, created_at) VALUES (?, ?, ?, ?, ?)",
                  (m["id"], seg["speaker"] or "", seg["text"][:300], "non précisé", db.now()))
    if body.comment is not None:
        db.ex("UPDATE segments SET comment=? WHERE id=?", (body.comment[:1000] or None, seg_id))
    if body.text is not None and body.text.strip():
        db.ex("UPDATE segments SET text=? WHERE id=?", (body.text.strip()[:5000], seg_id))
    if body.speaker is not None and body.speaker.strip():
        db.ex("UPDATE segments SET speaker=? WHERE id=?", (body.speaker.strip()[:60], seg_id))
    return {"ok": True}


@router.delete("/segments/{seg_id}")
def delete_segment(request: Request, seg_id: int):
    seg = db.q1("SELECT * FROM segments WHERE id=?", (seg_id,))
    if not seg:
        raise HTTPException(404, "Ligne introuvable")
    _owner(request, seg["meeting_id"], allow_editor=True)
    db.ex("DELETE FROM segments WHERE id=?", (seg_id,))
    return {"ok": True}


class Rename(BaseModel):
    old: str
    new: str


@router.post("/reunions/{meeting_id}/intervenants")
def rename_speaker(request: Request, meeting_id: int, body: Rename):
    _owner(request, meeting_id, allow_editor=True)
    if body.new.strip():
        db.ex("UPDATE segments SET speaker=? WHERE meeting_id=? AND speaker=?", (body.new.strip()[:60], meeting_id, body.old))
    return {"ok": True}


# ------------------------------------------------------------------ notes, commentaires, actions

class Text(BaseModel):
    body: str


@router.put("/reunions/{meeting_id}/note")
def save_note(request: Request, meeting_id: int, body: Text):
    user, _ = _reader(request, meeting_id)
    db.ex("INSERT OR REPLACE INTO notes VALUES (?, ?, ?, ?)", (meeting_id, user["id"], body.body[:20000], db.now()))
    return {"ok": True}


@router.post("/reunions/{meeting_id}/commentaires")
def add_comment(request: Request, meeting_id: int, body: Text):
    user, m = _reader(request, meeting_id)
    text = body.body.strip()[:4000]
    if not text:
        raise HTTPException(400, "Commentaire vide")
    cid = db.ex("INSERT INTO comments (meeting_id, user_id, body, created_at) VALUES (?, ?, ?, ?)",
                (meeting_id, user["id"], text, db.now()))
    # @mentions : on prévient les personnes citées (adresse ou nom d'un membre de l'équipe)
    for mention in set(re.findall(r"@([\w.\-+]+@[\w.\-]+|[\w\-]+)", text)):
        target = db.q1("SELECT email FROM users WHERE email=? OR (team_id=? AND name LIKE ?)",
                       (mention.lower(), user["team_id"] or -1, f"{mention}%"))
        if target:
            db.ex("INSERT OR IGNORE INTO shares VALUES (?, ?, ?)", (meeting_id, target["email"], db.now()))
            automations.send_mail(target["email"], f"{user['name']} vous a mentionné dans « {m['title']} »",
                                  f"{text}\n\n{settings.base_url}/reunions/{meeting_id}?onglet=notes")
    return {"ok": True, "id": cid, "name": user["name"]}


@router.delete("/commentaires/{comment_id}")
def delete_comment(request: Request, comment_id: int):
    user = account.require_user(request)
    db.ex("DELETE FROM comments WHERE id=? AND user_id=?", (comment_id, user["id"]))
    return {"ok": True}


class ActionReq(BaseModel):
    owner: str | None = None
    task: str | None = None
    due: str | None = None
    done: bool | None = None


def _action_meeting(request: Request, action_id: int) -> dict:
    a = db.q1("SELECT * FROM action_items WHERE id=?", (action_id,))
    if not a:
        raise HTTPException(404, "Action introuvable")
    _owner(request, a["meeting_id"], allow_editor=True)
    return a


@router.patch("/actions/{action_id}")
def patch_action(request: Request, action_id: int, body: ActionReq):
    _action_meeting(request, action_id)
    for col in ("owner", "task", "due"):
        val = getattr(body, col)
        if val is not None:
            db.ex(f"UPDATE action_items SET {col}=? WHERE id=?", (val.strip()[:300], action_id))
    if body.done is not None:
        db.ex("UPDATE action_items SET done=? WHERE id=?", (1 if body.done else 0, action_id))
    return {"ok": True}


@router.delete("/actions/{action_id}")
def delete_action(request: Request, action_id: int):
    _action_meeting(request, action_id)
    db.ex("DELETE FROM action_items WHERE id=?", (action_id,))
    return {"ok": True}


@router.post("/reunions/{meeting_id}/actions")
def add_action(request: Request, meeting_id: int, body: ActionReq):
    _owner(request, meeting_id, allow_editor=True)
    aid = db.ex("INSERT INTO action_items (meeting_id, owner, task, due, created_at) VALUES (?, ?, ?, ?, ?)",
                (meeting_id, (body.owner or "").strip()[:80], (body.task or "").strip()[:300],
                 (body.due or "non précisé").strip()[:60], db.now()))
    return {"ok": True, "id": aid}


# ------------------------------------------------------------------ direct : extension et enregistreur web

class LiveStart(BaseModel):
    title: str = "Réunion en direct"
    platform: str = "inperson"
    url: str = ""
    language: str = "auto"


@router.post("/direct/demarrer")
def live_start(request: Request, body: LiveStart):
    user = account.require_user(request)
    account.use_meeting(user)
    platform = body.platform if body.platform in ("meet", "zoom", "teams", "inperson") else "inperson"
    prefs = db.jload(user["settings_json"], {})
    mid = db.ex("INSERT INTO meetings (user_id, title, platform, meeting_url, started_at, language, status, private,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, 'live', ?, ?)",
                (user["id"], body.title.strip()[:200] or "Réunion en direct", platform, body.url[:500], db.now(),
                 body.language if body.language in ("fr", "en", "auto") else "auto",
                 1 if prefs.get("keep_private") else 0, db.now()))
    return {"id": mid, "url": f"{settings.base_url}/reunions/{mid}?onglet=transcription",
            "chunk_seconds": settings.live_chunk_seconds}


def _live(request: Request, meeting_id: int) -> dict:
    _, m = _owner(request, meeting_id)
    if m["status"] != "live":
        raise HTTPException(409, "Cette réunion n'est plus en direct")
    return m


@router.post("/direct/{meeting_id}/morceau")
async def live_chunk(request: Request, meeting_id: int, file: UploadFile = File(...), offset: float = Form(0),
                     speaker: str = Form("")):
    _live(request, meeting_id)
    data = await file.read()
    if len(data) < 800:  # morceau vide (silence, micro coupé)
        return {"ok": True, "added": 0}
    tmp = settings.data_dir / "live"
    tmp.mkdir(parents=True, exist_ok=True)
    dst = tmp / f"{meeting_id}_{int(offset * 1000)}_{secrets.token_hex(3)}.webm"
    dst.write_bytes(data)
    # Transcription en arrière-plan : la réponse part tout de suite, le texte arrive au prochain sondage.
    engine.submit(engine.live_chunk, meeting_id, dst, float(offset), speaker.strip()[:60] or None)
    return {"ok": True}


class Captions(BaseModel):
    lines: list[dict]


@router.post("/direct/{meeting_id}/sous-titres")
def live_captions(request: Request, meeting_id: int, body: Captions):
    _live(request, meeting_id)
    return {"ok": True, "added": engine.add_caption_lines(meeting_id, body.lines[:200])}


@router.post("/direct/{meeting_id}/terminer")
def live_stop(request: Request, meeting_id: int):
    _live(request, meeting_id)
    db.ex("UPDATE meetings SET status='processing' WHERE id=?", (meeting_id,))

    def done():
        import time as _t
        _t.sleep(3)  # laisse finir les derniers morceaux en cours de transcription
        engine.finalize(meeting_id)
    engine.submit(done)
    return {"ok": True, "url": f"{settings.base_url}/reunions/{meeting_id}"}


class BotReq(BaseModel):
    meeting_url: str
    title: str = ""
    language: str = "auto"


@router.post("/robot")
def send_bot(request: Request, body: BotReq):
    user = account.require_user(request)
    url = body.meeting_url.strip()
    if not re.match(r"^https://", url):
        raise HTTPException(400, "Collez le lien complet de la réunion (https://…)")
    account.use_meeting(user)
    platform = recall.platform_of(url)
    mid = db.ex("INSERT INTO meetings (user_id, title, platform, meeting_url, started_at, language, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, 'live', ?)",
                (user["id"], body.title.strip() or "Réunion en direct", platform, url, db.now(), body.language, db.now()))
    try:
        recall.send_bot(mid, url, f"Prise de notes {settings.brand_name} ({user['name']})")
    except recall.RecallError as exc:
        db.ex("UPDATE meetings SET status='error', error=? WHERE id=?", (str(exc), mid))
        raise HTTPException(503, str(exc)) from exc
    return {"ok": True, "id": mid, "url": f"/reunions/{mid}?onglet=transcription"}


# ------------------------------------------------------------------ chat IA multi-réunions

class ChatCreate(BaseModel):
    meeting_ids: list[int] = []
    question: str = ""


@router.post("/chat")
def chat_create(request: Request, body: ChatCreate):
    user = account.require_user(request)
    ids = [mid for mid in body.meeting_ids if account.meeting_access(user, mid)]
    title = body.question.strip()[:80] or "Nouvelle conversation"
    cid = db.ex("INSERT INTO chats (user_id, title, meeting_ids, created_at) VALUES (?, ?, ?, ?)",
                (user["id"], title, json.dumps(ids), db.now()))
    return {"id": cid}


@router.put("/chat/{chat_id}/reunions")
def chat_meetings(request: Request, chat_id: int, body: ChatCreate):
    user = account.require_user(request)
    ids = [mid for mid in body.meeting_ids if account.meeting_access(user, mid)]
    db.ex("UPDATE chats SET meeting_ids=? WHERE id=? AND user_id=?", (json.dumps(ids), chat_id, user["id"]))
    return {"ok": True}


@router.post("/chat/{chat_id}/messages")
def chat_message(request: Request, chat_id: int, body: Text):
    user = account.require_user(request)
    c = db.q1("SELECT * FROM chats WHERE id=? AND user_id=?", (chat_id, user["id"]))
    if not c:
        raise HTTPException(404, "Conversation introuvable")
    account.use_credit(user)
    try:
        answer = ai.chat(chat_id, body.body.strip(), user["language"])
    except ai.AIError as exc:
        raise HTTPException(502, str(exc)) from exc
    db.ex("INSERT INTO chat_messages (chat_id, role, content, created_at) VALUES (?, 'user', ?, ?)",
          (chat_id, body.body.strip(), db.now()))
    db.ex("INSERT INTO chat_messages (chat_id, role, content, created_at) VALUES (?, 'assistant', ?, ?)",
          (chat_id, answer, db.now()))
    if c["title"] == "Nouvelle conversation":
        db.ex("UPDATE chats SET title=? WHERE id=?", (body.body.strip()[:80], chat_id))
    from .main import _md
    return {"answer": answer, "html": _md(answer)}


@router.delete("/chat/{chat_id}")
def chat_delete(request: Request, chat_id: int):
    user = account.require_user(request)
    if db.q1("SELECT 1 FROM chats WHERE id=? AND user_id=?", (chat_id, user["id"])):
        db.ex("DELETE FROM chat_messages WHERE chat_id=?", (chat_id,))
        db.ex("DELETE FROM chats WHERE id=?", (chat_id,))
    return {"ok": True}


# ------------------------------------------------------------------ invites, outils, avis, assistance

class Idea(BaseModel):
    idea: str


@router.post("/invites/ameliorer")
def improve(request: Request, body: Idea):
    user = account.require_user(request)
    account.use_credit(user)
    try:
        return {"prompt": ai.improve_prompt(body.idea, user["language"])}
    except ai.AIError as exc:
        raise HTTPException(502, str(exc)) from exc


class ToolReq(BaseModel):
    text: str
    task: str = "resume"   # resume | actions | traduire | courriel
    language: str = "fr"


TOOL_PROMPTS = {
    "resume": "Résume ce texte en points clés.",
    "actions": "Extrais les actions à mener : qui, quoi, pour quand.",
    "traduire": "Traduis fidèlement ce texte.",
    "courriel": "Transforme ces notes en courriel de compte rendu clair.",
}


@router.post("/outils/texte")
def tool_text(request: Request, body: ToolReq):
    user = account.require_user(request)
    if not body.text.strip():
        raise HTTPException(400, "Collez un texte")
    account.use_credit(user)
    if settings.mock_providers:
        out = f"*Résultat simulé ({body.task})*\n\n" + "\n".join(f"- {s.strip()}" for s in body.text.split(".")[:6] if s.strip())
    else:
        try:
            out = ai._call(ai.SYSTEM.format(brand=settings.brand_name, lang=ai.LANG_NAMES.get(body.language, "français")),
                           [{"role": "user", "content": f"<texte>\n{body.text[:150000]}\n</texte>\n\n"
                                                        f"{TOOL_PROMPTS.get(body.task, TOOL_PROMPTS['resume'])}"}])
        except ai.AIError as exc:
            raise HTTPException(502, str(exc)) from exc
    from .main import _md
    return {"content": out, "html": _md(out)}


class Feedback(BaseModel):
    score: int
    comment: str = ""


@router.post("/avis")
def feedback(request: Request, body: Feedback):
    user = account.require_user(request)
    db.ex("INSERT INTO feedback (user_id, score, comment, created_at) VALUES (?, ?, ?, ?)",
          (user["id"], max(-1, min(body.score, 10)), body.comment[:2000], db.now()))
    return {"ok": True}


@router.get("/support")
def support_list(request: Request):
    user = account.require_user(request)
    return db.q("SELECT body, from_staff, created_at FROM support_messages WHERE user_id=? ORDER BY id", (user["id"],))


@router.post("/support")
def support_send(request: Request, body: Text):
    user = account.require_user(request)
    db.ex("INSERT INTO support_messages (user_id, body, created_at) VALUES (?, ?, ?)", (user["id"], body.body[:4000], db.now()))
    automations.send_mail(settings.mail_from, f"Assistance : message de {user['email']}", body.body[:4000])
    return {"ok": True}


@router.get("/recherche/reunions")
def search_meetings(request: Request, q: str = ""):
    user = account.require_user(request)
    rows = db.q("SELECT id, title, started_at FROM meetings WHERE user_id=? AND status='ready' AND title LIKE ? "
                "ORDER BY started_at DESC LIMIT 30", (user["id"], f"%{q}%"))
    return rows


_ = Path  # (garde l'import pour les annotations des fichiers temporaires)
