"""SQLite 存储层。

- 每个线程一个连接（threading.local），WAL 模式，读写互不长时间阻塞。
- 不再用全局大锁包住整个连接（旧版卡顿根源之一）。
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Iterable

from . import paths
from .util import jdump, jload, now

_local = threading.local()

SCHEMA = r"""
-- Original jobs and PI records remain untouched when upgrading.
CREATE TABLE IF NOT EXISTS opportunities (
  id INTEGER PRIMARY KEY AUTOINCREMENT, canon TEXT NOT NULL UNIQUE,
  url TEXT NOT NULL, title TEXT NOT NULL, org_name TEXT DEFAULT '',
  work_type TEXT NOT NULL, description TEXT DEFAULT '', deadline TEXT DEFAULT '',
  salary TEXT DEFAULT '', location TEXT DEFAULT '', status TEXT DEFAULT 'new',
  notes TEXT DEFAULT '', created REAL NOT NULL, updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, level TEXT, source TEXT, message TEXT
);
CREATE INDEX IF NOT EXISTS idx_logs_ts ON logs(ts);

CREATE TABLE IF NOT EXISTS campaigns (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, label TEXT, params TEXT, state TEXT,
  created_at REAL, finished_at REAL, stats TEXT
);

CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  campaign_id INTEGER,
  executor TEXT NOT NULL DEFAULT 'browser',   -- browser | direct
  kind TEXT NOT NULL DEFAULT 'page',          -- page | fetch
  url TEXT NOT NULL, canon TEXT, dgroup TEXT,
  purpose TEXT NOT NULL,                      -- serp | listing | detail | rss | pi_home | watch_serp | probe | api
  priority INTEGER DEFAULT 50,
  state TEXT NOT NULL DEFAULT 'pending',      -- pending | running | waiting_user | done | failed | skipped | cancelled
  attempts INTEGER DEFAULT 0, max_attempts INTEGER DEFAULT 2,
  options TEXT, meta TEXT,
  created_at REAL, updated_at REAL, started_at REAL, finished_at REAL,
  error TEXT, status_detail TEXT, client_id TEXT, result_summary TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_pick ON tasks(state, executor, priority DESC, id);
CREATE INDEX IF NOT EXISTS idx_tasks_campaign ON tasks(campaign_id, state);
CREATE UNIQUE INDEX IF NOT EXISTS uq_tasks_active ON tasks(canon, purpose)
  WHERE state IN ('pending', 'running', 'waiting_user');

CREATE TABLE IF NOT EXISTS pages (
  canon TEXT PRIMARY KEY, url TEXT, final_url TEXT, fetched_at REAL, http_status INTEGER,
  title TEXT, page_kind TEXT, text_hash TEXT, html_path TEXT, job_id INTEGER
);

CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  canon TEXT UNIQUE, url TEXT, fingerprint TEXT,
  title TEXT, org_name TEXT, institution_id TEXT, country TEXT, region TEXT, city TEXT,
  department TEXT, position_type TEXT, relevance TEXT, topic_score REAL,
  matched TEXT, excluded_reason TEXT,
  deadline TEXT, deadline_text TEXT, deadline_kind TEXT, posted_date TEXT, start_date TEXT,
  duration TEXT, salary TEXT, apply_url TEXT,
  description TEXT, summary_zh TEXT, language TEXT,
  sources TEXT,
  first_seen REAL, last_seen REAL, last_fetched REAL,
  status TEXT DEFAULT 'new', starred INTEGER DEFAULT 0, notes TEXT DEFAULT '',
  is_closed INTEGER DEFAULT 0, is_stub INTEGER DEFAULT 1,
  score REAL DEFAULT 0, score_detail TEXT, profile_hits TEXT,
  html_path TEXT, extra TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_fp ON jobs(fingerprint);
CREATE INDEX IF NOT EXISTS idx_jobs_rel ON jobs(relevance, position_type);
CREATE INDEX IF NOT EXISTS idx_jobs_score ON jobs(score);
CREATE INDEX IF NOT EXISTS idx_jobs_inst ON jobs(institution_id);

CREATE TABLE IF NOT EXISTS job_sources (
  job_id INTEGER, canon TEXT, url TEXT, source TEXT, source_kind TEXT, title TEXT, snippet TEXT,
  first_seen REAL, PRIMARY KEY (job_id, canon)
);

CREATE TABLE IF NOT EXISTS pis (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT, name_key TEXT, title_prefix TEXT,
  institution TEXT, institution_id TEXT, country TEXT, region TEXT,
  email TEXT, homepage TEXT, orcid TEXT, openalex_id TEXT,
  candidates TEXT, profile TEXT, metrics TEXT,
  fit_score REAL, fit_detail TEXT,
  status TEXT DEFAULT 'new',     -- new | queued | enriched | ambiguous | not_found | error
  user_confirmed INTEGER DEFAULT 0,
  watch INTEGER DEFAULT 0, watch_note TEXT, watch_last REAL, lab_url TEXT, lab_hash TEXT,
  notes TEXT DEFAULT '',
  created_at REAL, updated_at REAL, enriched_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_pis_key ON pis(name_key, institution_id);

CREATE TABLE IF NOT EXISTS job_pis (
  job_id INTEGER, pi_id INTEGER, role TEXT, confidence REAL, evidence TEXT,
  PRIMARY KEY (job_id, pi_id)
);
CREATE INDEX IF NOT EXISTS idx_jobpis_pi ON job_pis(pi_id);

CREATE TABLE IF NOT EXISTS watch_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, pi_id INTEGER, ts REAL, kind TEXT,
  url TEXT, title TEXT, snippet TEXT, job_id INTEGER, seen INTEGER DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_watch ON watch_events(pi_id, url);
"""


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(paths.DB_PATH), timeout=30, check_same_thread=False,
                           isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA foreign_keys=OFF")
    return conn


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        c = _connect()
        _local.conn = c
    return c


def init() -> None:
    c = conn()
    c.executescript(SCHEMA)


@contextmanager
def tx():
    """显式事务（BEGIN IMMEDIATE），用于需要原子性的多语句写入。"""
    c = conn()
    c.execute("BEGIN IMMEDIATE")
    try:
        yield c
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        raise


def q(sql: str, params: Iterable[Any] = ()) -> list[dict]:
    return [dict(r) for r in conn().execute(sql, tuple(params)).fetchall()]


def one(sql: str, params: Iterable[Any] = ()) -> dict | None:
    r = conn().execute(sql, tuple(params)).fetchone()
    return dict(r) if r else None


def val(sql: str, params: Iterable[Any] = (), default=None):
    r = conn().execute(sql, tuple(params)).fetchone()
    return r[0] if r and r[0] is not None else default


def ex(sql: str, params: Iterable[Any] = ()) -> int:
    cur = conn().execute(sql, tuple(params))
    return cur.lastrowid if sql.lstrip().upper().startswith("INSERT") else cur.rowcount


def insert(table: str, row: dict, or_ignore: bool = False) -> int | None:
    keys = list(row.keys())
    sql = (f"INSERT {'OR IGNORE ' if or_ignore else ''}INTO {table} ({','.join(keys)}) "
           f"VALUES ({','.join('?' * len(keys))})")
    cur = conn().execute(sql, [row[k] for k in keys])
    return cur.lastrowid if cur.rowcount else None


def update(table: str, row_id: int, fields: dict, key: str = "id") -> None:
    if not fields:
        return
    sets = ",".join(f"{k}=?" for k in fields)
    conn().execute(f"UPDATE {table} SET {sets} WHERE {key}=?", [*fields.values(), row_id])


# ---------------------------------------------------------------- meta / logs
def set_meta(key: str, value: Any) -> None:
    ex("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, jdump(value)))


def get_meta(key: str, default: Any = None) -> Any:
    r = one("SELECT value FROM meta WHERE key=?", (key,))
    return jload(r["value"], default) if r else default


def add_log(level: str, source: str, message: str) -> None:
    try:
        ex("INSERT INTO logs(ts, level, source, message) VALUES (?,?,?,?)",
           (now(), level, source, (message or "")[:2000]))
    except sqlite3.Error:
        pass


def recent_logs(limit: int = 200, since_id: int = 0) -> list[dict]:
    return q("SELECT * FROM logs WHERE id>? ORDER BY id DESC LIMIT ?", (since_id, limit))


def prune_logs(keep: int = 20000) -> None:
    ex("DELETE FROM logs WHERE id < (SELECT MAX(id) FROM logs) - ?", (keep,))


def decode(row: dict | None, *json_cols: str) -> dict | None:
    if row is None:
        return None
    for c in json_cols:
        if c in row:
            row[c] = jload(row[c], [] if c in ("sources", "matched", "candidates") else {})
    return row
