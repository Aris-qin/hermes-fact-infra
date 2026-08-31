You are Claude Code, doing **independent code review** of the M3（归档与时效）patch written by codex on commit base e443f6a (working tree modified).

Pipeline: codex (previous leg) wrote M3 implementation; you (now) review; Adai (last) integrates fixes.

## Repo
`/workspace/projects/fact-infra-plugin/` — working tree has uncommitted changes to `plugin/__init__.py` and `plugin/fact_store.py` and `plugin/plugin.yaml` (version 0.3.0, stale_days: 14). Spec: `docs/tech-plan-v2-20260831.md` §6.5/§6.6/§6.7/§6.9/§6.10 + §8.2 test matrix (T1/T6/T13).

## What to review

1. **`git diff` of the working tree** — run `git -C /workspace/projects/fact-infra-plugin diff` and read the M3 changes:
   - `_h_fact_init`: project_type required + validated against PHASE_TEMPLATES; archived-row guard (`_err` with fact_rebind hint); phase_template/current_phase meta write; rerun semantics (different type → reset phase, keep goals, append event; same type → idempotent). Check: does the rerun branch correctly avoid side effects on same-type? Does the archived guard fire before any write?
   - `_h_fact_archive`: self-check (active goals + open issues, K9) with force gate (C-7); archived_at write; two-step guidance output. Check: is the self-check run on the right db (project db, not central)? Does force bypass correctly?
   - `_h_fact_rebind`: archived guard without activate → err; activate=true → status active + archived_at NULL. Check: ordering of the UPDATEs (activate then path fix) — any risk of clobbering archived_at?
   - `_h_fact_status` stale: dual condition (age > stale_days AND fact.db mtime < newest project file, os.walk depth ≤2 excluding fact.db*). Check the walk depth logic and the newest-file computation.
   - `_h_fact_index`: category/status filters + stale marker (age > 14). Check filter SQL construction (injection? parameterized?) and stale computation.
   - `fact_store.ensure_project`: new category param + idempotent early-return. Check: does early return break the rerun-with-different-category case? ON CONFLICT category=COALESCE semantics.

2. **Missing tests**: codex did NOT add any new test files — `python3 -m pytest plugin/tests/ -q` still reports 42 passed. The M3 spec (§8.2) requires coverage for T1 (fact_init project_type), T6 (archived guard), T13 (rebind activate), plus archive force-gate, stale dual-condition, index filters. Flag this as a P0 deliverable gap and specify the minimal test list that must be added.

3. Run pytest yourself and confirm 42 pass (baseline intact).

## Output format
For each issue: Severity (P0/P1/P2), File:line, quote 1-3 lines, minimal repro, recommended fix (1-3 lines).
End with final line exactly: `AUDIT-VERDICT: <PASS|FAIL>` and a P0/P1 count summary.

## Hard constraints
- DO NOT modify any file (read-only review). DO NOT push, DO NOT deploy.
- Flag spec deviations with quotes from tech-plan-v2-20260831.md.

Begin.
