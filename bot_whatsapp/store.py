"""Petite base SQLite : préférences des utilisateurs, messages déjà traités, coûts."""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                wa_id TEXT PRIMARY KEY, language TEXT, voice TEXT, audio_on INTEGER DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS seen (message_id TEXT PRIMARY KEY, at REAL);
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT, wa_id TEXT, at REAL,
                audio_seconds REAL, transcript_chars INTEGER, script_chars INTEGER,
                status TEXT, error TEXT
            );
        """)

    def first_time(self, message_id: str) -> bool:
        """True si le message n'a jamais été vu (Meta renvoie parfois deux fois le même)."""
        with self._lock:
            try:
                self.db.execute("INSERT INTO seen VALUES (?, ?)", (message_id, time.time()))
                self.db.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    def prefs(self, wa_id: str, default_lang: str, default_voice: str) -> dict:
        with self._lock:
            row = self.db.execute(
                "SELECT language, voice, audio_on FROM users WHERE wa_id=?", (wa_id,)
            ).fetchone()
        if not row:
            return {"language": default_lang, "voice": default_voice, "audio_on": True, "new": True}
        return {"language": row[0] or default_lang, "voice": row[1] or default_voice,
                "audio_on": bool(row[2]), "new": False}

    def set_pref(self, wa_id: str, **values) -> None:
        with self._lock:
            self.db.execute("INSERT OR IGNORE INTO users (wa_id) VALUES (?)", (wa_id,))
            for key, value in values.items():
                if key not in {"language", "voice", "audio_on"}:
                    raise ValueError(key)
                self.db.execute(f"UPDATE users SET {key}=? WHERE wa_id=?", (value, wa_id))
            self.db.commit()

    def log_job(self, wa_id: str, audio_seconds: float, transcript_chars: int,
                script_chars: int, status: str, error: str = "") -> None:
        with self._lock:
            self.db.execute(
                "INSERT INTO jobs (wa_id, at, audio_seconds, transcript_chars, script_chars, status, error)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (wa_id, time.time(), audio_seconds, transcript_chars, script_chars, status, error[:500]),
            )
            self.db.commit()
