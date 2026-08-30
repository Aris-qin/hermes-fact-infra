# hermes-fact-infra

科研项目管理的事实真相源（Fact Layer）插件，for [Hermes Agent](https://github.com/NousResearch/hermes-agent)。

每个科研项目一个 SQLite 事实库，记录 **tasks / decisions / issues / experiments** 的业务事实；外加一个跨项目共享的 **journals 期刊画像库**。设计灵感来自 OpenClaw 的 fact.db，但重新设计以适配 Hermes 的 profile/plugin 架构。

> **与 kanban 的关系（不同层级，不冲突）**：kanban 是任务追踪层（队列、执行、重试、跨 profile 派发）；fact-infra 是事实真相源层（决策为什么这么定、实验什么条件什么结果、问题怎么解决）。跑没跑完归 kanban，记录是什么归 fact。

## 特性

- **14 个 `fact_*` 工具**：agent 会话内直接调用，无需命令行
- **项目级隔离**：每个项目一个 `fact.db`，prompt injection / 误读天然隔离（读别的项目必须显式传路径）
- **中央索引**：journals（期刊画像，跨项目共享）+ project_registry（项目注册/状态快照），放全局 Hermes home
- **唯一真源**：不做 markdown 双写，fact.db 说了算
- **schema 演进**：`schema_version` + 打开时自动 migrate（含存量库补列、去重建索引）
- **健壮性**：WAL 并发写、表名白名单防注入、路径解析多级回退

## 架构

```
┌─ 中央（全局 ~/.hermes/fact-index.db）──────────────┐
│  journals（期刊画像，跨项目共享）                   │
│  project_registry（slug→db_path→状态快照）          │
└──────────────────────────────────────────────────┘
        ▲ 只读聚合（坏了不影响业务数据）
        │
┌─ 每个科研项目（如 /workspace/projects/<slug>/）─────┐
│  fact.db  ← 项目唯一事实真源                        │
│    ├─ meta        （schema_version, slug）          │
│    ├─ tasks       （任务进度事实）                  │
│    ├─ decisions   （决策+理由）                     │
│    ├─ issues      （问题+假设+绕行方案）            │
│    └─ experiments （input→expected→actual→verdict）│
└──────────────────────────────────────────────────┘
```

## 安装

```bash
# 1. 把插件放到全局（所有 profile 共享）
mkdir -p ~/.hermes/plugins/fact-infra
cp -r plugin/* ~/.hermes/plugins/fact-infra/

# 2. 当前 profile 使用（Hermes 插件发现是 profile 化的）
mkdir -p ~/.hermes/profiles/<your-profile>/plugins
ln -sfn ~/.hermes/plugins/fact-infra ~/.hermes/profiles/<your-profile>/plugins/fact-infra

# 3. 启用
hermes plugins enable fact-infra
```

## 工具

| 工具 | 作用 | 关键参数 |
|------|------|----------|
| `fact_init` | 初始化项目 fact.db + 注册中央索引 | project_dir, slug |
| `fact_status` | 项目事实总览（计数 + 最近动态） | project |
| `fact_query` | 通用查询（tasks/decisions/issues/experiments/meta） | project, table |
| `fact_index` | 中央索引总览（所有项目 + journals） | — |
| `fact_archive` | 项目标记 archived | project |
| `fact_task_add` / `fact_task_update` | 任务进度事实 | project, title / task_id, status |
| `fact_decision_add` / `fact_decision_resolve` | 决策 + 理由（科研关键） | project, title, rationale |
| `fact_issue_open` / `fact_issue_resolve` | 问题（审稿意见等） | project, title, severity |
| `fact_exp_log` | 实验记录（input→expected→actual→verdict） | project, name, verdict |
| `fact_journal_query` / `fact_journal_upsert` | 期刊画像（中央共享） | name / 过滤 |

`project` 参数接受 **slug（中央注册的）或项目目录路径**；写操作后自动更新中央索引的活动时间。

## 使用示例

```text
用户: 把审稿人 R2-1 的意见记一下
Agent: fact_issue_open(project="lipo-degradation", issue_key="R2-1",
       title="相对单组分体系的优势证据不足", severity="high",
       hypothesis="dual-network 的理化性能优于任一单网络")
       → 已记录

用户: 查一下我们现在所有项目的状态
Agent: fact_index()
```

## 开发

```bash
cd plugin && python3 -m unittest discover tests -v   # 14 个测试
```

测试隔离真实数据：`FACT_INDEX_DB` 环境变量可覆盖中央库路径。

## 设计

架构与数据模型要点见本文档；完整决策记录与实现状态由项目维护者自行维护。

## License

MIT License — 见 [LICENSE](./LICENSE)。