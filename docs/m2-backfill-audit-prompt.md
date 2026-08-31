You are Claude Code, doing **independent code review** of the M2-C backfill fix on commit 21b8e31.

You are the second leg of a multi-agent pipeline:
- Adai (previous leg) wrote `scripts/backfill_registry.py` (afbb1bc) then fixed a dedup bug + idempotence guard (21b8e31) and bumped plugin.yaml to 0.2.0
- you (now) → independent review: read the files, run pytest, output P0/P1 issue list
- Adai (last) → integrates fixes

## Repo

- Repo: `/workspace/projects/fact-infra-plugin/` (master at `21b8e31`)
- Scope: `git show afbb1bc` (backfill script + B1-B5 tests) and `git show 21b8e31` (dedup fix + B7/B8 tests + version bump)

## Files to review

1. `scripts/backfill_registry.py` — whole file (~310 lines)
2. `plugin/tests/test_backfill.py` — whole file (~175 lines)
3. `plugin/plugin.yaml` — version must be 0.2.0

## Spec to verify against

`docs/tech-plan-v2-20260831.md` §7 (backfill 流程) and the 敲定轮补表 in §1 (基建目录注册: M2 预览时 Q 逐项定, 预览不预设排除).

## Review focus

1. **Dedup correctness**: `find_registered()` matches by slug OR by resolved fact.db path. Check: false negatives (double-registration risk), false positives (two distinct projects wrongly merged), path resolution edge cases (symlinks, trailing slash, relative paths).
2. **Apply safety**: `--apply` requires `--only`; apply-time re-check of registry; exception handling per-slug (one failure must not abort the batch). Verify the `reg` variable used in the apply loop is properly sourced.
3. **Goal seeding**: `extract_goals()` heuristic (H2 keywords → status; first H3/bullet → title). Check silent-misclassification risk and whether `seed_goals` uses `origin='backfilled'` per K7.
4. **Zombie handling**: 0-byte fact.db → `zombie (0-byte)` status, excluded from candidates.
5. **K11**: Chinese dirs excluded — verify the mechanism (explicit set vs charset check) and note robustness.
6. **Tests B7/B8**: do they actually pin the multiparticle trap (nested dir registered under different slug) and the apply-time guard? Any hole?
7. Run pytest yourself: `cd /workspace/projects/fact-infra-plugin && python3 -m pytest plugin/tests/ -q` — expect 41 passed. Report the actual count.

## Output format

For each issue:
- Severity (P0 blocker / P1 important / P2 minor)
- File:line
- Quote the problematic code (1-3 lines)
- Minimal repro
- Recommended fix (1-3 lines)

If everything checks out, output `P0: 0, P1: 0` with a one-paragraph rationale. End with a final line exactly: `AUDIT-VERDICT: <PASS|FAIL>`.

## Hard constraints

- DO NOT modify any file. Read-only review.
- DO NOT push to git. DO NOT deploy.

Begin.
