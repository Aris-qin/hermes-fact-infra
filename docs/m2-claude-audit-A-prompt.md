You are Claude Code, doing **independent code review** of the M2 schema+migration patch on commit a7eb242.

You are the second leg of a multi-agent pipeline:
- codex (previous leg) produced the schema+migration code in `plugin/fact_store.py` (now 604 lines, was 447) and 8 tests in `plugin/tests/test_m2_schema.py`
- you (now) → independent review: read both files + run pytest, output P0/P1 issue list with file:line + minimal repro
- Adai (last) → integrates fixes

## Repo + commit

- Repo: `/workspace/projects/fact-infra-plugin/` (master branch at commit `a7eb242`)
- Diff stats: `git -C /workspace/projects/fact-infra-plugin show a7eb242 --stat`

## Spec to verify against

`/workspace/projects/fact-infra-plugin/docs/tech-plan-v2-20260831.md` §3 (DDL), §4 (migration), §8.2 (test matrix).

## What to review

1. **`plugin/fact_store.py` (the diff)**
   - `_migrate_v2_project` (§4.1-4.3): PRAGMA user_version convergence, single-transaction DDL, rollback on failure
   - `_migrate_v2_central`: same for central db
   - `_step_1_to_1_1`: experiments.updated_at handling — verify it handles SQLite's ALTER ADD COLUMN non-constant-DEFAULT restriction correctly (the Adai fix uses ADD COLUMN without DEFAULT then UPDATE)
   - `_step_1_1_to_2`: creates goals/events tables + indexes + adds goal_id columns
   - `_project_row_counts` + the diff check at the end of migration
   - Backup creation (.pre-v2.bak) before BEGIN IMMEDIATE
   - `MigrationError` properly raised on all paths
   - `except sqlite3.Error: pass` deleted from migration paths (D2 fix)
   - `PHASE_TEMPLATES` covers all 7 types per spec §3.5
   - project_registry column additions: category, archived_at

2. **`plugin/tests/test_m2_schema.py` (new file, 112 lines)**
   - Tests T1, T2, T3, T7, T8, T11, T15, T16 all present and match §8.2 spec
   - conftest.py `make_project(shape)` factory covers all 6 shapes

3. **Run pytest yourself**: `cd /workspace/projects/fact-infra-plugin && python3 -m pytest plugin/tests/ -v` and confirm 27/27 pass.

## Output format

For each issue, output:
- Severity (P0 blocker / P1 important / P2 minor)
- File:line range
- Quote the problematic code (1-3 lines)
- Minimal-repro: how to trigger
- Recommended fix (1-3 lines of code or design change)

If everything checks out, say "P0: 0, P1: 0" with a one-paragraph rationale.

**Critical**: do NOT propose changes that themselves contain ALTER ADD COLUMN with non-constant DEFAULT. Verify any proposed migration step against SQLite's restriction. Reference R3 / R4 in tech-plan-v2.

Also flag any spec ambiguity you found (e.g. "tech-plan §3 says goals.done_criteria is nullable but §6.1 says goal_add requires it — is this a contradiction or intentional?"). Be specific with quotes.

## Hard constraints on you

- DO NOT modify any file. Read-only review.
- DO NOT push to git
- DO NOT deploy

Begin.