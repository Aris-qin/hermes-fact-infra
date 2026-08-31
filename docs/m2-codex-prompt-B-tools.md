You are Codex CLI, writing the **M2 tool-layer** for the `fact-infra` plugin.

## Context

This is the second leg of the M2 multi-agent pipeline. Codex (you) handles tool handlers; claude audits; Adai integrates + writes real data. **A previous codex prompt handled SCHEMA + MIGRATION** (you may assume it landed cleanly — `goals`/`events` tables exist, `goal_id` columns added to tasks/issues/experiments, `_migrate_v2` is called in `resolve_project_db`, `SCHEMA_VERSION = 2`).

You handle ONLY the new tools + status/query refactor + their tests. **No DDL, no migration logic** — that was last prompt.

## Repo location

- Source of truth repo: `/workspace/projects/fact-infra-plugin/`
- Plugin code lives in: `plugin/fact_store.py` + `plugin/__init__.py` (570 lines currently)
- Tests: `plugin/tests/` — current pytest 19 + new schema-migration 8 (from previous codex prompt) = 27 pass baseline
- Spec: `/workspace/projects/fact-infra-plugin/docs/tech-plan-v2-20260831.md` §6

## Specs to implement (§6 of tech-plan-v2-20260831.md)

### §6.1 fact_goal_add (new, M2)

```yaml
params:    project* slug-or-dir, title*, done_criteria*, parent_goal_id?, phase?, position?
validate:  parent_goal_id 存在 -> err; phase 不在 meta.phase_template 且非 NULL -> 警告字段放行 (K3)
           position 缺省 = 同 parent 下 max+1
write:     INSERT goals(origin='normal', status='active'); 自动记 events(text="goal 创建: <title>", goal_id, phase)
return:    goal_id, title, done_criteria, phase, position
errors:    缺 done_criteria -> "缺少必填参数: done_criteria" (K7 强制; backfill 走 origin='backfilled' 路径)
```

### §6.2 fact_goal_update (new, M2)

```yaml
params:    project*, goal_id*, status? (active/done/abandoned), title?, done_criteria?, phase?
closure (C8): status->done/abandoned 时：
             - 查 tasks/issues(goal_id=) 未收尾 + experiments(verdict='pending')
             - 非空且 confirm≠true -> 不执行，返回未收尾清单
             - confirm=true -> 关闭
warning (cb1e30 B6): status->done 且 done_criteria 空 -> 执行 + 返回 warning 字段
side:      completed_at 写入; events 记 status 变更; touch_activity
errors:    goal_id 不存在 -> err
```

### §6.3 fact_phase_set (new, M2)

```yaml
params:    project*, phase*, confirm?
soft-guard (K13): 存在 status='active' 的 goals 且 confirm≠true -> 不执行，返回 active goals 清单 + 要求 confirm=true
soft-constraint (K3): phase 不在 meta.phase_template -> 执行 + 返回 warning (不阻断)
write:     meta.current_phase = phase (唯一真源 C1); events(phase=旧值, text="phase: 旧 -> 新")
errors:    缺 phase -> err
```

### §6.4 fact_note_add (new, M2)

```yaml
params:    project*, text*, goal_id?, refs? (JSON array of {type,value})
           refs.type ∈ {"file","decision_key","issue_key","task_id"}
write:     events(goal_id, phase=meta.current_phase 快照, text, refs)
errors:    refs 非法 JSON 或 type 越界 -> err (服务端 json.loads 校验，不透传字符串)
```

### §6.7 fact_status (改造)

新增段：
1. **当前位置**: meta.current_phase + phase_template + 最近 3 条 events (created_at DESC)
2. **goals 段**: 全部 active goal 逐条 (id/title/phase/done_criteria) + 各 phase done 计数; 完成度按 status 聚合，**不按 current_phase 过滤**; 跨 phase 闭环 goal 保持原归属 phase 标签; NULL 归属单列一行
3. (M3) stale 提示：双条件 — `now - last_activity_at > stale_days` AND `fact.db mtime < 项目目录树最新文件 mtime` (os.walk depth ≤2, exclude fact.db*); 两条件同时满足才提示
4. **交叉校验警告 (348e6b)**: current_phase 与 goal 状态脱钩 -> warning 字段 (e.g. phase=验证 但存在 phase=产品设计 的 active goals)
5. 白名单扩容 (K1): `status_of()` + fact_query 硬编码 4 表 -> 6 表 (+goals/events 计数)

### §6.8 fact_query (改造)

- 白名单：tasks/decisions/issues/experiments/meta -> **+ goals + events**
- 新参数 `goal_id?`：给定则返回 goal 明细 = 本行 + 挂接 tasks/issues/experiments + 子 goals + 相关 events

## Current `__init__.py` pattern (you extend, not rewrite)

```python
def _ok(**payload): return json.dumps({"ok": True, **payload}, ensure_ascii=False, indent=1)
def _err(message, **extra): return json.dumps({"error": message, **extra}, ensure_ascii=False, indent=1)
def _need(args, key): # required arg validator returning (value, error_string)
def _resolve(args, kw): # project -> fact.db path with error handling
```

Existing handlers follow this skeleton. Match the style.

## Tool registry

Look for the registry list in `__init__.py` (the file ends with a dict mapping tool name -> handler). You must add 4 new entries:
- `fact_goal_add` -> `_h_fact_goal_add`
- `fact_goal_update` -> `_h_fact_goal_update`
- `fact_phase_set` -> `_h_fact_phase_set`
- `fact_note_add` -> `_h_fact_note_add`

And modify `_h_fact_status` (add new segments) and `_h_fact_query` (whitelist + goal_id branch).

## Test matrix (§8.2 — your 4 tests)

Add to `plugin/tests/test_m2_tools.py`:

| # | Scenario | Assertion |
|---|---|---|
| T9 | phase_set 守卫/软约束 | (a) 1 active goal + phase_set("x") without confirm -> list returned, meta not changed; (b) confirm=true -> meta updated + event recorded; (c) phase not in template -> warning returned + execution succeeds |
| T10 | goal_update 闭环 | (a) status=done + 1 un-closed task(goal_id=) without confirm -> list, no change; (c) confirm -> closed + completed_at + event; (b) status->done + done_criteria empty -> warning + execute |
| T12 | fact_index / fact_status 健康检查 | (placeholder — already in M1 test_m1.py, you may skip) |
| T14 | backfill dry-run (你可能不写 — third codex prompt handles backfill script) | (skip) |

You focus on T9 + T10 (2 must-pass). T11/T15/T16 already done by previous codex prompt.

## Output format

When done:
1. Brief summary (file + line delta)
2. Test results: `pytest -v` showing your tests pass + the previous 27 still pass (target: 29+ tests green)
3. List of any spec ambiguities (specific — quote §6 line if you diverge)

## Hard constraints

- **DO NOT modify fact_store.py** — that was last prompt; assume it's stable
- **DO NOT touch /workspace/projects/*** — your work is plugin-side only
- **DO NOT push to git** — Adai handles tag/commit
- **DO NOT deploy** — Adai handles rsync

Begin.