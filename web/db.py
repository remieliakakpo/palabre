"""Base SQLite (un fichier). Assez pour un pilote ; passer à PostgreSQL au-delà de quelques milliers d'utilisateurs."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  phone TEXT,                       -- numéro WhatsApp relié (format international sans +)
  language TEXT DEFAULT 'fr',       -- langue de l'interface et des rapports
  voice TEXT DEFAULT 'female',
  plan TEXT DEFAULT 'free',         -- free | pro | team | business
  plan_until REAL,
  team_id INTEGER,
  team_role TEXT,                   -- owner | admin | member
  api_token TEXT UNIQUE,            -- pour l'extension navigateur
  referral_code TEXT UNIQUE,
  bonus_meetings INTEGER DEFAULT 0,
  bonus_credits INTEGER DEFAULT 0,
  settings_json TEXT DEFAULT '{}',
  created_at REAL
);
CREATE TABLE IF NOT EXISTS teams (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, owner_id INTEGER, created_at REAL
);
CREATE TABLE IF NOT EXISTS team_invites (
  id INTEGER PRIMARY KEY AUTOINCREMENT, team_id INTEGER, email TEXT, token TEXT UNIQUE, created_at REAL
);
CREATE TABLE IF NOT EXISTS meetings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  title TEXT NOT NULL,
  platform TEXT DEFAULT 'upload',   -- meet | zoom | teams | whatsapp | upload | inperson | bot
  meeting_url TEXT,
  started_at REAL,
  duration_s REAL DEFAULT 0,
  language TEXT DEFAULT 'fr',
  status TEXT DEFAULT 'processing', -- live | processing | ready | error
  error TEXT,
  private INTEGER DEFAULT 0,
  archived INTEGER DEFAULT 0,
  share_token TEXT UNIQUE,
  share_mode TEXT DEFAULT 'invite', -- invite | link
  report_json TEXT,                 -- rapport : à retenir, décisions, actions, points en suspens
  audio_path TEXT,                  -- rapport lu à voix haute (mp3)
  bot_id TEXT,                      -- robot de réunion (Recall.ai)
  created_at REAL
);
CREATE INDEX IF NOT EXISTS meetings_user ON meetings(user_id, started_at);
CREATE TABLE IF NOT EXISTS segments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  meeting_id INTEGER NOT NULL,
  speaker TEXT,
  start_s REAL,
  text TEXT,
  mark TEXT,                        -- bookmark | action | question | decision | idea | important
  comment TEXT
);
CREATE INDEX IF NOT EXISTS segments_meeting ON segments(meeting_id, start_s);
CREATE TABLE IF NOT EXISTS tags (meeting_id INTEGER, label TEXT, PRIMARY KEY(meeting_id, label));
CREATE TABLE IF NOT EXISTS action_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT, meeting_id INTEGER, owner TEXT, task TEXT, due TEXT,
  done INTEGER DEFAULT 0, created_at REAL
);
CREATE TABLE IF NOT EXISTS shares (
  meeting_id INTEGER, email TEXT, created_at REAL, PRIMARY KEY(meeting_id, email)
);
CREATE TABLE IF NOT EXISTS notes (meeting_id INTEGER, user_id INTEGER, body TEXT, updated_at REAL,
  PRIMARY KEY(meeting_id, user_id));
CREATE TABLE IF NOT EXISTS comments (
  id INTEGER PRIMARY KEY AUTOINCREMENT, meeting_id INTEGER, user_id INTEGER, body TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS ai_outputs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, meeting_id INTEGER, user_id INTEGER, kind TEXT,
  prompt TEXT, content TEXT, language TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS spaces (
  id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id INTEGER, name TEXT, icon TEXT,
  members_can_add INTEGER DEFAULT 1, members_can_manage INTEGER DEFAULT 0,
  visibility TEXT DEFAULT 'invited',  -- invited | team
  auto_rule TEXT,                     -- mot du titre ou participant qui range automatiquement
  created_at REAL
);
CREATE TABLE IF NOT EXISTS space_members (space_id INTEGER, email TEXT, PRIMARY KEY(space_id, email));
CREATE TABLE IF NOT EXISTS space_meetings (space_id INTEGER, meeting_id INTEGER, PRIMARY KEY(space_id, meeting_id));
CREATE TABLE IF NOT EXISTS verification_codes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, channel TEXT, target TEXT, code_hash TEXT,
  expires_at REAL, attempts INTEGER DEFAULT 0, created_at REAL
);
CREATE TABLE IF NOT EXISTS chats (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, title TEXT, meeting_ids TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS chat_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, role TEXT, content TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS prompts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, team_id INTEGER, group_name TEXT,
  title TEXT, prompt TEXT, shared INTEGER DEFAULT 0, created_at REAL
);
CREATE TABLE IF NOT EXISTS workflows (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, name TEXT, enabled INTEGER DEFAULT 1,
  condition_json TEXT DEFAULT '{}', steps_json TEXT DEFAULT '[]', last_run REAL, created_at REAL
);
CREATE TABLE IF NOT EXISTS workflow_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id INTEGER, meeting_id INTEGER, status TEXT,
  log TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS integrations (
  user_id INTEGER, kind TEXT, config_json TEXT, PRIMARY KEY(user_id, kind)
);
CREATE TABLE IF NOT EXISTS referrals (
  id INTEGER PRIMARY KEY AUTOINCREMENT, referrer_id INTEGER, email TEXT, status TEXT DEFAULT 'pending',
  created_at REAL
);
CREATE TABLE IF NOT EXISTS payments (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, provider TEXT, plan TEXT, period TEXT,
  seats INTEGER DEFAULT 1, amount REAL, currency TEXT, status TEXT, reference TEXT UNIQUE,
  provider_ref TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS usage (
  user_id INTEGER, month TEXT, meetings INTEGER DEFAULT 0, ai_credits INTEGER DEFAULT 0,
  PRIMARY KEY(user_id, month)
);
CREATE TABLE IF NOT EXISTS feedback (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, score INTEGER, comment TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS support_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, body TEXT, from_staff INTEGER DEFAULT 0, created_at REAL
);
CREATE TABLE IF NOT EXISTS wa_seen (message_id TEXT PRIMARY KEY, at REAL);
"""

_local = threading.local()
_init_lock = threading.Lock()
_initialized: set[str] = set()


def _path() -> Path:
    return settings.database_path


def conn() -> sqlite3.Connection:
    path = str(_path())
    c = getattr(_local, "conns", {}).get(path)
    if c is None:
        _path().parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(path, check_same_thread=False, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        if not hasattr(_local, "conns"):
            _local.conns = {}
        _local.conns[path] = c
        with _init_lock:
            if path not in _initialized:
                c.executescript(SCHEMA)
                _migrate(c)
                c.commit()
                _initialized.add(path)
    return c


# Colonnes ajoutées après la première version : ajoutées aux bases existantes au démarrage.
MIGRATIONS = [
    ("meetings", "scheduled_at", "REAL"),          # Agenda : heure prévue d'arrivée du robot
    ("users", "verified_at", "REAL"),              # forfait gratuit activé par un code (WhatsApp ou e-mail)
    ("users", "verify_channel", "TEXT"),           # whatsapp | email
    ("users", "verify_target", "TEXT"),            # numéro ou adresse vérifiés
    ("users", "device_fp", "TEXT"),                # empreinte de l'appareil (navigateur, écran, réglages)
    ("users", "device_id", "TEXT"),                # identifiant gardé dans le navigateur
    ("users", "signup_ip", "TEXT"),
    ("users", "free_blocked", "INTEGER DEFAULT 0"),  # 1 = forfait gratuit refusé (déjà utilisé ailleurs)
]


def _migrate(c: sqlite3.Connection) -> None:
    for table, column, ddl in MIGRATIONS:
        cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        if column not in cols:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
            if (table, column) == ("users", "verified_at"):
                # Les comptes créés avant la vérification gardent leur forfait gratuit.
                c.execute("UPDATE users SET verified_at=COALESCE(created_at, 0)")


def q(sql: str, params: tuple | list = ()) -> list[dict]:
    return [dict(r) for r in conn().execute(sql, params).fetchall()]


def q1(sql: str, params: tuple | list = ()) -> dict | None:
    row = conn().execute(sql, params).fetchone()
    return dict(row) if row else None


def ex(sql: str, params: tuple | list = ()) -> int:
    c = conn()
    cur = c.execute(sql, params)
    c.commit()
    return cur.lastrowid


def now() -> float:
    return time.time()


def month_key(ts: float | None = None) -> str:
    return time.strftime("%Y-%m", time.gmtime(ts or time.time()))


def jload(text: str | None, default):
    if not text:
        return default
    try:
        return json.loads(text)
    except ValueError:
        return default
