"""fact-infra: SQLite storage layer for the fact infrastructure plugin.

Layout (per DESIGN.md):
- Project fact.db:  <project_dir>/fact.db   -- per-project source of truth
- Central index:    ~/.hermes/fact-index.db -- journals + project registry

Schema v1. Opening an existing DB runs auto-migration hooks (currently only
schema_version=1, so this is a no-op placeholder for future upgrades).
"""

from __future__ import annotations

import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCHEMA_VERSION = 1


class ArchivedProjectPath(str):
    """Marker returned when a registry entry points to an archived project."""

# ---------------------------------------------------------------------------
# Schema DDL
# ---------------------------------------------------------------------------

_PROJECT_TABLES = {
    "meta": """
        CREATE TABLE IF NOT EXISTS meta (
            key   TEXT PRIMARY KEY,
            value TEXT
        )
    """,
    "tasks": """
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            type TEXT DEFAULT 'task',
            status TEXT DEFAULT 'todo',
            priority TEXT DEFAULT 'medium',
            notes TEXT,
            completed_at TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        )
    """,
    "decisions": """
        CREATE TABLE IF NOT EXISTS decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            decision_key TEXT UNIQUE,
            title TEXT NOT NULL,
            status TEXT DEFAULT 'active',
            summary TEXT,
            rationale TEXT,
            source_file TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        )
    """,
    "issues": """
        CREATE TABLE IF NOT EXISTS issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            issue_key TEXT UNIQUE,
            title TEXT NOT NULL,
            status TEXT DEFAULT 'open',
            severity TEXT DEFAULT 'medium',
            hypothesis TEXT,
            workaround TEXT,
            resolved_at TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        )
    """,
    "experiments": """
        CREATE TABLE IF NOT EXISTS experiments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            issue_key TEXT,
            name TEXT NOT NULL,
            input_config TEXT,
            expected_result TEXT,
            actual_result TEXT,
            verdict TEXT DEFAULT 'pending',
            run_at TEXT,
            notes TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        )
    """,
}

_CENTRAL_TABLES = {
    "journals": """
        CREATE TABLE IF NOT EXISTS journals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            publisher TEXT, abbrev TEXT, issn TEXT,
            if_year TEXT, if_value TEXT, jcr_quartile TEXT,
            abstract_format TEXT, abstract_max_words INTEGER,
            abstract_required_headers TEXT,
            imrd_required INTEGER, prisma_abstract_recommended INTEGER,
            reporting_checklist_required INTEGER,
            detailed_search_strategies_required INTEGER,
            word_limit_main INTEGER, word_over_limit_fee INTEGER,
            registration_recommended TEXT, narrative_review_policy TEXT,
            manuscript_structure TEXT, title_format_recommendation TEXT,
            keywords_count_min INTEGER, keywords_count_max INTEGER,
            mesh_keywords_recommended INTEGER,
            submission_url TEXT, source_url TEXT,
            notes TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        )
    """,
    "project_registry": """
        CREATE TABLE IF NOT EXISTS project_registry (
            slug TEXT PRIMARY KEY,
            db_path TEXT NOT NULL,
            name TEXT,
            status TEXT DEFAULT 'active',
            summary TEXT,
            target_journal TEXT,
            last_activity_at TEXT,
            updated_at TEXT
        )
    """,
}

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------


def central_db_path() -> str:
    """The central fact-index lives at the *global* Hermes home (shared across
    profiles): <real HOME>/.hermes/fact-index.db. Journals and the project
    registry are profile-independent reference data.

    Resolution order:
      1. FACT_INDEX_DB env override (tests / special deployments)
      2. nearest ancestor directory named `.hermes` (works for both the
         installed layout ~/.hermes/plugins/fact-infra and other layouts)
      3. fallback: Path.home()/.hermes/fact-index.db
    """
    override = os.environ.get("FACT_INDEX_DB")
    if override:
        return override
    plugins_dir = Path(__file__).resolve().parent
    for anc in plugins_dir.parents:
        if anc.name == ".hermes":
            return str(anc / "fact-index.db")
    return str(Path.home() / ".hermes" / "fact-index.db")


def project_db_path(project_dir: str) -> str:
    return str(Path(project_dir).expanduser() / "fact.db")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Connection helpers
# ---------------------------------------------------------------------------

_local = threading.local()


def _get_conn(db_path: str) -> sqlite3.Connection:
    """Thread-local connection per db path (plugins can be called concurrently
    across sessions)."""
    key = db_path
    conn = getattr(_local, key, None)
    if conn is None:
        if not os.path.exists(db_path):
            raise FileNotFoundError(f"fact.db 不存在: {db_path}")
        if os.path.getsize(db_path) == 0:
            raise ValueError(f"fact.db 是空文件（0 字节），无法读取: {db_path}")
        # 注意：此处不做任何 mkdir/建库——_get_conn 只打开已存在的库（M1 P8 治本）
        # timeout 参数即 busy_timeout，写锁冲突等待上限 30s。
        conn = sqlite3.connect(db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        # Enable WAL mode for better concurrent write safety
        conn.execute("PRAGMA journal_mode=WAL")
        setattr(_local, key, conn)
    return conn


def _exec(db_path: str, sql: str, params: tuple = ()) -> None:
    conn = _get_conn(db_path)
    conn.execute(sql, params)
    conn.commit()


def _rows(db_path: str, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
    cur = _get_conn(db_path).execute(sql, params)
    return [dict(r) for r in cur.fetchall()]


# ---------------------------------------------------------------------------
# Init / schema
# ---------------------------------------------------------------------------


def _migrate(conn: sqlite3.Connection) -> None:
    """Idempotent schema migrations for pre-existing project DBs.

    v1 → v1.1: experiments 表补 updated_at（Claude Code 完善后新库自带；
    存量库 CREATE IF NOT EXISTS 不会加列，这里显式补）。"""
    try:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(experiments)").fetchall()]
        if "updated_at" not in cols:
            conn.execute(
                "ALTER TABLE experiments ADD COLUMN updated_at TEXT DEFAULT (datetime('now'))"
            )
            conn.commit()
    except sqlite3.Error:
        pass  # 表不存在等场景不阻塞


def init_project_db(project_dir: str, slug: str) -> str:
    """Create (if missing) the per-project fact.db and return its path."""
    db_path = project_db_path(project_dir)
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        for ddl in _PROJECT_TABLES.values():
            conn.execute(ddl)
        _migrate(conn)
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)",
            ("schema_version", str(SCHEMA_VERSION)),
        )
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)",
            ("slug", slug),
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def _central_migrate(conn: sqlite3.Connection) -> None:
    """Idempotent central index migrations.

    journals.name 唯一约束（upsert 前提）：清理历史重复行 + 建唯一索引
    （存量表没有 UNIQUE 列定义）。"""
    try:
        # 去重：每个 name 保留最早一行
        conn.execute(
            "DELETE FROM journals WHERE id NOT IN "
            "(SELECT MIN(id) FROM journals GROUP BY name)"
        )
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_journals_name ON journals(name)")
        conn.commit()
    except sqlite3.Error:
        pass


def init_central_db() -> str:
    """Create (if missing) the central fact-index.db and return its path."""
    db_path = central_db_path()
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        for ddl in _CENTRAL_TABLES.values():
            conn.execute(ddl)
        _central_migrate(conn)
        conn.commit()
    finally:
        conn.close()
    return db_path


def ensure_project(project_dir: str, slug: str, name: str = "") -> str:
    """Idempotent project init + registry upsert. Returns db path."""
    db_path = init_project_db(project_dir, slug)
    init_central_db()
    _exec(
        central_db_path(),
        """INSERT INTO project_registry(slug, db_path, name, updated_at)
           VALUES(?,?,?,?)
           ON CONFLICT(slug) DO UPDATE SET db_path=excluded.db_path,
                                            name=excluded.name,
                                            updated_at=excluded.updated_at""",
        (slug, db_path, name or slug, now_iso()),
    )
    return db_path


# ---------------------------------------------------------------------------
# Project resolution
# ---------------------------------------------------------------------------


def resolve_project_db(project: str, cwd: str = "") -> Optional[str]:
    """Resolve a `project` argument to a fact.db path.

    Accepts, in order:
      1. a directory path (…/<slug>/…) that exists / has fact.db
      2. a slug registered in the central index
      3. cwd if it already contains a fact.db
    Returns None when unresolvable.
    """
    cand = project.strip() if project else ""
    def _with_archive_status(path: str) -> str:
        idx_path = central_db_path()
        if os.path.exists(idx_path):
            rows = _rows(idx_path, "SELECT status FROM project_registry WHERE db_path=?", (path,))
            if rows and rows[0].get("status") == "archived":
                return ArchivedProjectPath(path)
        return path
    if not cand:
        if cwd and (Path(cwd) / "fact.db").exists():
            return _with_archive_status(str(Path(cwd) / "fact.db"))
        return None
    p = Path(cand).expanduser()
    if (p / "fact.db").exists():
        return _with_archive_status(str(p / "fact.db"))
    idx = central_db_path()
    if os.path.exists(idx):
        rows = _rows(idx, "SELECT db_path, status FROM project_registry WHERE slug=?", (cand,))
        if rows and os.path.exists(rows[0]["db_path"]):
            path = rows[0]["db_path"]
            if rows[0].get("status") == "archived":
                return ArchivedProjectPath(path)
            return path
    return None


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def status_of(db_path: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    # Whitelist tables to prevent SQL injection
    allowed_tables = ["tasks", "decisions", "issues", "experiments"]
    for table in allowed_tables:
        try:
            out[table] = _rows(db_path, f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]
        except sqlite3.Error:
            out[table] = 0
    out["recent_tasks"] = _recent(db_path, "tasks")
    out["recent_decisions"] = _recent(db_path, "decisions")
    out["recent_issues"] = _recent(db_path, "issues")
    out["recent_experiments"] = _recent(db_path, "experiments")
    return out


def _recent(db_path: str, table: str, limit: int = 5) -> List[Dict[str, Any]]:
    # Whitelist tables to prevent SQL injection
    allowed_tables = ["tasks", "decisions", "issues", "experiments"]
    if table not in allowed_tables:
        return []
    order_col = "updated_at" if table != "experiments" else "updated_at"
    try:
        return _rows(db_path, f"SELECT * FROM {table} ORDER BY {order_col} DESC LIMIT ?", (limit,))
    except sqlite3.Error:
        return []


def touch_activity(db_path: str) -> None:
    idx = central_db_path()
    if not os.path.exists(idx):
        return
    rows = _rows(idx, "SELECT slug FROM project_registry WHERE db_path=?", (db_path,))
    if rows:
        _exec(idx, "UPDATE project_registry SET last_activity_at=? WHERE slug=?",
              (now_iso(), rows[0]["slug"]))


def validate_project_dir(project_dir: str) -> Tuple[Optional[str], Optional[str]]:
    """Ensure the target dir exists and is a directory. Returns (db_path,
    error)."""
    p = Path(project_dir).expanduser().resolve()
    if not p.exists():
        return None, f"目录不存在: {project_dir}"
    if not p.is_dir():
        return None, f"不是目录: {project_dir}"
    return str(p / "fact.db"), None


# ---------------------------------------------------------------------------
# journal helpers (central)
# ---------------------------------------------------------------------------

_JOURNAL_COLS = [
    "name", "publisher", "abbrev", "issn", "if_year", "if_value", "jcr_quartile",
    "abstract_format", "abstract_max_words", "abstract_required_headers",
    "imrd_required", "prisma_abstract_recommended", "reporting_checklist_required",
    "detailed_search_strategies_required", "word_limit_main", "word_over_limit_fee",
    "registration_recommended", "narrative_review_policy", "manuscript_structure",
    "title_format_recommendation", "keywords_count_min", "keywords_count_max",
    "mesh_keywords_recommended", "submission_url", "source_url", "notes",
]


def upsert_journal(data: Dict[str, Any]) -> str:
    """Insert or update a journal record (matched by name). data: subset of
    _JOURNAL_COLS. Returns the journal id (or '?' on lookup miss)."""
    db_path = init_central_db()
    fields = [c for c in _JOURNAL_COLS if c in data]
    if not fields:
        raise ValueError("没有可写入的 journals 字段")
    # name-based insert/update
    name = data.get("name")
    if not name:
        raise ValueError("journals 必须有 name")
    placeholders = ", ".join("?" for _ in fields)
    _exec(
        db_path,
        f"INSERT OR IGNORE INTO journals({', '.join(fields)}) VALUES({placeholders})",
        tuple(data[c] for c in fields),
    )
    upd_cols = ", ".join(f"{c}=?" for c in fields if c != "name")
    if upd_cols:
        _exec(
            db_path,
            f"UPDATE journals SET {upd_cols}, updated_at=? WHERE name=?",
            tuple(data[c] for c in fields if c != "name") + (now_iso(), name),
        )
    rows = _rows(db_path, "SELECT id FROM journals WHERE name=?", (name,))
    return str(rows[0]["id"]) if rows else "?"


def query_journals(filters: Dict[str, Any], limit: int = 20) -> List[Dict[str, Any]]:
    idx = central_db_path()
    if not os.path.exists(idx):
        return []
    where, params = [], []
    for key in ("name", "abbrev", "publisher", "issn", "jcr_quartile"):
        val = filters.get(key)
        if val:
            where.append(f"{key} LIKE ?")
            params.append(f"%{val}%")
    sql = "SELECT * FROM journals"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY name LIMIT ?"
    params.append(limit)
    return _rows(idx, sql, tuple(params))
