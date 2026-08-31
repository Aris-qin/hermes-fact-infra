You are Codex CLI, writing the **M2 schema + migration** layer for the `fact-infra` plugin.

## Context

This is a multi-agent pipeline:
- codex (you) → writes code + tests for SCHEMA + MIGRATION only (this prompt)
- claude (later) → reviews your code; expects P0/P1 list with file:line and minimal-repro
- Adai (last) → integrates, runs your tests on a tmp tree, and writes real data

**YOU MUST NOT touch any file under /workspace/projects/**. Your work is purely plugin-side (DDL + migration + tests in tmp fixtures). The real 5 active fact.dbs will be migrated by Adai later.

## Repo location

- Source of truth repo: `/workspace/projects/fact-infra-plugin/`
- Plugin code lives in: `plugin/fact_store.py` (447 lines) + `plugin/__init__.py` (570 lines)
- Tests live in: `plugin/tests/` (conftest.py + test_fact_store.py + test_m1.py, pytest 19 tests pass)
- M1 commit: 1021d0c (fact_rebind, registry health-check, P8 P10 fixes)
- Tag for fallback: `v1.2-plans-final`

## Current state (you may assume)

```python
# fact_store.py
SCHEMA_VERSION = 1  # will become 2

def _get_conn(db_path: str) -> sqlite3.Connection:
    # Already has: os.path.exists + 0-byte reject (P8 fix)
    # Already: WAL mode, timeout=30 (busy_timeout)
    # Already: thread-local conn cache

# _migrate() — has one `except sqlite3.Error: pass` at lines 213-221
# _central_migrate() — has one `except sqlite3.Error: pass` at lines 247-261
# Both are P0 to remove per D2.

# _PROJECT_TABLES = {"meta", "tasks", "decisions", "issues", "experiments"}
# _CENTRAL_TABLES = {"journals", "project_registry"}
# project_registry columns: slug, db_path, name, status, summary, target_journal, last_activity_at, updated_at
# status default 'active' (CHECK constraint NOT present — string enum)
```

**Verified by Q 2026-08-31:**
- All 5 real fact.dbs: `meta.schema_version='1'`, `PRAGMA user_version=0`, `experiments.updated_at` already present (R4 defensive step still in ladder, but most existing dbs skip it)
- Central fact-index.db: no `meta` table, `user_version=0`, journals(0) + project_registry(5 rows)
- One zombie 0-byte fact.db already cleaned up (magnetic-coil-sim/fact.db)
- multiparticle-sim registry row already rebound to /workspace/projects/magnetic-coil-sim/multiparticle/fact.db

## What you MUST implement (tech-plan-v2-20260831.md)

Read `/workspace/projects/fact-infra-plugin/docs/tech-plan-v2-20260831.md` §3 and §4 first. Spec is locked. Here is the summary:

### §3 Schema v2 DDL

**Project DB new tables:**
- `goals` (id, title, done_criteria nullable, status CHECK active/done/abandoned, parent_goal_id, phase, origin CHECK normal/backfilled, position, created_at, completed_at) + idx_goals_status + idx_goals_parent
- `events` (id, goal_id nullable, phase nullable, text NOT NULL, refs JSON, created_at, updated_at) + idx_events_goal + idx_events_created

**Project DB ALTER existing tables:**
- `tasks       ADD COLUMN goal_id INTEGER`
- `issues      ADD COLUMN goal_id INTEGER`
- `experiments ADD COLUMN goal_id INTEGER`

**Central DB ALTER:**
- `project_registry ADD COLUMN category TEXT` (concept: project_type per K2)
- `project_registry ADD COLUMN archived_at TEXT` (fact_archive v2 uses this)

**`PHASE_TEMPLATES` constant (7 types):**

```python
PHASE_TEMPLATES = {
    "engineering": ["建档","git","产品设计","技术方案","迭代生成","验证"],
    "paper":       ["选题","检索","大纲","初稿","投稿","修回","发表"],
    "review":      ["选题","检索","综合大纲","撰写","定稿"],
    "revision":    ["意见分析","补实验","写作","提交"],
    "grant":       ["方向确定","本子撰写","形式审查","函评","会评","提交"],
    "patent":      ["交底","撰写","提交","答复"],
    "clinical":    ["建档","方案","迭代生成","验证"],
    "infra":       ["建档","方案","迭代生成","验证"],
}
```

### §4 Migration mechanism

- D1 schema anchor: **PRAGMA user_version** is the single source of truth
  - Convergence: on opening a v1 db, one-time read `meta.schema_version` → set `PRAGMA user_version` to that value (then freeze meta key, user_version is read-only after)
- D2 transaction: **single transaction** `BEGIN IMMEDIATE -> all DDL -> write user_version -> COMMIT`; on any `sqlite3.Error` -> ROLLBACK + raise
  - **Delete both `except sqlite3.Error: pass`** in `_migrate()` and `_central_migrate()` (P0)
- D3 concurrency correction: **keep** `connect(timeout=30)`. Add a comment: "timeout parameter IS busy_timeout (write-conflict wait limit 30s)". Do NOT introduce busy_timeout=5000.

**Trigger point:** `_migrate_v2` MUST be called in `resolve_project_db` after path resolution, before returning. Also called from `init_project_db` (fresh init path: create v2 full schema + uv=2 directly). Central db migration lives in `init_central_db()`.

### §4.4 Migration safety net (cb1e30 B8)

1. **Backup** before v1->v2: `shutil.copy2(db, db + ".pre-v2.bak")` (single file ~40KB, one-time)
2. **Row-count check** before/after migration on tasks/decisions/issues/experiments; mismatch -> ROLLBACK + raise
3. **Downgrade safety:** v2 only adds tables/cols. v0.1.0 code opening v2 db will still work — old handlers use dict-key access; new cols/tables ignored.

## Test matrix (§8.1-8.2)

**You MUST add these tests to `plugin/tests/`. Use pytest fixtures from a NEW `conftest_factory.py` or extend the existing conftest.py. Each fixture creates a tmp dir + tmp FACT_INDEX_DB env var.**

### §8.1 conftest fixtures — provide 5 shape factories:

```python
def make_project(tmp_path, slug, shape) -> str:
    """Returns project_dir path. Shapes:
    - 'v1': seed v1 db (meta schema_version='1' + 4 tables + 5 rows in each table) — simulates existing project
    - 'v2': empty dir, will be filled by init -> v2 schema
    - 'empty': just a dir, no fact.db (for resolve testing)
    - 'legacy-exp': v1 db missing experiments.updated_at (tests step 1->1.1)
    - 'zero-bytes': 0-byte fact.db (already cleaned in M1 but test rejects)
    """
```

Plus `monkeypatch.setenv("FACT_INDEX_DB", str(tmp_path / "fact-index.db"))` in a session fixture.

### §8.2 Tests to implement (8 minimum, target >=16 in full M2 — you do these 8 + leave placeholders for the 8 tool-layer ones which a later codex prompt handles):

| # | Scenario | Assertion |
|---|---|---|
| T1 | Fresh `init_project_db` (no project_type yet — that's M3; you only test v2 schema) | uv=2; goals/events/索引 exist; meta has slug + schema_version; 中央索引未碰 |
| T2 | v1 db opened via `resolve_project_db` | Auto-migrated; uv=2; 4-table row counts match; goals/events empty; `.pre-v2.bak` exists |
| T3 | legacy-exp db (v1, missing experiments.updated_at) | 1->1.1 step adds the column successfully |
| T7 | goals CHECK constraint | `INSERT INTO goals(status='xxx')` -> `sqlite3.IntegrityError` |
| T8 | Concurrent writes | Two separate connections (not thread-local): A holds `BEGIN IMMEDIATE`; B's INSERT must wait then succeed when A commits. No `OperationalError: locked`. (timeout=30 actually means busy_timeout=30000.) |
| T11 | Migration failure rollback | monkeypatch a `_step_1_1_to_2` to raise; assert: whole transaction rolled back; uv unchanged (still 1); `.pre-v2.bak` exists; subsequent resolve retries cleanly |
| T15 | Downgrade safety | Create v2 db (fresh init); run `init_project_db` with `_PROJECT_TABLES` only (simulating v1 code); assert: still works, can read tasks/decisions |
| T16 | Central legacy migration | Write a fact-index.db WITHOUT meta table + WITH project_registry(legacy 5 rows) + uv=0 -> after `init_central_db()`: uv=2, registry rows intact (no loss), journals unique index in place |

## Code style requirements

1. Keep code Python 3.10+ compatible (project uses 3.12.14)
2. Idempotent migrations: every `_migrate_*` re-runnable on already-migrated db
3. **PRAGMA user_version is read with the standard pattern**: `uv = conn.execute("PRAGMA user_version").fetchone()[0]`
4. Setting user_version: `conn.execute(f"PRAGMA user_version = {n}")` (no binding — SQLite doesn't allow parameter binding for PRAGMA)
5. **Backup must happen BEFORE BEGIN IMMEDIATE** (avoid holding a write lock while doing shutil.copy on a possibly-locked-by-other-process db; though in practice nobody else holds it)
6. Raise a custom exception class `MigrationError(RuntimeError)` for migration failures
7. Do NOT remove the `except sqlite3.Error` pattern from `_get_conn` line 178-181 — those are P8 fix guards, KEEP them

## Output format

When done, reply with:
1. Brief summary of changes (file + line count delta)
2. Test results: `pytest -v` showing your 8 tests pass + the existing 19 still pass
3. List of any spec ambiguities you hit (be specific — if §3 DDL says one thing but §8.2 test expects another, flag it)

## Hard constraints

- **DO NOT modify `__init__.py`** — that has handlers and tool layer; a later codex prompt handles tool layer
- **DO NOT modify `tests/test_m1.py`** — those tests must keep passing
- **DO NOT touch /workspace/projects/*** — your work is plugin-side only
- **DO NOT push to git** — Adai handles tag/commit
- **DO NOT deploy** — Adai handles rsync to ~/.hermes/plugins/fact-infra/

Begin.