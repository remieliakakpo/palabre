"""Requêtes partagées entre pages et API : listes de réunions, recherche, participants, réunions liées."""
from __future__ import annotations

import time

from . import account, db


def participants(meeting_id: int) -> list[dict]:
    """Intervenants avec leur temps de parole (en secondes et en %)."""
    rows = db.q("SELECT speaker, start_s, text FROM segments WHERE meeting_id=? ORDER BY start_s, id", (meeting_id,))
    talk: dict[str, float] = {}
    for i, r in enumerate(rows):
        nxt = rows[i + 1]["start_s"] if i + 1 < len(rows) else None
        dur = (nxt - r["start_s"]) if nxt is not None and nxt > r["start_s"] else len(r["text"]) / 15
        talk[r["speaker"] or "Intervenant"] = talk.get(r["speaker"] or "Intervenant", 0) + min(dur, 90)
    total = sum(talk.values()) or 1
    return sorted(({"name": k, "seconds": v, "pct": round(100 * v / total)} for k, v in talk.items()),
                  key=lambda x: -x["seconds"])


def decorate(meetings: list[dict]) -> list[dict]:
    for m in meetings:
        m["speakers"] = [r["speaker"] for r in db.q(
            "SELECT speaker, COUNT(*) n FROM segments WHERE meeting_id=? GROUP BY speaker ORDER BY n DESC",
            (m["id"],))]
        m["tags"] = [r["label"] for r in db.q("SELECT label FROM tags WHERE meeting_id=?", (m["id"],))]
        m["report"] = db.jload(m.get("report_json"), {})
        if m["duration_s"] and m["duration_s"] >= 45 * 60 and "Réunion longue" not in m["tags"]:
            m["auto_tags"] = ["Réunion longue"]
        else:
            m["auto_tags"] = []
        if len(m["speakers"]) == 2:
            m["auto_tags"].append("1:1")
    return meetings


def list_meetings(user: dict, *, q: str = "", archived: bool = False, scope: str = "mine", sort: str = "recent",
                  platform: str = "", tag: str = "", speaker: str = "", date_from: str = "", date_to: str = "",
                  space_id: int | None = None, limit: int = 200) -> list[dict]:
    where, params = [], []
    if scope == "mine":
        where.append("m.user_id=?")
        params.append(user["id"])
    elif scope == "shared":
        where.append("m.id IN (SELECT meeting_id FROM shares WHERE email=?) AND m.user_id != ?")
        params += [user["email"], user["id"]]
    elif scope == "all":  # recherche : les miennes + partagées avec moi + mes espaces
        where.append("(m.user_id=? OR m.id IN (SELECT meeting_id FROM shares WHERE email=?) OR m.id IN "
                     "(SELECT sm.meeting_id FROM space_meetings sm JOIN spaces s ON s.id=sm.space_id "
                     "LEFT JOIN space_members mb ON mb.space_id=s.id WHERE s.owner_id=? OR mb.email=?))")
        params += [user["id"], user["email"], user["id"], user["email"]]
    if space_id:
        where.append("m.id IN (SELECT meeting_id FROM space_meetings WHERE space_id=?)")
        params.append(space_id)
    where.append("m.archived=?")
    params.append(1 if archived else 0)
    where.append("m.status != 'scheduled'")  # les réunions prévues sont dans l'Agenda
    if platform:
        where.append("m.platform=?")
        params.append(platform)
    if tag:
        where.append("m.id IN (SELECT meeting_id FROM tags WHERE label=?)")
        params.append(tag)
    if speaker:
        where.append("m.id IN (SELECT meeting_id FROM segments WHERE speaker=?)")
        params.append(speaker)
    for value, op in ((date_from, ">="), (date_to, "<=")):
        if value:
            try:
                ts = time.mktime(time.strptime(value, "%Y-%m-%d")) + (86399 if op == "<=" else 0)
                where.append(f"m.started_at {op} ?")
                params.append(ts)
            except ValueError:
                pass
    score = "0"
    if q:
        like = f"%{q}%"
        where.append("(m.title LIKE ? OR m.id IN (SELECT meeting_id FROM segments WHERE text LIKE ? OR speaker LIKE ?)"
                     " OR m.id IN (SELECT meeting_id FROM tags WHERE label LIKE ?) OR m.report_json LIKE ?)")
        params += [like] * 5
        score = "(CASE WHEN m.title LIKE ? THEN 10 ELSE 0 END) + " \
                "(SELECT COUNT(*) FROM segments s WHERE s.meeting_id=m.id AND s.text LIKE ?)"
    order = {"recent": "m.started_at DESC", "oldest": "m.started_at ASC", "longest": "m.duration_s DESC",
             "title": "m.title COLLATE NOCASE ASC", "relevance": "score DESC, m.started_at DESC"}.get(sort, "m.started_at DESC")
    sql = f"SELECT m.*, {score} AS score FROM meetings m WHERE {' AND '.join(where)} ORDER BY {order} LIMIT {int(limit)}"
    score_params = [f"%{q}%", f"%{q}%"] if q else []
    rows = db.q(sql, score_params + params)
    if q:
        for r in rows:
            hit = db.q1("SELECT speaker, start_s, text FROM segments WHERE meeting_id=? AND text LIKE ? LIMIT 1",
                        (r["id"], f"%{q}%"))
            r["hit"] = hit
    return decorate(rows)


def related(meeting: dict, limit: int = 30) -> list[dict]:
    """Réunions liées : même propriétaire et au moins un intervenant en commun (ou titre identique)."""
    speakers = [r["speaker"] for r in db.q("SELECT DISTINCT speaker FROM segments WHERE meeting_id=?", (meeting["id"],))
                if r["speaker"] and not r["speaker"].startswith("Intervenant")]
    marks = ",".join("?" * len(speakers)) or "''"
    rows = db.q(f"SELECT DISTINCT m.* FROM meetings m WHERE m.user_id=? AND m.id != ? AND m.archived=0 AND "
                f"(m.title=? OR m.id IN (SELECT meeting_id FROM segments WHERE speaker IN ({marks}))) "
                f"ORDER BY m.started_at DESC LIMIT {int(limit)}",
                [meeting["user_id"], meeting["id"], meeting["title"], *speakers])
    return decorate(rows)


def all_speakers(user: dict) -> list[dict]:
    return db.q("SELECT s.speaker AS name, COUNT(DISTINCT s.meeting_id) AS n FROM segments s JOIN meetings m "
                "ON m.id=s.meeting_id WHERE m.user_id=? GROUP BY s.speaker ORDER BY s.speaker", (user["id"],))


def all_tags(user: dict) -> list[str]:
    return [r["label"] for r in db.q("SELECT DISTINCT t.label FROM tags t JOIN meetings m ON m.id=t.meeting_id "
                                     "WHERE m.user_id=? ORDER BY t.label", (user["id"],))]


def visible_spaces(user: dict, which: str = "all") -> list[dict]:
    if which == "mine":
        rows = db.q("SELECT * FROM spaces WHERE owner_id=? ORDER BY name", (user["id"],))
    elif which == "shared":
        rows = db.q("SELECT s.* FROM spaces s JOIN space_members mb ON mb.space_id=s.id WHERE mb.email=? "
                    "AND s.owner_id != ? ORDER BY s.name", (user["email"], user["id"]))
    else:
        rows = db.q("SELECT DISTINCT s.* FROM spaces s LEFT JOIN space_members mb ON mb.space_id=s.id "
                    "WHERE s.owner_id=? OR mb.email=? OR (s.visibility='team' AND s.owner_id IN "
                    f"({','.join(str(i) for i in account.team_user_ids(user))})) ORDER BY s.name",
                    (user["id"], user["email"]))
    for s in rows:
        s["count"] = db.q1("SELECT COUNT(*) n FROM space_meetings WHERE space_id=?", (s["id"],))["n"]
        s["members"] = [r["email"] for r in db.q("SELECT email FROM space_members WHERE space_id=?", (s["id"],))]
    return rows


def can_open_space(user: dict, space_id: int) -> dict | None:
    for s in visible_spaces(user):
        if s["id"] == space_id:
            return s
    return None
