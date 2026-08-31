You are Codex CLI, writing the **M2 backfill script** `scripts/backfill_registry.py` for the `fact-infra` plugin.

## Context

This is the third leg of the M2 multi-agent pipeline. Two previous codex prompts handled SCHEMA+MIGRATION and TOOL LAYER. You handle ONLY the backfill script — a CLI that scans `/workspace/projects/` for fact.db-less project directories and offers to register them + seed goals from progress.md.

**You may assume** the plugin source already has:
- `goals`/`events` tables exist in v2 db
- `fact_init(slug, project_dir, name)` tool works (creates db + registers in central index)
- `fact_goal_add(slug, title, done_criteria, phase?, parent_goal_id?, origin?)` works
- `fact_archive(slug)` works (sets status='archived', archived_at=now)

Adai will execute your script's preview mode then ask Q to confirm; only after confirmation will the `--apply` branch run.

## Repo location

- Source of truth repo: `/workspace/projects/fact-infra-plugin/`
- Scripts dir: `scripts/` (create this dir if absent; .gitignore should already exclude __pycache__)
- Spec: `/workspace/projects/fact-infra-plugin/docs/tech-plan-v2-20260831.md` §7

## Spec (§7)

### Scan rules

- Walk `/workspace/projects/` with `os.walk` **depth ≤3** (cb1e30 B3: flat glob misses `magnetic-coil-sim/multiparticle/`)
- Skip these dirs:
  - `_archive/` (deprecated temp staging, Q 2026-08-31: "临时站会混乱")
  - `已完成归档/` (归档根，唯一根)
  - `_template/`, `_corpus/` (infra)
  - `fact-infra-plugin` itself (already registered)
- **Chinese-directory exclusion (K11)**: skip these specific dirs entirely (don't even show in preview): `前庭神经炎`, `投稿AR预测模型`, `过敏原检测`, `鼻气道自动重建`. Q may add them later when actually resuming work.

### Preview output (--dry-run, the default)

Markdown table with these columns:

| 路径 | 建议 slug | 建议 category | progress.md | 已注册 | 状态 |

Where:
- 路径: full path to detected fact.db (if zero-byte: "0-byte zombie"); or detected project_dir if no fact.db
- 建议 slug: directory name (sanitized: Chinese-only slugs already excluded by K11)
- 建议 category: heuristic guess from directory name keywords:
  - contains "review", "literature", "调研" -> "review"
  - contains "patent", "专利" -> "patent"
  - contains "grant", "nsfc", "基金" -> "grant"
  - contains "paper", "manuscript", "投稿" -> "paper"
  - contains "revision", "修回" -> "revision"
  - contains "clinical" -> "clinical"
  - contains "coil", "liposome", "magnetic" -> "engineering"
  - contains "fact-infra", "mcp", "tool" -> "infra"
  - default: "engineering"
- progress.md: "✓"/"✗"/"empty" (file exists and >100 bytes / no file / file <100 bytes)
- 已注册: "yes (active)" / "yes (archived)" / "no" / "broken (path mismatch)"
- 状态: "candidate" / "skip (K11 Chinese)" / "zombie (0-byte)" / "skip (already registered)"

### Goals heuristic (when --apply)

For each candidate that Q confirms, parse progress.md and extract goals:
1. Read `# H1 title` (first line) as project name
2. Read all `## H2` sections; classify:
   - `## Now`, `## Current`, `## In Progress` -> active goals (origin='backfilled', status='active')
   - `## Next`, `## Next Steps`, `## TODO` -> backlog goals (origin='backfilled', status='active')
   - `## Done`, `## Done recently`, `## Completed` -> done goals (origin='backfilled', status='done')
3. For each section, the first `### H3` or `- bullet` (whichever appears first) under it is the goal title. If neither, use the H2 title itself.
4. **done_criteria is empty for all backfilled goals** (K7 exemption via origin='backfilled'). Insert warning in preview.
5. phase: from `meta.current_phase` if M3 init implemented; otherwise leave NULL.
6. parent_goal_id: NULL (flat, no hierarchy).
7. **If no progress.md or all empty**: just create fact.db + meta + 0 goals. Q may add goals later via fact_goal_add.

### Apply rules (--apply)

- **`--apply` only writes; `--dry-run` is default and prints preview only.**
- `--only slug1,slug2` to limit to specific slugs; if absent, prompts (or in non-interactive mode: requires --only)
- Idempotent: `ensure_project` already idempotent; skip already-registered rows
- For each slug in scope:
  1. `fact_init(slug, project_dir, name=parsed from progress.md H1 or dir name)`
  2. For each goal from heuristic: `fact_goal_add(slug, title=..., done_criteria=NULL, origin='backfilled', phase=...)`
  3. If Q marks a slug as "archive after init" (via flag `--archive slug1,slug2`): `fact_archive(slug)` after init
- `--rollback` to undo a failed apply (not in v1 — leave as TODO comment)

### CLI surface

```
python3 scripts/backfill_registry.py                     # dry-run preview all
python3 scripts/backfill_registry.py --apply --only mihomo-mcp,reviewer-workflow
python3 scripts/backfill_registry.py --archive mihomo-mcp  # init then archive
python3 scripts/backfill_registry.py --json               # machine-readable preview
python3 scripts/backfill_registry.py --projects-root /workspace/projects  # override scan root
```

## Test plan (you write tests for the script itself)

Create `tests/test_backfill.py` with these tests:

| # | Scenario | Assertion |
|---|---|---|
| B1 | Walk depth check | Create `tmp/proj/sub/deep/` with fact.db at level 3 → walker finds it; level 4 → does not |
| B2 | K11 exclusion | tmp root has `前庭神经炎/progress.md` → preview shows zero rows for that path |
| B3 | Already-registered skip | Pre-populate registry; candidate with same slug → marked "skip" not "candidate" |
| B4 | Zero-byte detection | Create 0-byte fact.db → marked "zombie" not "candidate" |
| B5 | Heuristic goal extraction | Build a tmp progress.md with `## Now` + `### Goal A` + `## Done` + `- Goal B done` → extract 2 goals with correct status |
| B6 | --apply with --only | Apply 2 of 5 candidates; verify only 2 fact.dbs created + registry has only 2 new rows |
| B7 | --archive flag | `--apply --archive mihomo-mcp` → fact.db exists + registry.status='archived' + archived_at NOT NULL |

Use `monkeypatch.chdir(tmp_path)` + `--projects-root tmp_path` to isolate filesystem.

## Output format

When done:
1. Brief summary (file + line delta)
2. Test results: `pytest -v` showing your tests pass + the previous 29+ still pass (target: 36+ tests green)
3. List of heuristic keyword overlaps (any directory matching multiple keywords; flag for Q)

## Hard constraints

- **DO NOT modify `plugin/fact_store.py` or `plugin/__init__.py`** — previous codex prompts handled that
- **DO NOT actually run `--apply` against /workspace/projects/*** — Adai does that after Q confirms preview
- **DO NOT push to git** — Adai handles tag/commit
- **DO NOT deploy** — Adai handles rsync
- The script must work as a standalone Python script (no Hermes context); uses sqlite3 + os only

Begin.