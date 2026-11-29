"""Pages HTML (rendu serveur). Les formulaires renvoient vers la page avec un message."""
from __future__ import annotations

import csv
import io
import json
import secrets
import logging
import time
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse

from . import account, ai, automations, billing, db, engine, queries
from .config import settings
from .main import flash, render

router = APIRouter()
log = logging.getLogger("plateforme.pages")


def go(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def safe_next(url: str | None) -> str:
    return url if url and url.startswith("/") and not url.startswith("//") else "/accueil"


# ================================================================== public

@router.get("/")
def home(request: Request):
    if account.current_user(request):
        return go("/accueil")
    prices = {p: billing.price(p, "month", "CIV")[0] for p in billing.PLANS}
    return render(request, "landing.html", plans=billing.PLANS, prices=prices)


@router.get("/tarifs")
def pricing(request: Request, pays: str = "CIV"):
    country = pays if pays in billing.COUNTRIES else "CIV"
    prices = {p: {per: billing.price(p, per, country) for per in ("month", "year")} for p in billing.PLANS}
    return render(request, "pricing.html", plans=billing.PLANS, prices=prices, country=country,
                  countries=billing.COUNTRIES, providers=billing.PROVIDERS)


@router.get("/aide")
def help_center(request: Request):
    return render(request, "help.html")


@router.get("/inscription")
def signup_page(request: Request, ref: str = "", email: str = ""):
    return render(request, "auth.html", mode="signup", ref=ref, email=email)


@router.post("/inscription")
def signup(request: Request, name: str = Form(...), email: str = Form(...), password: str = Form(...),
           ref: str = Form(""), language: str = Form("fr"), fp: str = Form("")):
    from . import verify
    if verify.is_disposable(email):
        return render(request, "auth.html", mode="signup", ref=ref, email=email, name=name,
                      error="Les adresses e-mail temporaires ne sont pas acceptées. Utilisez votre adresse habituelle.")
    try:
        uid = account.create_user(email, name, password, language, ref or None)
    except ValueError as exc:
        return render(request, "auth.html", mode="signup", error=str(exc), ref=ref, email=email, name=name)
    verify.on_signup(uid, email, fp, verify.client_ip(request))
    account.remember(request, db.q1("SELECT * FROM users WHERE id=?", (uid,)))
    return go("/verifier?bienvenue=1")


# ------------------------------------------------------------------ activation du forfait gratuit

@router.get("/verifier")
def verify_page(request: Request, canal: str = ""):
    user = account.require_user(request)
    if user.get("verified_at"):
        return go("/accueil")
    pending = db.q1("SELECT channel, target FROM verification_codes WHERE user_id=? AND expires_at > ? "
                    "ORDER BY id DESC LIMIT 1", (user["id"], db.now()))
    if canal not in ("whatsapp", "email"):
        canal = pending["channel"] if pending else "whatsapp"
    return render(request, "verify.html", user=user, canal=canal,
                  pending=pending, plan=billing.effective_plan(user))


@router.post("/verifier/envoyer")
def verify_send(request: Request, channel: str = Form(...), phone: str = Form("")):
    from . import verify
    user = account.require_user(request)
    try:
        code = verify.send_code(user, channel, phone)
    except verify.VerifyError as exc:
        flash(request, str(exc), "warn")
        return go(f"/verifier?canal={channel}")
    where = "sur WhatsApp" if channel == "whatsapp" else f"à {user['email']}"
    flash(request, f"Code envoyé {where}." + (f" Mode démonstration : votre code est {code}." if code else ""))
    return go(f"/verifier?canal={channel}")


@router.post("/verifier/code")
def verify_check(request: Request, code: str = Form(...)):
    from . import verify
    user = account.require_user(request)
    try:
        verify.check_code(user, code)
    except verify.VerifyError as exc:
        flash(request, str(exc), "warn")
        return go("/verifier")
    account.remember(request, db.q1("SELECT * FROM users WHERE id=?", (user["id"],)))
    flash(request, "Votre forfait gratuit est activé. Bonne première réunion !")
    return go("/accueil?bienvenue=1")


@router.get("/connexion")
def login_page(request: Request, suite: str = ""):
    return render(request, "auth.html", mode="login", suite=suite)


@router.post("/connexion")
def login(request: Request, email: str = Form(...), password: str = Form(...), suite: str = Form("")):
    user = db.q1("SELECT * FROM users WHERE email=?", (email.strip().lower(),))
    if not user or not account.check_password(password, user["password_hash"]):
        return render(request, "auth.html", mode="login", error="Adresse ou mot de passe incorrect.", email=email)
    account.remember(request, user)
    return go(safe_next(suite))


@router.get("/deconnexion")
def logout(request: Request):
    request.session.clear()
    return go("/")


@router.get("/r/{token}")
def public_meeting(request: Request, token: str):
    m = db.q1("SELECT id FROM meetings WHERE share_token=?", (token,))
    if not m:
        raise HTTPException(404, "Lien de partage invalide")
    meeting, role = account.meeting_access(account.current_user(request), m["id"], token)
    return _meeting_page(request, meeting, role, "rapport", public=True)


# ================================================================== accueil et agenda

@router.get("/accueil")
def dashboard(request: Request):
    user = account.require_user(request)
    day_start = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
    upcoming = db.q("SELECT * FROM meetings WHERE user_id=? AND status='scheduled' AND scheduled_at < ? "
                    "ORDER BY scheduled_at LIMIT 5", (user["id"], day_start + 7 * 86400))
    today = queries.decorate(db.q("SELECT * FROM meetings WHERE user_id=? AND archived=0 AND status != 'scheduled' "
                                  "AND started_at >= ? ORDER BY started_at DESC", (user["id"], day_start)))
    recent = queries.decorate(db.q("SELECT * FROM meetings WHERE user_id=? AND archived=0 AND status='ready' "
                                   "ORDER BY started_at DESC LIMIT 5", (user["id"],)))
    actions = db.q("SELECT a.*, m.title FROM action_items a JOIN meetings m ON m.id=a.meeting_id "
                   "WHERE m.user_id=? AND m.archived=0 AND a.done=0 ORDER BY a.id DESC LIMIT 6", (user["id"],))
    week = db.q1("SELECT COUNT(*) AS n, COALESCE(SUM(duration_s), 0) AS s FROM meetings WHERE user_id=? "
                 "AND status='ready' AND started_at >= ?", (user["id"], time.time() - 7 * 86400))
    return render(request, "dashboard.html", user=user, nav="accueil", title="Accueil", upcoming=upcoming,
                  today=today, recent=recent, actions=actions, week=week)


@router.get("/agenda")
def agenda(request: Request):
    user = account.require_user(request)
    items = db.q("SELECT * FROM meetings WHERE user_id=? AND status='scheduled' ORDER BY scheduled_at", (user["id"],))
    past = db.q("SELECT * FROM meetings WHERE user_id=? AND scheduled_at IS NOT NULL AND status != 'scheduled' "
                "ORDER BY scheduled_at DESC LIMIT 10", (user["id"],))
    return render(request, "agenda.html", user=user, nav="agenda", title="Agenda", items=items, past=past,
                  now=time.time())


@router.post("/agenda")
def agenda_add(request: Request, meeting_url: str = Form(...), title: str = Form(""), when_ts: str = Form(""),
               language: str = Form("auto")):
    from . import recall
    user = account.require_user(request)
    url = meeting_url.strip()
    try:
        join_at = float(when_ts) / 1000
    except ValueError:
        join_at = 0
    if not url.startswith("https://"):
        flash(request, "Collez le lien complet de la réunion (https://…).", "warn")
        return go("/agenda")
    if join_at < time.time() - 300:
        flash(request, "Choisissez une date et une heure à venir.", "warn")
        return go("/agenda")
    try:
        account.use_meeting(user)
    except account.QuotaError:
        flash(request, "Vous avez atteint la limite de réunions de votre forfait ce mois-ci.", "warn")
        return go("/agenda")
    mid = db.ex("INSERT INTO meetings (user_id, title, platform, meeting_url, started_at, scheduled_at, language, status,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'scheduled', ?)",
                (user["id"], title.strip()[:200] or "Réunion prévue", recall.platform_of(url), url, join_at, join_at,
                 language if language in ("fr", "en") else "auto", db.now()))
    try:
        recall.send_bot(mid, url, f"Prise de notes {settings.brand_name} ({user['name']})", join_at=join_at)
    except recall.RecallError as exc:
        db.ex("DELETE FROM meetings WHERE id=?", (mid,))
        flash(request, str(exc), "warn")
        return go("/agenda")
    flash(request, "C'est noté : le robot rejoindra la réunion à l'heure prévue.")
    return go("/agenda")


@router.post("/agenda/{meeting_id}/annuler")
def agenda_cancel(request: Request, meeting_id: int):
    from . import recall
    user = account.require_user(request)
    m = db.q1("SELECT * FROM meetings WHERE id=? AND user_id=? AND status='scheduled'", (meeting_id, user["id"]))
    if not m:
        raise HTTPException(404, "Réunion introuvable")
    try:
        recall.cancel_bot(m["bot_id"])
    except Exception:  # noqa: BLE001 — on retire la réunion de l'agenda quoi qu'il arrive
        log.exception("Annulation du robot %s impossible", m["bot_id"])
    db.ex("DELETE FROM meetings WHERE id=?", (meeting_id,))
    flash(request, "Réunion retirée de l'agenda.")
    return go("/agenda")


# ================================================================== réunions

@router.get("/reunions")
def meetings(request: Request, vue: str = "chronologie", q: str = "", tri: str = "recent", plateforme: str = "",
             etiquette: str = "", intervenant: str = "", du: str = "", au: str = ""):
    user = account.require_user(request)
    if q:  # la barre de recherche de « Réunions » cherche aussi dans les transcriptions et les rapports
        return go("/recherche?" + request.url.query)
    items = queries.list_meetings(user, q=q, sort=tri, platform=plateforme, tag=etiquette, speaker=intervenant,
                                  date_from=du, date_to=au)
    return render(request, "meetings.html", user=user, items=items, vue=vue, q=q, tri=tri, plateforme=plateforme,
                  etiquette=etiquette, intervenant=intervenant, du=du, au=au, nav="reunions",
                  title="Réunions", tags=queries.all_tags(user), speakers=queries.all_speakers(user),
                  live=[i for i in items if i["status"] in ("live", "processing")])


@router.get("/recherche")
def search(request: Request, q: str = "", vue: str = "chronologie", tri: str = "relevance", plateforme: str = "",
           etiquette: str = "", intervenant: str = "", du: str = "", au: str = ""):
    user = account.require_user(request)
    has_query = any((q, plateforme, etiquette, intervenant, du, au))
    items = queries.list_meetings(user, q=q, scope="all", sort=tri if q else "recent", platform=plateforme,
                                  tag=etiquette, speaker=intervenant, date_from=du, date_to=au) if has_query else []
    return render(request, "meetings.html", user=user, items=items, vue=vue, q=q, tri=tri, plateforme=plateforme,
                  etiquette=etiquette, intervenant=intervenant, du=du, au=au, nav="recherche", title="Recherche",
                  search_mode=True, has_query=has_query, tags=queries.all_tags(user),
                  speakers=queries.all_speakers(user))


@router.get("/partages")
def shared_with_me(request: Request, vue: str = "chronologie", q: str = "", tri: str = "recent"):
    user = account.require_user(request)
    items = queries.list_meetings(user, q=q, scope="shared", sort=tri)
    return render(request, "meetings.html", user=user, items=items, vue=vue, q=q, tri=tri, nav="partages",
                  title="Partagé avec moi", shared_mode=True, tags=[], speakers=[])


@router.get("/archive")
def archive(request: Request, vue: str = "chronologie", q: str = "", tri: str = "recent"):
    user = account.require_user(request)
    items = queries.list_meetings(user, q=q, archived=True, sort=tri)
    return render(request, "meetings.html", user=user, items=items, vue=vue, q=q, tri=tri, nav="archive",
                  title="Réunions archivées", archive_mode=True, tags=[], speakers=[])


@router.get("/reunions/{meeting_id}")
def meeting_page(request: Request, meeting_id: int, onglet: str = "rapport"):
    user = account.require_user(request)
    meeting, role = account.meeting_access(user, meeting_id)
    return _meeting_page(request, meeting, role, onglet, user=user)


def _meeting_page(request: Request, meeting: dict, role: str, tab: str, user: dict | None = None, public: bool = False):
    mid = meeting["id"]
    segments = db.q("SELECT * FROM segments WHERE meeting_id=? ORDER BY start_s, id", (mid,))
    ctx = dict(
        m=queries.decorate([meeting])[0], role=role, tab=tab, public=public, segments=segments,
        participants=queries.participants(mid),
        actions=db.q("SELECT * FROM action_items WHERE meeting_id=? ORDER BY done, id", (mid,)),
        outputs=db.q("SELECT * FROM ai_outputs WHERE meeting_id=? ORDER BY id DESC", (mid,)),
        quick=ai.QUICK_SHOWN, owner=db.q1("SELECT id, name, email FROM users WHERE id=?", (meeting["user_id"],)),
    )
    if user:
        ctx.update(
            related=queries.related(meeting),
            note=(db.q1("SELECT body FROM notes WHERE meeting_id=? AND user_id=?", (mid, user["id"])) or {}).get("body", ""),
            comments=db.q("SELECT c.*, u.name FROM comments c JOIN users u ON u.id=c.user_id WHERE meeting_id=? "
                          "ORDER BY c.id", (mid,)),
            shares=db.q("SELECT * FROM shares WHERE meeting_id=?", (mid,)),
            spaces=queries.visible_spaces(user),
            in_spaces=[r["space_id"] for r in db.q("SELECT space_id FROM space_meetings WHERE meeting_id=?", (mid,))],
            workflows=db.q("SELECT * FROM workflows WHERE user_id=?", (user["id"],)),
            runs=db.q("SELECT r.*, w.name FROM workflow_runs r JOIN workflows w ON w.id=r.workflow_id "
                      "WHERE r.meeting_id=? ORDER BY r.id DESC", (mid,)),
            prompts=db.q("SELECT * FROM prompts WHERE user_id=? OR (shared=1 AND team_id=?) ORDER BY group_name, title",
                         (user["id"], user["team_id"] or -1)),
            team=db.q("SELECT name, email FROM users WHERE team_id=? AND id != ?", (user["team_id"], user["id"]))
            if user["team_id"] else [],
        )
    return render(request, "meeting.html", user=user, nav="reunions", **ctx)


@router.post("/reunions/importer")
async def upload(request: Request, file: UploadFile = File(...), title: str = Form(""), language: str = Form("auto"),
                 platform: str = Form("upload")):
    user = account.require_user(request)
    account.use_meeting(user)
    name = file.filename or "enregistrement"
    is_text = name.lower().endswith((".txt", ".vtt", ".srt"))
    mid = db.ex("INSERT INTO meetings (user_id, title, platform, started_at, language, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, 'processing', ?)",
                (user["id"], title.strip() or "Réunion importée", "text" if is_text else platform, db.now(),
                 language, db.now()))
    if is_text:
        raw = (await file.read()).decode("utf-8", errors="replace")
        engine.import_transcript_text(mid, raw)
        engine.submit(engine.finalize, mid)
    else:
        up = settings.data_dir / "uploads"
        up.mkdir(parents=True, exist_ok=True)
        dst = up / f"{mid}_{secrets.token_hex(4)}{Path(name).suffix[:8]}"
        with dst.open("wb") as fh:
            while chunk := await file.read(1 << 20):
                fh.write(chunk)
        engine.submit(engine.process_upload, mid, dst)
    flash(request, "Fichier reçu. La transcription et le rapport arrivent dans quelques minutes.")
    return go(f"/reunions/{mid}?onglet=transcription")


@router.get("/enregistrer")
def record_page(request: Request):
    user = account.require_user(request)
    return render(request, "record.html", user=user, nav="reunions", chunk=settings.live_chunk_seconds)


@router.get("/reunions/{meeting_id}/export")
def export(request: Request, meeting_id: int, format: str = "txt", token: str = ""):
    user = account.current_user(request)
    m, _ = account.meeting_access(user, meeting_id, token or None)
    segs = db.q("SELECT * FROM segments WHERE meeting_id=? ORDER BY start_s, id", (meeting_id,))
    base = "".join(c for c in m["title"] if c.isalnum() or c in " -_")[:60].strip() or "reunion"
    if format == "srt":
        def stamp(s):
            h, r = divmod(int(s), 3600)
            mi, se = divmod(r, 60)
            return f"{h:02d}:{mi:02d}:{se:02d},000"
        body = "\n".join(f"{i + 1}\n{stamp(s['start_s'])} --> {stamp((segs[i + 1]['start_s'] if i + 1 < len(segs) else s['start_s'] + 5))}"
                         f"\n{s['speaker']}: {s['text']}\n" for i, s in enumerate(segs))
        mime, ext = "application/x-subrip", "srt"
    elif format == "md":
        body = automations.report_markdown(m) + "\n\n## Transcription\n\n" + "\n\n".join(
            f"**{s['speaker']}** [{engine.fmt_ts(s['start_s'])}] {s['text']}" for s in segs)
        mime, ext = "text/markdown", "md"
    elif format == "json":
        body = json.dumps({"title": m["title"], "started_at": m["started_at"], "duration_s": m["duration_s"],
                           "report": db.jload(m["report_json"], {}),
                           "segments": [{k: s[k] for k in ("speaker", "start_s", "text", "mark")} for s in segs]},
                          ensure_ascii=False, indent=2)
        mime, ext = "application/json", "json"
    elif format == "pdf":
        from . import exports
        return StreamingResponse(io.BytesIO(exports.meeting_pdf(m, segs)), media_type="application/pdf",
                                 headers={"Content-Disposition": _disposition(f"{base}.pdf")})
    elif format == "doc":  # Word ouvre ce HTML simple sans problème
        body = "<html><meta charset='utf-8'><body>" + render(request, "export_doc.html", m=queries.decorate([m])[0],
                                                              segments=segs).body.decode() + "</body></html>"
        mime, ext = "application/msword", "doc"
    else:
        body = f"{m['title']}\n\n" + "\n".join(f"[{engine.fmt_ts(s['start_s'])}] {s['speaker']} : {s['text']}" for s in segs)
        mime, ext = "text/plain", "txt"
    return StreamingResponse(io.BytesIO(body.encode("utf-8")), media_type=f"{mime}; charset=utf-8",
                             headers={"Content-Disposition": _disposition(f"{base}.{ext}")})


def _disposition(name: str) -> str:
    import unicodedata
    from urllib.parse import quote
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode() or "reunion"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"


@router.get("/reunions/{meeting_id}/audio")
def report_audio(request: Request, meeting_id: int, token: str = ""):
    m, _ = account.meeting_access(account.current_user(request), meeting_id, token or None)
    if not m["audio_path"] or not Path(m["audio_path"]).exists():
        raise HTTPException(404, "Pas encore de version audio")
    return FileResponse(m["audio_path"], media_type="audio/mpeg")


# ================================================================== actions à suivre

@router.get("/actions")
def actions_page(request: Request, filtre: str = "ouvertes", qui: str = ""):
    user = account.require_user(request)
    where = "m.user_id=? AND m.archived=0"
    params: list = [user["id"]]
    if filtre == "ouvertes":
        where += " AND a.done=0"
    elif filtre == "faites":
        where += " AND a.done=1"
    if qui:
        where += " AND a.owner=?"
        params.append(qui)
    items = db.q(f"SELECT a.*, m.title, m.started_at FROM action_items a JOIN meetings m ON m.id=a.meeting_id "
                 f"WHERE {where} ORDER BY a.done, m.started_at DESC", params)
    owners = [r["owner"] for r in db.q("SELECT DISTINCT a.owner FROM action_items a JOIN meetings m ON m.id=a.meeting_id"
                                       " WHERE m.user_id=? ORDER BY a.owner", (user["id"],))]
    return render(request, "actions.html", user=user, items=items, filtre=filtre, qui=qui, owners=owners, nav="actions")


# ================================================================== espaces

@router.get("/espaces")
def spaces(request: Request, filtre: str = "tous"):
    user = account.require_user(request)
    which = {"tous": "all", "miens": "mine", "partages": "shared"}.get(filtre, "all")
    return render(request, "spaces.html", user=user, items=queries.visible_spaces(user, which), filtre=filtre,
                  nav="espaces", team=db.q("SELECT name, email FROM users WHERE team_id=? AND id != ?",
                                           (user["team_id"], user["id"])) if user["team_id"] else [])


@router.post("/espaces")
def create_space(request: Request, name: str = Form(...), icon: str = Form(""), members: str = Form(""),
                 can_add: str = Form(""), can_manage: str = Form(""), visibility: str = Form("invited"),
                 auto_rule: str = Form("")):
    user = account.require_user(request)
    sid = db.ex("INSERT INTO spaces (owner_id, name, icon, members_can_add, members_can_manage, visibility, auto_rule,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (user["id"], name.strip()[:80], "", 1 if can_add else 0, 1 if can_manage else 0,
                 visibility if visibility in ("invited", "team") else "invited", auto_rule.strip()[:60], db.now()))
    for email in {e.strip().lower() for e in members.replace(";", ",").split(",") if "@" in e}:
        db.ex("INSERT OR IGNORE INTO space_members VALUES (?, ?)", (sid, email))
        automations.send_mail(email, f"{user['name']} vous invite dans l'espace « {name} »",
                              f"Ouvrez l'espace : {settings.base_url}/espaces/{sid}")
    flash(request, "Espace créé.")
    return go(f"/espaces/{sid}")


@router.get("/espaces/{space_id}")
def space_page(request: Request, space_id: int, vue: str = "chronologie", q: str = ""):
    user = account.require_user(request)
    sp = queries.can_open_space(user, space_id)
    if not sp:
        raise HTTPException(404, "Espace introuvable")
    items = queries.list_meetings(user, q=q, scope="any", space_id=space_id)
    return render(request, "meetings.html", user=user, items=items, vue=vue, q=q, tri="recent", nav="espaces",
                  title=sp["name"], space=sp, tags=[], speakers=[])


@router.post("/espaces/{space_id}/supprimer")
def delete_space(request: Request, space_id: int):
    user = account.require_user(request)
    db.ex("DELETE FROM space_meetings WHERE space_id IN (SELECT id FROM spaces WHERE id=? AND owner_id=?)",
          (space_id, user["id"]))
    db.ex("DELETE FROM space_members WHERE space_id IN (SELECT id FROM spaces WHERE id=? AND owner_id=?)",
          (space_id, user["id"]))
    db.ex("DELETE FROM spaces WHERE id=? AND owner_id=?", (space_id, user["id"]))
    flash(request, "Espace supprimé (les réunions sont conservées).")
    return go("/espaces")


# ================================================================== chat IA

@router.get("/chat")
@router.get("/chat/{chat_id}")
def chat_page(request: Request, chat_id: int | None = None, q: str = ""):
    user = account.require_user(request)
    chats = db.q("SELECT * FROM chats WHERE user_id=? AND title LIKE ? ORDER BY id DESC", (user["id"], f"%{q}%"))
    current, messages, selected = None, [], []
    if chat_id:
        current = db.q1("SELECT * FROM chats WHERE id=? AND user_id=?", (chat_id, user["id"]))
        if not current:
            raise HTTPException(404, "Conversation introuvable")
        messages = db.q("SELECT * FROM chat_messages WHERE chat_id=? ORDER BY id", (chat_id,))
        ids = json.loads(current["meeting_ids"] or "[]")
        selected = db.q(f"SELECT id, title, started_at FROM meetings WHERE id IN ({','.join('?' * len(ids)) or 'NULL'})", ids)
    all_meetings = db.q("SELECT id, title, started_at FROM meetings WHERE user_id=? AND status='ready' AND archived=0 "
                        "ORDER BY started_at DESC LIMIT 200", (user["id"],))
    return render(request, "chat.html", user=user, chats=chats, current=current, messages=messages, selected=selected,
                  all_meetings=all_meetings, nav="chat", q=q)


@router.get("/chat/{chat_id}/export")
def chat_export(request: Request, chat_id: int, format: str = "pdf"):
    from . import exports
    user = account.require_user(request)
    current = db.q1("SELECT * FROM chats WHERE id=? AND user_id=?", (chat_id, user["id"]))
    if not current:
        raise HTTPException(404, "Conversation introuvable")
    messages = db.q("SELECT * FROM chat_messages WHERE chat_id=? ORDER BY id", (chat_id,))
    ids = json.loads(current["meeting_ids"] or "[]")
    meetings = db.q(f"SELECT id, title FROM meetings WHERE id IN ({','.join('?' * len(ids)) or 'NULL'})", ids)
    base = "".join(c for c in current["title"] if c.isalnum() or c in " -_")[:60].strip() or "discussion"
    name = user.get("name") or "Vous"
    if format == "pdf":
        body, mime, ext = exports.chat_pdf(current, messages, meetings, name), "application/pdf", "pdf"
    elif format == "doc":
        body, mime, ext = exports.chat_doc_html(current, messages, meetings, name).encode(), "application/msword", "doc"
    elif format == "md":
        body, mime, ext = exports.chat_text(current, messages, meetings, name, True).encode(), "text/markdown; charset=utf-8", "md"
    else:
        body, mime, ext = exports.chat_text(current, messages, meetings, name, False).encode(), "text/plain; charset=utf-8", "txt"
    return StreamingResponse(io.BytesIO(body), media_type=mime,
                             headers={"Content-Disposition": _disposition(f"{base}.{ext}")})


# ================================================================== invites IA

@router.get("/invites")
def prompts_page(request: Request, onglet: str = "miennes"):
    user = account.require_user(request)
    if onglet == "equipe":
        items = db.q("SELECT p.*, u.name AS author FROM prompts p JOIN users u ON u.id=p.user_id WHERE p.shared=1 "
                     "AND p.team_id=? ORDER BY group_name, title", (user["team_id"] or -1,))
    elif onglet == "explorer":
        items = [{"id": None, "group_name": "Galerie", "title": label, "prompt": prompt, "key": key}
                 for key, label, prompt in ai.QUICK_PROMPTS]
    else:
        items = db.q("SELECT * FROM prompts WHERE user_id=? ORDER BY group_name, title", (user["id"],))
    groups: dict[str, list] = {}
    for p in items:
        groups.setdefault(p["group_name"] or "Sans groupe", []).append(p)
    return render(request, "prompts.html", user=user, groups=groups, onglet=onglet, nav="invites")


@router.post("/invites")
def save_prompt(request: Request, title: str = Form(...), prompt: str = Form(...), group_name: str = Form(""),
                shared: str = Form(""), prompt_id: str = Form("")):
    user = account.require_user(request)
    team = user["team_id"] if shared else None
    if prompt_id:
        db.ex("UPDATE prompts SET title=?, prompt=?, group_name=?, shared=?, team_id=? WHERE id=? AND user_id=?",
              (title[:120], prompt[:4000], group_name[:60], 1 if shared else 0, team, int(prompt_id), user["id"]))
    else:
        db.ex("INSERT INTO prompts (user_id, team_id, group_name, title, prompt, shared, created_at) VALUES (?,?,?,?,?,?,?)",
              (user["id"], team, group_name[:60], title[:120], prompt[:4000], 1 if shared else 0, db.now()))
    flash(request, "Invite enregistrée.")
    return go("/invites")


@router.post("/invites/{prompt_id}/supprimer")
def delete_prompt(request: Request, prompt_id: int):
    user = account.require_user(request)
    db.ex("DELETE FROM prompts WHERE id=? AND user_id=?", (prompt_id, user["id"]))
    return go("/invites")


# ================================================================== flux de travail

@router.get("/flux")
def workflows_page(request: Request, modeles: str = "", integration: str = ""):
    user = account.require_user(request)
    items = db.q("SELECT * FROM workflows WHERE user_id=? ORDER BY id DESC", (user["id"],))
    for w in items:
        w["steps"] = db.jload(w["steps_json"], [])
        w["runs"] = db.q("SELECT * FROM workflow_runs WHERE workflow_id=? ORDER BY id DESC LIMIT 5", (w["id"],))
    tpl = ([t for t in automations.TEMPLATES if t["integration"] == integration] if integration
           else [t for t in automations.TEMPLATES if t["key"] in automations.FEATURED])
    return render(request, "workflows.html", user=user, items=items, templates_list=tpl, show_templates=bool(modeles)
                  or not items, integration=integration, integrations=automations.INTEGRATIONS, nav="flux")


@router.post("/flux")
def save_workflow(request: Request, name: str = Form(...), template: str = Form(""), steps_json: str = Form(""),
                  condition_json: str = Form("{}"), workflow_id: str = Form("")):
    user = account.require_user(request)
    if template and not steps_json:
        t = automations.TEMPLATES_BY_KEY[template]
        steps_json, condition_json = json.dumps(t["steps"]), json.dumps(t.get("condition", {}))
    try:
        steps, cond = json.loads(steps_json or "[]"), json.loads(condition_json or "{}")
    except ValueError:
        flash(request, "Étapes illisibles.", "warn")
        return go("/flux")
    if workflow_id:
        db.ex("UPDATE workflows SET name=?, steps_json=?, condition_json=? WHERE id=? AND user_id=?",
              (name[:120], json.dumps(steps), json.dumps(cond), int(workflow_id), user["id"]))
        wid = int(workflow_id)
    else:
        wid = db.ex("INSERT INTO workflows (user_id, name, steps_json, condition_json, created_at) VALUES (?,?,?,?,?)",
                    (user["id"], name[:120], json.dumps(steps), json.dumps(cond), db.now()))
    flash(request, "Flux de travail enregistré. Complétez les adresses manquantes si besoin.")
    return go(f"/flux/{wid}")


@router.get("/flux/{wid}")
def workflow_page(request: Request, wid: int):
    user = account.require_user(request)
    wf = db.q1("SELECT * FROM workflows WHERE id=? AND user_id=?", (wid, user["id"]))
    if not wf:
        raise HTTPException(404, "Flux introuvable")
    wf["steps"], wf["condition"] = db.jload(wf["steps_json"], []), db.jload(wf["condition_json"], {})
    runs = db.q("SELECT r.*, m.title FROM workflow_runs r LEFT JOIN meetings m ON m.id=r.meeting_id "
                "WHERE r.workflow_id=? ORDER BY r.id DESC LIMIT 30", (wid,))
    recent = db.q("SELECT id, title FROM meetings WHERE user_id=? AND status='ready' ORDER BY started_at DESC LIMIT 20",
                  (user["id"],))
    return render(request, "workflow.html", user=user, wf=wf, runs=runs, recent=recent, quick=ai.QUICK_PROMPTS,
                  spaces=queries.visible_spaces(user, "mine"), nav="flux")


@router.post("/flux/{wid}/basculer")
def toggle_workflow(request: Request, wid: int):
    user = account.require_user(request)
    db.ex("UPDATE workflows SET enabled=1-enabled WHERE id=? AND user_id=?", (wid, user["id"]))
    return go(request.headers.get("referer") or "/flux")


@router.post("/flux/{wid}/supprimer")
def delete_workflow(request: Request, wid: int):
    user = account.require_user(request)
    db.ex("DELETE FROM workflows WHERE id=? AND user_id=?", (wid, user["id"]))
    return go("/flux")


@router.post("/flux/{wid}/tester")
def test_workflow(request: Request, wid: int, meeting_id: int = Form(...)):
    user = account.require_user(request)
    wf = db.q1("SELECT * FROM workflows WHERE id=? AND user_id=?", (wid, user["id"]))
    m, _ = account.meeting_access(user, meeting_id)
    try:
        status, msg = automations.run_workflow(wf, m, force=True)
    except Exception as exc:  # noqa: BLE001
        status, msg = "error", str(exc)[:300]
    db.ex("INSERT INTO workflow_runs (workflow_id, meeting_id, status, log, created_at) VALUES (?,?,?,?,?)",
          (wid, meeting_id, status, msg, db.now()))
    flash(request, f"Test : {msg}", "ok" if status == "ok" else "warn")
    return go(f"/flux/{wid}")


# ================================================================== rapports

def _report_rows(user: dict, q: str, nb: str, intervenant: str, plateforme: str, tri: str) -> list[dict]:
    rows = queries.list_meetings(user, q=q, platform=plateforme, speaker=intervenant, limit=1000,
                                 sort={"date": "recent", "date_asc": "oldest", "duree": "longest", "titre": "title"}.get(tri, "recent"))
    if nb:
        rows = [r for r in rows if len(r["speakers"]) == int(nb)]
    return rows


@router.get("/rapports")
def reports(request: Request, q: str = "", nb: str = "", intervenant: str = "", plateforme: str = "", tri: str = "date"):
    user = account.require_user(request)
    rows = _report_rows(user, q, nb, intervenant, plateforme, tri)
    total = sum(r["duration_s"] or 0 for r in rows)
    counts = {}
    for r in queries.list_meetings(user, limit=1000):
        counts[len(r["speakers"])] = counts.get(len(r["speakers"]), 0) + 1
    plat = db.q("SELECT platform, COUNT(*) n FROM meetings WHERE user_id=? AND archived=0 GROUP BY platform", (user["id"],))
    return render(request, "reports.html", user=user, rows=rows, q=q, nb=nb, intervenant=intervenant,
                  plateforme=plateforme, tri=tri, total=total, counts=counts, plat=plat,
                  speakers=queries.all_speakers(user), nav="rapports")


@router.get("/rapports.csv")
def reports_csv(request: Request, q: str = "", nb: str = "", intervenant: str = "", plateforme: str = "", tri: str = "date"):
    user = account.require_user(request)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Début", "Titre", "Durée (min)", "Nombre d'intervenants", "Intervenants", "Plateforme", "Lien"])
    for r in _report_rows(user, q, nb, intervenant, plateforme, tri):
        w.writerow([time.strftime("%d/%m/%Y %H:%M", time.localtime(r["started_at"] or 0)), r["title"],
                    round((r["duration_s"] or 0) / 60), len(r["speakers"]), ", ".join(r["speakers"]), r["platform"],
                    f"{settings.base_url}/reunions/{r['id']}"])
    data = "﻿" + buf.getvalue()  # BOM : Excel lit les accents correctement
    return StreamingResponse(io.BytesIO(data.encode("utf-8")), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": 'attachment; filename="rapport_reunions.csv"'})


# ================================================================== outils IA, parrainage, paramètres

@router.get("/outils")
def tools(request: Request):
    # Outils IA retirés : « Importer » et « Enregistrer » font la même chose depuis « Nouvelle réunion ».
    account.require_user(request)
    return go("/reunions")


@router.get("/parrainage")
def referral(request: Request):
    user = account.require_user(request)
    items = db.q("SELECT * FROM referrals WHERE referrer_id=? ORDER BY id DESC", (user["id"],))
    return render(request, "referral.html", user=user, items=items, nav="parrainage",
                  link=f"{settings.base_url}/inscription?ref={user['referral_code']}")


@router.post("/parrainage")
def invite_friend(request: Request, email: str = Form(...)):
    user = account.require_user(request)
    email = email.strip().lower()
    if "@" not in email:
        flash(request, "Adresse invalide.", "warn")
        return go("/parrainage")
    if not db.q1("SELECT 1 FROM referrals WHERE referrer_id=? AND email=?", (user["id"], email)):
        db.ex("INSERT INTO referrals (referrer_id, email, created_at) VALUES (?, ?, ?)", (user["id"], email, db.now()))
    automations.send_mail(email, f"{user['name']} vous invite à essayer {settings.brand_name}",
                          f"{settings.brand_tagline}\n\nCréez votre compte gratuit : "
                          f"{settings.base_url}/inscription?ref={user['referral_code']}&email={email}")
    flash(request, f"Invitation envoyée à {email}.")
    return go("/parrainage")


@router.get("/parametres")
def settings_page(request: Request, onglet: str = "profil"):
    user = account.require_user(request)
    team = db.q1("SELECT * FROM teams WHERE id=?", (user["team_id"],)) if user["team_id"] else None
    members = db.q("SELECT id, name, email, team_role FROM users WHERE team_id=?", (user["team_id"],)) if team else []
    invites = db.q("SELECT * FROM team_invites WHERE team_id=?", (user["team_id"],)) if team else []
    payments = db.q("SELECT * FROM payments WHERE user_id=? ORDER BY id DESC", (user["id"],))
    integrations = {r["kind"]: db.jload(r["config_json"], {}) for r in
                    db.q("SELECT * FROM integrations WHERE user_id=?", (user["id"],))}
    return render(request, "settings.html", user=user, onglet=onglet, team=team, members=members, invites=invites,
                  payments=payments, status=settings.platform_status(), integrations=integrations, nav={"integrations": "integrations", "facturation": "facturation"}.get(onglet, "parametres"),
                  plan=billing.PLANS[billing.effective_plan(user)], plans=billing.PLANS,
                  prefs=db.jload(user["settings_json"], {}))


@router.post("/parametres/profil")
def save_profile(request: Request, name: str = Form(...), language: str = Form("fr"), voice: str = Form("female"),
                 phone: str = Form(""), whatsapp_auto: str = Form(""), keep_private: str = Form(""),
                 email_report: str = Form(""), email_report_to: str = Form("")):
    user = account.require_user(request)
    phone = "".join(c for c in phone if c.isdigit())
    if phone and db.q1("SELECT 1 FROM users WHERE phone=? AND id != ?", (phone, user["id"])):
        flash(request, "Ce numéro WhatsApp est déjà relié à un autre compte.", "warn")
        return go("/parametres?onglet=profil")
    prefs = db.jload(user["settings_json"], {})
    extra = ", ".join(e.strip() for e in email_report_to.replace(";", ",").split(",") if "@" in e)[:500]
    prefs.update(whatsapp_auto=bool(whatsapp_auto), keep_private=bool(keep_private),
                 email_report=bool(email_report), email_report_to=extra)
    db.ex("UPDATE users SET name=?, language=?, voice=?, phone=?, settings_json=? WHERE id=?",
          (name.strip()[:80], language if language in ("fr", "en", "sw", "wo") else "fr",
           voice if voice in ("female", "male") else "female", phone or None, json.dumps(prefs), user["id"]))
    request.session["lang"] = language
    flash(request, "Préférences enregistrées.")
    return go("/parametres?onglet=profil")


@router.post("/parametres/mot-de-passe")
def change_password(request: Request, current: str = Form(...), new: str = Form(...)):
    user = account.require_user(request)
    if not account.check_password(current, user["password_hash"]) or len(new) < 8:
        flash(request, "Mot de passe actuel incorrect, ou nouveau mot de passe trop court (8 caractères).", "warn")
    else:
        db.ex("UPDATE users SET password_hash=? WHERE id=?", (account.hash_password(new), user["id"]))
        flash(request, "Mot de passe modifié.")
    return go("/parametres?onglet=profil")


@router.post("/parametres/jeton")
def regenerate_token(request: Request):
    user = account.require_user(request)
    db.ex("UPDATE users SET api_token=? WHERE id=?", (secrets.token_urlsafe(24), user["id"]))
    flash(request, "Nouveau code de connexion créé. Reconnectez l'extension.")
    return go("/parametres?onglet=extension")


@router.post("/parametres/integration")
def save_integration(request: Request, kind: str = Form(...), url: str = Form("")):
    user = account.require_user(request)
    if kind not in ("slack", "webhook"):
        raise HTTPException(400, "Intégration inconnue")
    if url and not url.startswith("https://"):
        flash(request, "L'adresse doit commencer par https://", "warn")
    else:
        db.ex("INSERT OR REPLACE INTO integrations VALUES (?, ?, ?)", (user["id"], kind, json.dumps({"url": url})))
        flash(request, "Intégration enregistrée.")
    return go("/parametres?onglet=integrations")


@router.post("/parametres/equipe")
def team_invite(request: Request, emails: str = Form(...), team_name: str = Form("")):
    user = account.require_user(request)
    if not user["team_id"]:
        tid = db.ex("INSERT INTO teams (name, owner_id, created_at) VALUES (?, ?, ?)",
                    (team_name or f"Équipe de {user['name']}", user["id"], db.now()))
        db.ex("UPDATE users SET team_id=?, team_role='owner' WHERE id=?", (tid, user["id"]))
        user = db.q1("SELECT * FROM users WHERE id=?", (user["id"],))
    if user["team_role"] not in ("owner", "admin"):
        raise HTTPException(403, "Seuls les administrateurs invitent")
    for email in {e.strip().lower() for e in emails.replace(";", ",").split(",") if "@" in e}:
        existing = db.q1("SELECT * FROM users WHERE email=?", (email,))
        if existing and not existing["team_id"]:
            db.ex("UPDATE users SET team_id=?, team_role='member' WHERE id=?", (user["team_id"], existing["id"]))
        elif not existing:
            db.ex("INSERT OR IGNORE INTO team_invites (team_id, email, token, created_at) VALUES (?,?,?,?)",
                  (user["team_id"], email, secrets.token_urlsafe(12), db.now()))
        automations.send_mail(email, f"{user['name']} vous invite dans son équipe {settings.brand_name}",
                              f"Rejoignez l'équipe : {settings.base_url}/inscription?email={email}")
    flash(request, "Invitations envoyées.")
    return go("/parametres?onglet=equipe")


@router.post("/parametres/equipe/{member_id}/retirer")
def team_remove(request: Request, member_id: int):
    user = account.require_user(request)
    if user["team_role"] not in ("owner", "admin") or member_id == user["id"]:
        raise HTTPException(403, "Action non autorisée")
    db.ex("UPDATE users SET team_id=NULL, team_role=NULL WHERE id=? AND team_id=?", (member_id, user["team_id"]))
    return go("/parametres?onglet=equipe")


@router.post("/parametres/supprimer-compte")
def delete_account(request: Request, confirm: str = Form("")):
    user = account.require_user(request)
    if confirm.strip().lower() != user["email"]:
        flash(request, "Recopiez votre adresse pour confirmer.", "warn")
        return go("/parametres?onglet=donnees")
    mids = [r["id"] for r in db.q("SELECT id FROM meetings WHERE user_id=?", (user["id"],))]
    for mid in mids:
        _delete_meeting_rows(mid)
    for table in ("notes", "comments", "chats", "prompts", "workflows", "integrations", "usage", "feedback"):
        db.ex(f"DELETE FROM {table} WHERE user_id=?", (user["id"],))
    db.ex("DELETE FROM users WHERE id=?", (user["id"],))
    request.session.clear()
    return go("/")


def _delete_meeting_rows(mid: int) -> None:
    m = db.q1("SELECT audio_path FROM meetings WHERE id=?", (mid,))
    if m and m["audio_path"]:
        for ext in (".mp3", ".ogg"):
            Path(m["audio_path"]).with_suffix(ext).unlink(missing_ok=True)
    for table in ("segments", "tags", "action_items", "shares", "notes", "comments", "ai_outputs", "space_meetings",
                  "workflow_runs"):
        db.ex(f"DELETE FROM {table} WHERE meeting_id=?", (mid,))
    db.ex("DELETE FROM meetings WHERE id=?", (mid,))


# ================================================================== paiement

@router.post("/paiement")
def checkout(request: Request, plan: str = Form(...), period: str = Form("month"), country: str = Form("CIV"),
             provider: str = Form(...), seats: int = Form(1), phone: str = Form("")):
    user = account.require_user(request)
    if provider not in billing.available_providers():
        flash(request, "Ce moyen de paiement n'est pas encore activé.", "warn")
        return go("/tarifs")
    try:
        url = billing.start_checkout(user, plan, period, country, provider, seats, phone)
    except billing.PaymentError as exc:
        flash(request, str(exc), "warn")
        return go("/tarifs")
    return RedirectResponse(url, status_code=303)


@router.get("/paiement/simulation")
def fake_checkout(request: Request, ref: str):
    user = account.require_user(request)
    p = db.q1("SELECT * FROM payments WHERE reference=? AND user_id=?", (ref, user["id"]))
    if not p or not settings.mock_payments:
        raise HTTPException(404, "Paiement introuvable")
    return render(request, "fake_checkout.html", user=user, p=p, plan=billing.PLANS[p["plan"]],
                  provider=billing.PROVIDERS[p["provider"]])


@router.post("/paiement/simulation")
def fake_checkout_confirm(request: Request, ref: str = Form(...)):
    user = account.require_user(request)
    p = db.q1("SELECT * FROM payments WHERE reference=? AND user_id=? AND status='pending'", (ref, user["id"]))
    if not p or not settings.mock_payments:
        raise HTTPException(404, "Paiement introuvable")
    billing.activate(p)
    flash(request, f"Paiement simulé accepté : forfait {billing.PLANS[p['plan']]['name']} activé.")
    return go("/parametres?onglet=facturation")


@router.get("/paiement/retour")
def checkout_return(request: Request, ref: str):
    user = account.require_user(request)
    if not db.q1("SELECT 1 FROM payments WHERE reference=? AND user_id=?", (ref, user["id"])):
        raise HTTPException(404, "Paiement introuvable")
    try:
        status = billing.verify(ref)
    except Exception:  # noqa: BLE001
        status = "pending"
    msg = {"paid": ("Paiement confirmé, merci ! Votre forfait est actif.", "ok"),
           "failed": ("Le paiement n'a pas abouti. Vous pouvez réessayer.", "warn"),
           "pending": ("Paiement en attente de confirmation par l'opérateur. Votre forfait s'activera automatiquement.", "ok")}
    flash(request, *msg[status])
    return go("/parametres?onglet=facturation")
