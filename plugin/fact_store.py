"""fact-infra: SQLite storage layer for the fact infrastructure plugin.

Layout (per DESIGN.md):
- Project fact.db:  <project_dir>/fact.db   -- per-project source of truth
- Central index:    ~/.hermes/fact-index.db -- journals + project registry

Schema v2. ``PRAGMA user_version`` is the migration authority; the historical
``meta.schema_version`` value is retained only for compatibility.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCHEMA_VERSION = 2

PHASE_TEMPLATES = {
    "engineering": ["建档", "git", "产品设计", "技术方案", "迭代生成", "验证"],
    "paper": ["选题", "检索", "大纲", "初稿", "投稿", "修回", "发表"],
    "review": ["选题", "检索", "综合大纲", "撰写", "定稿"],
    "revision": ["意见分析", "补实验", "写作", "提交"],
    "grant": ["方向确定", "本子撰写", "形式审查", "函评", "会评", "提交"],
    "patent": ["交底", "撰写", "提交", "答复"],
    "clinical": ["建档", "方案", "迭代生成", "验证"],
    "infra": ["建档", "方案", "迭代生成", "验证"],
}


class MigrationError(RuntimeError):
    """Raised when a schema migration cannot complete atomically."""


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
            goal_id INTEGER,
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
            goal_id INTEGER,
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
            goal_id INTEGER,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        )
    """,
    "goals": """
        CREATE TABLE IF NOT EXISTS goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            done_criteria TEXT,
            status TEXT NOT NULL DEFAULT 'active'
                   CHECK (status IN ('active','done','abandoned')),
            parent_goal_id INTEGER,
            phase TEXT,
            origin TEXT NOT NULL DEFAULT 'normal'
                   CHECK (origin IN ('normal','backfilled')),
            position INTEGER,
            created_at TEXT DEFAULT (datetime('now')),
            completed_at TEXT
        )
    """,
    "events": """
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            goal_id INTEGER,
            phase TEXT,
            text TEXT NOT NULL,
            refs TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        )
    """,
}

_PROJECT_V2_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_goals_status ON goals(status)",
    "CREATE INDEX IF NOT EXISTS idx_goals_parent ON goals(parent_goal_id)",
    "CREATE INDEX IF NOT EXISTS idx_events_goal ON events(goal_id)",
    "CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at)",
)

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
            updated_at TEXT,
            category TEXT,
            archived_at TEXT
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


def parse_timestamp_utc(ts: str) -> Optional[datetime]:
    """容错解析时间戳，统一按 UTC 解释。

    接受格式：
    - ISO 8601 Z: '2026-09-01T12:34:56Z'
    - ISO 8601 带 offset: '2026-09-01T12:34:56+00:00'
    - SQLite naive: '2026-09-01 12:34:56' (按 UTC 解释)

    非法值返回 None（安全降级）。
    """
    if not ts or not isinstance(ts, str):
        return None
    ts = ts.strip()

    # ISO 8601 with Z
    if ts.endswith('Z'):
        try:
            return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    # ISO 8601 with offset
    if 'T' in ts and ('+' in ts or ts.count('-') > 2):
        try:
            return datetime.fromisoformat(ts).astimezone(timezone.utc)
        except (ValueError, AttributeError):
            return None

    # SQLite naive format (interpret as UTC)
    if ' ' in ts and 'T' not in ts:
        try:
            return datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    return None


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


def _exec_change(db_path: str, sql: str, params: tuple = ()) -> int:
    """执行修改语句并返回受影响的行数。用于 UPDATE/DELETE 的命中检查。"""
    conn = _get_conn(db_path)
    cur = conn.execute(sql, params)
    rowcount = cur.rowcount
    conn.commit()
    return rowcount


def _rows(db_path: str, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
    cur = _get_conn(db_path).execute(sql, params)
    return [dict(r) for r in cur.fetchall()]


# ---------------------------------------------------------------------------
# Init / schema
# ---------------------------------------------------------------------------


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def _read_user_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def _set_user_version(conn: sqlite3.Connection, version: int) -> None:
    conn.execute(f"PRAGMA user_version = {version}")


def _add_column_if_missing(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def _create_project_v2(conn: sqlite3.Connection) -> None:
    for ddl in _PROJECT_TABLES.values():
        conn.execute(ddl)
    for ddl in _PROJECT_V2_INDEXES:
        conn.execute(ddl)


def _step_1_to_1_1(conn: sqlite3.Connection) -> None:
    """Add experiments.updated_at if missing (legacy v1 db quirk).

    SQLite restriction: ALTER TABLE ADD COLUMN cannot use a non-constant DEFAULT
    (e.g. datetime('now')) — that is only allowed when CREATING a new table.
    Migration adds the column without DEFAULT, then back-fills existing rows so
    downstream code can treat the column as populated. New v2 dbs get the
    DEFAULT clause via CREATE TABLE in `_create_project_v2`.
    """
    cols = {row[1] for row in conn.execute("PRAGMA table_info(experiments)")}
    if "updated_at" not in cols:
        conn.execute("ALTER TABLE experiments ADD COLUMN updated_at TEXT")
        conn.execute(
            "UPDATE experiments SET updated_at = datetime('now') "
            "WHERE updated_at IS NULL OR updated_at = ''"
        )


def _step_1_1_to_2(conn: sqlite3.Connection) -> None:
    conn.execute(_PROJECT_TABLES["goals"])
    conn.execute(_PROJECT_TABLES["events"])
    for ddl in _PROJECT_V2_INDEXES:
        conn.execute(ddl)
    _add_column_if_missing(conn, "tasks", "goal_id", "goal_id INTEGER")
    _add_column_if_missing(conn, "issues", "goal_id", "goal_id INTEGER")
    _add_column_if_missing(conn, "experiments", "goal_id", "goal_id INTEGER")


def _project_row_counts(conn: sqlite3.Connection) -> Dict[str, int]:
    return {
        table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("tasks", "decisions", "issues", "experiments")
    }


def _migrate_v2_project(conn: sqlite3.Connection, db_path: str) -> None:
    """Converge a project database to v2 in one transaction."""
    uv = _read_user_version(conn)
    tables = _table_names(conn)
    if uv == 0:
        if "meta" in tables:
            row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            if row and row[0] is not None:
                try:
                    uv = int(row[0])
                except ValueError as exc:
                    raise MigrationError(f"无效 schema_version: {row[0]}") from exc
                conn.execute("BEGIN IMMEDIATE")
                try:
                    _set_user_version(conn, uv)
                    conn.commit()
                except sqlite3.Error as exc:
                    conn.rollback()
                    raise MigrationError(f"schema 版本收敛失败: {exc}") from exc
            elif tables == {"meta"}:
                # A db that only has the meta table (no schema_version row)
                # is effectively empty/abandoned — treat as fresh: create v2
                # schema in place (claude audit P0-3 fix, 2026-08-31).
                conn.execute("BEGIN IMMEDIATE")
                try:
                    _create_project_v2(conn)
                    _set_user_version(conn, SCHEMA_VERSION)
                    conn.commit()
                except sqlite3.Error as exc:
                    conn.rollback()
                    raise MigrationError(f"schema 迁移失败: {exc}") from exc
                return
            else:
                raise MigrationError("无法确定项目库 schema 版本")
        elif not tables:
            conn.execute("BEGIN IMMEDIATE")
            try:
                _create_project_v2(conn)
                _set_user_version(conn, SCHEMA_VERSION)
                conn.commit()
                return
            except sqlite3.Error as exc:
                conn.rollback()
                raise MigrationError(f"schema 迁移失败: {exc}") from exc
    if uv >= SCHEMA_VERSION:
        return
    if uv != 1:
        raise MigrationError(f"未知 schema 版本: {uv}")

    backup_path = f"{db_path}.pre-v2.bak"
    if not os.path.exists(backup_path):
        try:
            shutil.copy2(db_path, backup_path)
        except OSError as exc:
            raise MigrationError(f"创建迁移备份失败: {exc}") from exc
    try:
        conn.execute("BEGIN IMMEDIATE")
        before = _project_row_counts(conn)
        _step_1_to_1_1(conn)
        _step_1_1_to_2(conn)
        if _project_row_counts(conn) != before:
            raise MigrationError("迁移前后核心表行数不一致")
        _set_user_version(conn, SCHEMA_VERSION)
        conn.commit()
    except (sqlite3.Error, MigrationError) as exc:
        conn.rollback()
        if isinstance(exc, MigrationError):
            raise
        raise MigrationError(f"schema 迁移失败: {exc}") from exc


def init_project_db(project_dir: str, slug: str) -> str:
    """Create (if missing) the per-project fact.db and return its path."""
    db_path = project_db_path(project_dir)
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        _migrate_v2_project(conn, db_path)
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)", ("schema_version", "1"))
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)", ("slug", slug))
        conn.commit()
    finally:
        conn.close()
    return db_path


def _step_central_1_to_2(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM journals WHERE id NOT IN (SELECT MIN(id) FROM journals GROUP BY name)")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_journals_name ON journals(name)")
    _add_column_if_missing(conn, "project_registry", "category", "category TEXT")
    _add_column_if_missing(conn, "project_registry", "archived_at", "archived_at TEXT")


def _migrate_v2_central(conn: sqlite3.Connection) -> None:
    uv = _read_user_version(conn)
    if uv >= SCHEMA_VERSION:
        return
    try:
        conn.execute("BEGIN IMMEDIATE")
        if "project_registry" in _table_names(conn):
            # Legacy central db must match v1 schema (journals + project_registry
            # with expected columns) — do not blindly ALTER unknown structures
            # (claude audit P1 2026-08-31: user_version=0 may be arbitrary structure).
            pcols = {r[1] for r in conn.execute("PRAGMA table_info(project_registry)")}
            if "db_path" not in pcols:
                raise MigrationError(
                    "中央库 project_registry 列结构异常（缺 db_path 列）—— 无法安全迁移，请人工检查"
                )
            _step_central_1_to_2(conn)
        else:
            for ddl in _CENTRAL_TABLES.values():
                conn.execute(ddl)
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_journals_name ON journals(name)")
        _set_user_version(conn, SCHEMA_VERSION)
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        raise MigrationError(f"中央索引 schema 迁移失败: {exc}") from exc


def init_central_db() -> str:
    """Create (if missing) the central fact-index.db and return its path."""
    db_path = central_db_path()
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        _migrate_v2_central(conn)
    finally:
        conn.close()
    return db_path


def ensure_project(project_dir: str, slug: str, name: str = "", category: str = "") -> str:
    """Idempotent project init + registry upsert. Returns db path."""
    db_path = init_project_db(project_dir, slug)
    init_central_db()
    idx_path = central_db_path()
    existing = _rows(idx_path, "SELECT db_path,name,category FROM project_registry WHERE slug=?", (slug,))
    # claude audit P2-3: 去掉 `not category` 短路——调用方显式传空字符串时不应吞掉
    # 更新（让 ON CONFLICT 的 COALESCE 处理 NULL/空）；仅当 category 完全一致才短路
    if existing and existing[0].get("db_path") == db_path and existing[0].get("category") == category:
        return db_path
    _exec(
        idx_path,
        """INSERT INTO project_registry(slug, db_path, name, category, updated_at)
           VALUES(?,?,?,?,?)
           ON CONFLICT(slug) DO UPDATE SET db_path=excluded.db_path,
                                            name=excluded.name,
                                            category=COALESCE(excluded.category, project_registry.category),
                                            updated_at=excluded.updated_at""",
        (slug, db_path, name or slug, category or None, now_iso()),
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
    # Whitelist tables to prevent SQL injection (K1: +goals/events in v2)
    allowed_tables = ["tasks", "decisions", "issues", "experiments", "goals", "events"]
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
    # Whitelist tables to prevent SQL injection (K1: +goals/events in v2)
    allowed_tables = ["tasks", "decisions", "issues", "experiments", "goals", "events"]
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
