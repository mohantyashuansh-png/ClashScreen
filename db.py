"""
db.py — SQLite persistence layer for ClashScreen.

Stores:
  - documents:     Every PDF uploaded + Gemini parse result
  - clash_runs:    Every clash check result (location + stats + full results)
  - vision_checks: Height checks + segment checks

No ORM — plain sqlite3 for zero additional dependencies.
Database file: data/clashscreen.db (auto-created on first run)
"""

import sqlite3
import json
import os
from datetime import datetime, timezone

DB_PATH = os.path.join(os.path.dirname(__file__), "data", "clashscreen.db")


def _connect() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Create tables if they don't exist. Safe to call multiple times."""
    conn = _connect()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS documents (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            filename      TEXT NOT NULL,
            uploaded_at   TEXT NOT NULL,
            raw_chars     INTEGER,
            parsed_json   TEXT,        -- full extracted params as JSON string
            provider      TEXT,        -- 'gemini-2.5-flash', 'claude-fallback', etc.
            status        TEXT DEFAULT 'ok'  -- 'ok' | 'error'
        );

        CREATE TABLE IF NOT EXISTS clash_runs (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            location_name TEXT NOT NULL,
            run_at        TEXT NOT NULL,
            buffer_m      REAL,
            total         INTEGER,
            flagged       INTEGER,
            stats_json    TEXT,        -- summary_stats() output
            results_json  TEXT         -- full enriched results list
        );

        CREATE TABLE IF NOT EXISTS vision_checks (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            check_type     TEXT NOT NULL,   -- 'height' | 'segment'
            image_filename TEXT,
            run_at         TEXT NOT NULL,
            result_json    TEXT,
            provider       TEXT,
            status         TEXT DEFAULT 'ok'
        );
    """)
    conn.commit()
    conn.close()


# ── Documents ─────────────────────────────────────────────────────────────────

def save_document(filename: str, raw_chars: int, parsed: dict, provider: str, status: str = "ok") -> int:
    conn = _connect()
    cur = conn.execute(
        """INSERT INTO documents (filename, uploaded_at, raw_chars, parsed_json, provider, status)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (filename, _now(), raw_chars, json.dumps(parsed), provider, status),
    )
    doc_id = cur.lastrowid
    conn.commit()
    conn.close()
    return doc_id


def list_documents(limit: int = 20) -> list[dict]:
    conn = _connect()
    rows = conn.execute(
        "SELECT id, filename, uploaded_at, provider, status, raw_chars FROM documents ORDER BY id DESC LIMIT ?",
        (limit,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_document(doc_id: int) -> dict | None:
    conn = _connect()
    row = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    if d.get("parsed_json"):
        d["parsed"] = json.loads(d["parsed_json"])
    return d


# ── Clash Runs ────────────────────────────────────────────────────────────────

def save_clash_run(
    location_name: str,
    buffer_m: float,
    stats: dict,
    results: list,
) -> int:
    conn = _connect()
    cur = conn.execute(
        """INSERT INTO clash_runs (location_name, run_at, buffer_m, total, flagged, stats_json, results_json)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            location_name,
            _now(),
            buffer_m,
            stats.get("total_structures", 0),
            stats.get("flagged", 0),
            json.dumps(stats),
            json.dumps(results),
        ),
    )
    run_id = cur.lastrowid
    conn.commit()
    conn.close()
    return run_id


def list_clash_runs(limit: int = 20) -> list[dict]:
    conn = _connect()
    rows = conn.execute(
        "SELECT id, location_name, run_at, buffer_m, total, flagged, stats_json FROM clash_runs ORDER BY id DESC LIMIT ?",
        (limit,)
    ).fetchall()
    conn.close()
    
    out = []
    for r in rows:
        d = dict(r)
        if d.get("stats_json"):
            d["stats"] = json.loads(d["stats_json"])
            del d["stats_json"]
        out.append(d)
    return out


def get_clash_run(run_id: int) -> dict | None:
    conn = _connect()
    row = conn.execute("SELECT * FROM clash_runs WHERE id=?", (run_id,)).fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    if d.get("stats_json"):
        d["stats"] = json.loads(d["stats_json"])
    if d.get("results_json"):
        d["results"] = json.loads(d["results_json"])
    return d


# ── Vision Checks ─────────────────────────────────────────────────────────────

def save_vision_check(check_type: str, image_filename: str, result: dict, provider: str, status: str = "ok") -> int:
    conn = _connect()
    cur = conn.execute(
        """INSERT INTO vision_checks (check_type, image_filename, run_at, result_json, provider, status)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (check_type, image_filename, _now(), json.dumps(result), provider, status),
    )
    check_id = cur.lastrowid
    conn.commit()
    conn.close()
    return check_id


def list_vision_checks(limit: int = 20) -> list[dict]:
    conn = _connect()
    rows = conn.execute(
        "SELECT id, check_type, image_filename, run_at, provider, status FROM vision_checks ORDER BY id DESC LIMIT ?",
        (limit,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ── Helpers ───────────────────────────────────────────────────────────────────

def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def get_stats() -> dict:
    """Quick summary for the health endpoint."""
    conn = _connect()
    docs    = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    clashes = conn.execute("SELECT COUNT(*) FROM clash_runs").fetchone()[0]
    vision  = conn.execute("SELECT COUNT(*) FROM vision_checks").fetchone()[0]
    conn.close()
    return {"documents": docs, "clash_runs": clashes, "vision_checks": vision}
