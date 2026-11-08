# Fact 基础设施 Plugin — 设计文档 v0.1

创建：2026-08-26
作者：Q + adai
状态：设计确认中（未实现）

---

## 0. 背景与决策记录

从 OpenClaw fact.db（7 表业务事实库 + fact.py CLI + markdown 双写纪律）迁移概念，在 Hermes 侧重新实现为 **plugin**，做科研项目管理的事实真相源。

**已确认决策（2026-08-26 与 Q 拍板）：**

| # | 决策 | 内容 |
|---|------|------|
| D1 | 数据布局 | **C 方案：项目级 fact.db（每项目一个）+ 轻量中央索引** |
| D2 | journals 中央化 | 期刊画像表是**跨项目共享参考数据**，放中央（profile 级），不放项目库 |
| D3 | 不做双写 | **fact.db 是唯一真源**。progress.md 不参与双写（其内容与 fact 重复，无必要） |
| D4 | 层级边界 | fact = 事实真相源层；**kanban = 任务追踪层（执行队列）**，两者不同层级、不纠缠 |

---

## 1. 架构总览

```
┌─ 中央（profile 级）fact-index.db ─────────────────┐
│  journals（期刊画像，跨项目共享）                  │
│  project_registry（slug→库路径→状态快照）          │
└──────────────────────────────────────────────────┘
        ▲ 索引/查询（只读聚合，坏了不影响业务）
        │
┌─ 每个科研项目（/workspace/projects/<slug>/）──────┐
│  fact.db  ← 该项目的唯一事实真源                  │
│    ├─ meta        （schema_version, slug）        │
│    ├─ decisions   （决策+理由）                   │
│    ├─ issues      （问题+假设+绕行）              │
│    ├─ experiments （输入→预期→实际→结论 闭环）    │
│    └─ tasks       （项目任务进度事实）            │
└──────────────────────────────────────────────────┘
```

- **安全**：prompt injection / agent 误读天然隔离——读别的项目必须显式传路径
- **可控**：归档/删除项目 = 移目录/删库，无孤儿数据
- **维护**：schema 用 `meta.schema_version` + 打开时自动 migrate；跨项目总览走中央索引

## 2. 数据模型

### 2.1 项目级 fact.db（sqlite，位于项目根目录）

```sql
-- schema_version = 1

CREATE TABLE meta (
  key TEXT PRIMARY KEY,           -- schema_version / created_at / updated_at / slug
  value TEXT
);

CREATE TABLE tasks (              -- 项目任务进度事实（≠ kanban 队列）
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  type TEXT DEFAULT 'task',       -- task / writing / experiment / review ...
  status TEXT DEFAULT 'todo',     -- todo / doing / done / blocked / cancelled
  priority TEXT DEFAULT 'medium',
  notes TEXT,
  completed_at TEXT,
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE decisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  decision_key TEXT UNIQUE,       -- 如 AZTC-decision-01
  title TEXT NOT NULL,
  status TEXT DEFAULT 'active',   -- active / superseded / resolved
  summary TEXT,
  rationale TEXT,                 -- 为什么这么定（核心）
  source_file TEXT,               -- 关联 docx/md
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE issues (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  issue_key TEXT UNIQUE,          -- 如 R4-2(1)
  title TEXT NOT NULL,
  status TEXT DEFAULT 'open',     -- open / workaround / resolved
  severity TEXT DEFAULT 'medium', -- high / medium / low
  hypothesis TEXT,                -- 对应实验假设
  workaround TEXT,
  resolved_at TEXT,
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE experiments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  issue_key TEXT,                 -- 关联 issues（若有关）
  name TEXT NOT NULL,             -- 如 "频率扫描补测"
  input_config TEXT,              -- 参数/条件（应变/频率/温度...）
  expected_result TEXT,           -- 预期（对应审稿人要求）
  actual_result TEXT,             -- 实际结果
  verdict TEXT,                   -- conclude / partial / fail / pending
  run_at TEXT,
  notes TEXT,
  created_at TEXT DEFAULT (datetime('now'))
);
```

### 2.2 中央 fact-index.db（profile 级：`~/.hermes/profiles/q-hf/fact-index.db`）

```sql
CREATE TABLE journals (           -- 期刊画像（27 字段，跨项目共享）
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL, publisher TEXT, abbrev TEXT, issn TEXT,
  if_year TEXT, if_value TEXT, jcr_quartile TEXT,
  abstract_format TEXT, abstract_max_words INTEGER, abstract_required_headers TEXT,
  imrd_required INTEGER, prisma_abstract_recommended INTEGER,
  reporting_checklist_required INTEGER, detailed_search_strategies_required INTEGER,
  word_limit_main INTEGER, word_over_limit_fee INTEGER,
  registration_recommended TEXT, narrative_review_policy TEXT,
  manuscript_structure TEXT, title_format_recommendation TEXT,
  keywords_count_min INTEGER, keywords_count_max INTEGER,
  mesh_keywords_recommended INTEGER, submission_url TEXT, source_url TEXT,
  notes TEXT, created_at TEXT, updated_at TEXT
);

CREATE TABLE project_registry (   -- 项目注册/状态快照（聚合缓存）
  slug TEXT PRIMARY KEY,
  db_path TEXT NOT NULL,          -- fact.db 绝对路径
  name TEXT, status TEXT,         -- active / archived
  summary TEXT, target_journal TEXT,
  last_activity_at TEXT,
  updated_at TEXT
);
```

- 索引坏了 → 不影响任何项目 fact.db（只丢聚合视图）
- journals 是全量真源（唯一一份）；项目库不复制

## 3. Plugin 工具集（`fact_*`）

原生 Hermes plugin（`plugin.yaml` + `register(ctx)`，放 `~/.hermes/profiles/q-hf/plugins/fact-infra/`）。

### 写操作（agent 会话内直接调）

| 工具 | 作用 | 关键参数 |
|------|------|----------|
| `fact_init` | 初始化项目 fact.db + 注册中央索引 | project_dir, slug, name |
| `fact_task_add` / `fact_task_done` | 任务进度事实 | project, title, status... |
| `fact_decision_add` | 记录决策+理由 | project, decision_key, title, summary, rationale |
| `fact_decision_resolve` | 决策状态变更 | project, decision_key, status |
| `fact_issue_open` / `fact_issue_resolve` | 问题（审稿意见等） | project, issue_key, title, severity, hypothesis |
| `fact_exp_log` | 实验记录闭环 | project, name, issue_key, input_config, expected_result, actual_result, verdict |

### 查询/管理

| 工具 | 作用 |
|------|------|
| `fact_status` | 单项目总览（任务/决策/问题/实验 + 最近动态） |
| `fact_query` | 通用查询（可过滤表/字段） |
| `fact_index` | 中央总览：所有项目注册 + 状态快照 |
| `fact_journal_query` | 期刊画像查询（按名称/ISSN/IF 过滤） |
| `fact_archive` | 项目归档（标记 archived，移出活跃视图） |

### 设计约束
- **project 参数总是显式**（路径或 slug），不做隐含全局发现 → 保证隔离
- 写操作默认需要当前工作目录在项目内，否则要求显式 project 参数（防误写）
- 所有 handler 返回 JSON；错误结构化（`{"error": ...}`）

## 4. progress.md 定位（D3）

- **不做双写**：真相 = fact.db，progress.md 退役为历史文档
- 已有项目中的 progress.md/decisions.md：**一次性导入 fact.db 后**，新事实只写 fact.db
- 可选增强（后续）：`fact_status` 输出可直接作为"给人看的进度摘要"，不需要 progress.md

## 5. 与 kanban 的关系边界（D4）

| 层 | 管什么 | 工具 |
|----|--------|------|
| fact 事实层 | **事实记录**：决策/假设/实验/进度状态 | fact_*（本 plugin） |
| kanban 执行层 | **任务队列**：谁做、跑没跑完、重试 | kanban_*（内置） |

可选联动（不做默认）：kanban 完成任务时顺手 `fact_task_done` 标进度——由 agent 按需调用，不是机制耦合。

## 6. 与 OpenClaw fact.db 的差异

| 项 | OpenClaw | Hermes plugin |
|----|----------|---------------|
| 布局 | 全局单库 + project_slug | **项目独立** + 中央索引 |
| 双写 | 强制 markdown+DB 双触发 | **无**（fact 唯一真源） |
| message_delivery_logs | 有（微信推送） | 无（Hermes 无微信渠道） |
| config 表 | 有（27 行遗留，已废弃） | 无（memory 承担） |
| 工具入口 | fact.py CLI（shell） | **plugin 工具进会话** + 可选 CLI |
| journals | 全局库内 | **中央独立表** |

## 7. 实现状态（2026-08-26 更新）

### ✅ 已完成（v0.1.0）
- 代码：`~/.hermes/plugins/fact-infra/`（plugin.yaml + __init__.py 14 工具 + fact_store.py）
- 测试：数据层 4/4 + handler 链 13/13 通过；端到端会话调用 fact_index 验证通过
- 部署形态：源码放全局 `~/.hermes/plugins/fact-infra/`，q-hf profile 的 `plugins/` 下建 symlink（Hermes 用户插件发现 = `$HERMES_HOME/plugins`，profile 化；symlink 经 `__file__.resolve()` 解析回全局 → 中央库仍全局）
- 中央索引：`/home/hermeswebui/.hermes/fact-index.db`（parent 推导 = `plugins_dir.parents[1]`）
- 已 enable：`hermes plugins enable fact-infra`（config `plugins.enabled`）

### ⏳ 待办
- 试点项目：选 1 个项目 `fact_init` + 导入现有 decisions/progress（用户未定：aztc 或新项目）
- 工具集配置：`--toolsets fact` 有 "Unknown toolsets" 警告（不影响插件注入，工具已可用）；后续可研究注册 toolset 消除警告
- Claude Code 实现路线：挂起（morecode TLS 指纹问题，待解）

## 8. 实现计划

1. **骨架**：`~/.hermes/profiles/q-hf/plugins/fact-infra/`（plugin.yaml + register.py + fact_store.py）
2. **核心**：schema v1 + 各工具 handler + sqlite 封装（线程安全、migrate 钩子）
3. **试点**：选 1 个项目（建议 `aztc-carbpolym-revision` 或新项目）`fact_init` + 把现有 decisions.md/progress.md **一次性导入**
4. **验证**：agent 会话内调用 fact_status / fact_decision_add / fact_exp_log 全链路
5. **可选**：OpenClaw fact.db 数据迁移（72 decisions / 29 issues 等——按项目 slug 对号入座）