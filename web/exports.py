"""Exports téléchargeables : rapport de réunion et fil de discussion de l'Assistant IA (PDF, Word, texte)."""
from __future__ import annotations

import html
import re
import time

from fpdf import FPDF

from . import db, engine

INDIGO = (51, 56, 154)
INK = (28, 30, 46)
MUTED = (110, 114, 135)

_REPL = {"’": "'", "‘": "'", "“": '"', "”": '"', "«": "«", "»": "»", "—": "-", "–": "-", "…": "...",
         " ": " ", " ": " ", "œ": "oe", "Œ": "OE", "€": "EUR", "•": "-"}


def _latin(text: str) -> str:
    """Les polices intégrées du PDF ne connaissent que l'alphabet latin-1."""
    text = "".join(_REPL.get(ch, ch) for ch in str(text or ""))
    return text.encode("latin-1", "replace").decode("latin-1")


def _plain(md: str) -> str:
    """Markdown → texte lisible (gras, liens, titres)."""
    md = re.sub(r"\*\*(.+?)\*\*", r"\1", md)
    md = re.sub(r"(?<!\*)\*(?!\s)(.+?)\*", r"\1", md)
    md = re.sub(r"\[(.+?)\]\((.+?)\)", r"\1 (\2)", md)
    return md


class _Doc(FPDF):
    def __init__(self, footer_text: str):
        super().__init__(format="A4")
        self.footer_text = footer_text
        self.set_margins(18, 18, 18)
        self.set_auto_page_break(True, 18)
        self.add_page()

    def footer(self):
        self.set_y(-12)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(*MUTED)
        self.cell(0, 5, _latin(f"{self.footer_text}  -  page {self.page_no()}"), align="C")

    def h1(self, text):
        self.set_font("Helvetica", "B", 18)
        self.set_text_color(*INDIGO)
        self.multi_cell(0, 8, _latin(text), new_x="LMARGIN", new_y="NEXT")
        self.ln(1)

    def meta(self, text):
        self.set_font("Helvetica", "", 9.5)
        self.set_text_color(*MUTED)
        self.multi_cell(0, 5, _latin(text), new_x="LMARGIN", new_y="NEXT")
        self.ln(3)

    def h2(self, text):
        self.ln(2)
        self.set_font("Helvetica", "B", 12.5)
        self.set_text_color(*INDIGO)
        self.multi_cell(0, 7, _latin(text), new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(*INDIGO)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.ln(2)

    def h3(self, text):
        self.set_font("Helvetica", "B", 10.5)
        self.set_text_color(*INK)
        self.multi_cell(0, 5.5, _latin(text), new_x="LMARGIN", new_y="NEXT")

    def para(self, text, bold_prefix: str = "", size: float = 10):
        self.set_text_color(*INK)
        self.set_x(self.l_margin)
        if bold_prefix:
            self.set_font("Helvetica", "B", size)
            self.write(5, _latin(bold_prefix))
        self.set_font("Helvetica", "", size)
        self.write(5, _latin(text))
        self.ln(6)

    def bullet(self, text):
        self.set_font("Helvetica", "", 10)
        self.set_text_color(*INK)
        self.set_x(self.l_margin + 2)
        self.cell(4, 5, "-")
        self.multi_cell(0, 5, _latin(text), new_x="LMARGIN", new_y="NEXT")
        self.ln(0.5)

    def grid(self, head, rows, widths):
        self.set_font("Helvetica", "B", 9.5)
        self.set_fill_color(236, 237, 248)
        self.set_text_color(*INK)
        with self.table(col_widths=widths, line_height=5.5, text_align="LEFT", first_row_as_headings=True) as t:
            r = t.row()
            for h in head:
                r.cell(_latin(h))
            self.set_font("Helvetica", "", 9.5)
            for row in rows:
                r = t.row()
                for c in row:
                    r.cell(_latin(c))
        self.ln(2)


def meeting_pdf(m: dict, segs: list[dict]) -> bytes:
    rep = db.jload(m.get("report_json"), {})
    en = rep.get("language") == "en"
    speakers = sorted({s["speaker"] for s in segs if s.get("speaker")})
    when = time.strftime("%d/%m/%Y %H:%M", time.localtime(m.get("started_at") or time.time()))
    doc = _Doc(f"Palabre - {m['title']}")
    doc.h1(m["title"])
    doc.meta(" · ".join(x for x in (when, f"{round((m.get('duration_s') or 0) / 60)} min",
                                     ", ".join(speakers)) if x))
    if rep:
        doc.h2("Key points" if en else "À retenir")
        for p in rep.get("key_points", []):
            doc.bullet(p)
        if rep.get("topics"):
            doc.h2("Topics discussed" if en else "Sujets abordés")
            for i, t in enumerate(rep["topics"], 1):
                doc.h3(f"{i}. {t['title']}")
                if t.get("speakers"):
                    doc.meta(", ".join(t["speakers"]))
                doc.para(t["summary"])
        doc.h2("Decisions" if en else "Décisions")
        for d in rep.get("decisions") or ["-"]:
            doc.bullet(d)
        if rep.get("actions"):
            doc.h2("Action items" if en else "Actions à suivre")
            doc.grid(["Who", "What", "When"] if en else ["Qui", "Quoi", "Pour quand"],
                      [(a["owner"], a["task"], a["due"]) for a in rep["actions"]], (40, 95, 39))
        if rep.get("open_questions"):
            doc.h2("Open questions" if en else "Points en suspens")
            for q in rep["open_questions"]:
                doc.bullet(q)
    if segs:
        doc.h2("Transcript" if en else "Transcription")
        for s in segs:
            doc.para(s["text"], bold_prefix=f"{s['speaker'] or 'Intervenant'} [{engine.fmt_ts(s['start_s'])}]  ", size=9.5)
    return bytes(doc.output())


# ------------------------------------------------------------------ fil de discussion de l'Assistant IA

def chat_pdf(chat: dict, messages: list[dict], meetings: list[dict], user_name: str) -> bytes:
    doc = _Doc(f"Palabre - {chat['title']}")
    doc.h1(chat["title"])
    doc.meta(f"Assistant IA · {time.strftime('%d/%m/%Y', time.localtime(chat.get('created_at') or time.time()))}"
             + (f" · Réunions : {', '.join(x['title'] for x in meetings)}" if meetings else ""))
    for msg in messages:
        who = (user_name or "Vous") if msg["role"] == "user" else "Assistant IA"
        doc.h3(who)
        for line in _plain(msg["content"]).splitlines():
            line = line.rstrip()
            if not line or set(line) <= set("|-: "):
                continue
            if line.startswith("#"):
                doc.h3(line.lstrip("# "))
            elif line.lstrip().startswith(("- ", "* ")):
                doc.bullet(line.lstrip()[2:])
            elif line.startswith("|"):
                doc.bullet(" · ".join(c.strip() for c in line.strip("|").split("|")))
            elif line.startswith(">"):
                doc.para(line.lstrip("> "), size=9.5)
            else:
                doc.para(line)
        doc.ln(2)
    return bytes(doc.output())


def chat_text(chat: dict, messages: list[dict], meetings: list[dict], user_name: str, markdown: bool) -> str:
    out = [f"# {chat['title']}" if markdown else chat["title"], ""]
    if meetings:
        out += [f"Réunions : {', '.join(x['title'] for x in meetings)}", ""]
    for msg in messages:
        who = (user_name or "Vous") if msg["role"] == "user" else "Assistant IA"
        out += [f"## {who}" if markdown else f"--- {who} ---", msg["content"] if markdown else _plain(msg["content"]), ""]
    return "\n".join(out)


def chat_doc_html(chat: dict, messages: list[dict], meetings: list[dict], user_name: str) -> str:
    import markdown as md

    parts = [f"<h1>{html.escape(chat['title'])}</h1>"]
    if meetings:
        parts.append(f"<p><i>Réunions : {html.escape(', '.join(x['title'] for x in meetings))}</i></p>")
    for msg in messages:
        who = (user_name or "Vous") if msg["role"] == "user" else "Assistant IA"
        body = md.markdown(msg["content"], extensions=["tables"]) if msg["role"] == "assistant" \
            else f"<p>{html.escape(msg['content'])}</p>"
        parts.append(f"<h3 style='color:#33389A'>{html.escape(who)}</h3>{body}")
    return "<html><meta charset='utf-8'><body style='font-family:Calibri,Arial'>" + "".join(parts) + "</body></html>"
