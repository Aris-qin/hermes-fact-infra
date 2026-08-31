You are Codex, the implementation leg of a multi-agent pipeline, writing **M3（归档与时效）** code for the fact-infra plugin. Read-only code writing; do not push.

## Pipeline roles
- codex (you): implement M3 per spec → run tests until green
- claude code (next): independent review of your diff
- Adai: integrates + deploys

## Repo
`/workspace/projects/fact-infra-plugin/` (master, working tree at `e443f6a`; current 42/42 tests pass).
Spec: `docs/tech-plan-v2-20260831.md` — M3 scope = §6.6 (init) / §6.9 (archive) / §6.5 (rebind activate) / §6.7 (stale) / §9; test matrix §8.2 rows T1, T6, T13 (M3 parts) + new stale tests.

## Current state (baseline, do not break)
- `plugin/fact_store.py` (626 lines): v2 migration done (`_migrate_v2_project`/`_migrate_v2_central`), `ensure_project()` idempotent, `init_project_db()` migrates+writes meta slug, `_rows/_exec`, `PHASE_TEMPLATES` already in `__init__.py` (8 types incl. infra).
- `plugin/__init__.py` (866 lines): 24 handlers. `_h_fact_init` (M2 state — no project_type, no phase template); `_h_fact_archive` (M2 state — no self-check, no force, no archived_at, no mv guidance); `_h_fact_rebind` (M1 state — no activate/archived guard); `_h_fact_status` (M2 state — has location/goals/cross-check warning, **no stale hint**); `_h_fact_index` (M1 health check only — has path_ok, **no category/status filter, no age/stale marker**).
- `meta` keys today: schema_version, slug (set by init_project_db). Need: phase_template, current_phase.

## M3 spec (implement ALL)

### 1. fact_init（§6.6）— add `project_type` (required)
- New required param `project_type`; valid = keys of PHASE_TEMPLATES (incl. "infra"); out-of-range → err.
- On init: write `meta.phase_template` = JSON(PHASE_TEMPLATES[type]); `meta.current_phase` = first phase of template; register registry row **with category=project_type** (ensure_project currently doesn't write category — add it).
- Rerun semantics: existing db re-init with a different type → keep goals, reset current_phase to new template's first phase, refresh phase_template, append an events row; same-type rerun = idempotent, no side effects.
- Archived registry row: do NOT auto-revive → `_err("项目已归档…用 fact_rebind activate=true")`.

### 2. fact_archive v2（§6.9）— self-check + force + mv guidance
- Before archiving: collect active goals list + open issues list (K9).
- If there are unclosed items AND force != true → return warning + the lists, DO NOT archive (C-7). force=true → proceed.
- On execute: `status='archived'`, `archived_at=now`, `updated_at=now`.
- Output must include the two-step guidance (K9): (1) fact_archive done here, (2) human `mv` dir to `已完成归档/<slug>/`, then if db_path goes stale run fact_rebind.

### 3. fact_rebind（§6.5 M3 扩展）— archived guard + activate
- If registry row status='archived' and activate != true → return prompt asking for confirmation (do NOT auto-fix path).
- activate=true → `status='active'`, `archived_at=NULL`, `updated_at=now`; proceed to path fix as M1.
- Path fix behavior unchanged (multi-candidate → err list; none → err; don't guess).

### 4. fact_status stale 提示（§6.7 K8）— dual condition
- `stale_days` from plugin.yaml default 14, overridable per-project via meta.stale_days.
- Dual condition (both must hold): (a) `now − last_activity_at > stale_days`, AND (b) `fact.db mtime < newest file mtime in project dir tree` (os.walk depth ≤2, excluding fact.db*). If both → append a stale warning block to the status output.

### 5. fact_index（§6.10 M2 剩余 + M3）— filters + stale marker
- Add `category?` / `status?` filters.
- Age marker: `age_days = now − (last_activity_at ?? fact.db file mtime)`; if `> stale_days` mark the row stale (do NOT open each db — stat only, zero extra cost).

### 6. plugin.yaml
- Bump `version: 0.2.0` → `0.3.0`; add `stale_days: 14`.

## Tests (add to `plugin/tests/`)
- T1 (M3): fact_init with project_type → uv=2, meta has 3 keys (phase_template/current_phase/slug), registry row has category.
- init rerun with different type → goals kept, current_phase reset, events appended; same type → no side effects.
- init on archived row → err message mentions fact_rebind activate.
- archive v2: unclosed goals/issues + no force → not archived + lists returned; force=true → archived + archived_at set.
- rebind: archived + no activate → blocked; archived + activate=true → active, archived_at NULL.
- stale: dual-condition test (aged last_activity + newer project file → hint; quiet project → no hint).
- index: category filter + stale marker via mtime age.
- Keep all 42 existing tests green; run `python3 -m pytest plugin/tests/ -q` until 100% pass (no `-x`, want full count).

## Constraints
- SQLite: no ALTER ADD COLUMN with non-constant DEFAULT. Use `_add_column_if_missing` for new columns (check schema DDL for `archived_at` in project_registry — add if missing in central migration, non-destructive).
- Don't remove or rename existing tool names/params (plugin is live); only extend.
- Don't touch `scripts/` or `docs/` except where a test needs a fixture. No deploys, no git push, no file deletes outside your own additions.
- End your reply with a short summary: files changed, test count, and `M3-DONE`.

Begin.
