# fact-infra v2 产品方案（草案 v0.9，2026-08-30）

> 状态：待评审（review bot + Q）。定稿后进入技术方案 → 迭代生成（迭代-测试闭环）→ 验证。

## 0. 定位声明

**fact-infra 是 Hermes 的事实储存库（source of truth），管两层事：**

1. **project 库管理**：`/workspace/projects/` 下所有项目的注册、分类、状态机（active → archived）、路径健康。
2. **单项目全流程 + 进度追踪**：以 Q 固定模块流（建档 → git → 产品设计 → 技术方案 → 迭代生成（迭代-测试闭环）→ 验证）为脊柱，记录"项目现在在哪一步、目标完成到什么位置"。

**分层边界（不重复造轮子）：**

| 层 | 载体 | 管什么 | 特征 |
|---|---|---|---|
| 执行层 | Hermes kanban | 任务怎么干（战术） | 易变、按周 |
| **事实层（本插件）** | **fact.db + registry** | **项目在哪、干成了什么（战略）** | **稳定、按项目生命周期** |
| 叙事层 | progress.md | 给人看的时间线叙事 | 事实层的文档化投影，两者同步写 |

## 1. 现状事实（2026-08-30 盘点，代码级核对）

Plugin：939 行（`__init__.py` 510 + `fact_store.py` 429），14 工具，项目内 4 表（tasks/decisions/issues/experiments）+ 中央库（project_registry/journals）。git 2 commits（v0.1.0 基线 + Claude Code 完善批）。

实测问题清单（每条都有证据）：

| # | 问题 | 证据 |
|---|---|---|
| P1 | registry 路径失联 | `multiparticle-sim` 指向 `magnetic-coil-control/multiparticle-sim/fact.db`，实际已迁 `magnetic-coil-sim/multiparticle/`（8-29 三线拆分遗留），registry 没人修 |
| P2 | 注册不强制 | 今天归档的 sheng-ziran、sz-mianshang-nanomotor 都不在 registry；registry 仅 4 条，实库 4 个 fact.db 对不上 |
| P3 | 无目标层 | 4 张表全是事件型记录，答不了"项目整体逻辑 + 当前位置"。coil-control 把 Q 六模块流程塞在一条 decision 里（COIL-FLOW），流程不是一等公民 |
| P4 | 无分类 | 16 个现役项目（ar-review、nsfc-egfr、coil 三线…）无类型标签，fact_index 平铺 |
| P5 | 归档不走 fact | 8-30 手动 mv 归档 2 项目，registry 无 archived_at，归档侧 7 个项目 0 个有 fact.db |
| P6 | 时效性缺口 | last_activity_at 只在 fact 工具被调用时刷新；会话干了活但没用 fact 工具 → 状态 stale |
| P7 | 双记录漂移 | progress.md 与 fact.db 无同步机制；coil-control progress.md 已到"模块④完成"，fact.db 里无对应 task/progress 记录 |

## 2. 产品设计

### 2.1 核心概念模型：三层

```
L0 项目库层  registry     —— 有哪些项目、什么类型、什么状态、路径健在吗
L1 流程层    phase+goals  —— 项目在六模块流程的哪一步、目标拆解完成度
L2 事实层    4 表 + progress —— 决策/问题/实验/任务/进展的逐条事实
```

**Phase（流程位置）设计：**

- phase 是**受控枚举**，按项目类型给模板，不是自由文本：

| project_type | phase 模板 |
|---|---|
| engineering（coil 类） | 建档 → git → 产品设计 → 技术方案 → 编码自测 → 验证 |
| paper / review | 选题 → 检索 → 大纲 → 初稿 → 投稿 → 修回 → 发表 |
| revision | 意见分析 → 补实验 → 写作 → 提交 |
| grant（nsfc/省自然） | 方向确定 → 撰写 → 提交 |
| patent / clinical / infra | 建档 → 方案 → 执行 → 验证（通用四段） |

- `meta.current_phase` 单指针：一个项目同一时刻只有一个当前位置；phase 变更走 `fact_phase_set`，自动记一条 progress。
- **Goals 挂在 phase 下**（两层封顶：goal → subgoal）：每个 goal 必须有 `done_criteria`（完成判据），可关联 tasks/issues/experiments（`goal_id` 可空外键，存量不回填）。
- coil-control 的 COIL-FLOW 决策自然升级：流程从"一条决策"变成 phase 枚举 + 每模块一个 goal。

**设计取舍**：phase 单指针（非并行多 phase）——工程和写作项目实践中就是串行推进的，多指针是伪需求；goal 判据强制写——没有判据的 goal 就是愿望，不是可验证事实。

### 2.2 新增数据模型（v0.2.0）

```sql
-- 项目库（新增）
goals(id, title, done_criteria, status[active|done|abandoned],
      parent_goal_id NULL, phase, position, created_at, completed_at)
progress(id, goal_id NULL, phase, text, refs JSON, created_at)
-- registry（加列）
ALTER project_registry ADD category, phase, archived_at
-- 既有表（加可空列，存量不动）
ALTER tasks/issues/experiments ADD goal_id NULL
```

### 2.3 工具面变化

| 工具 | 变化 |
|---|---|
| `fact_goal_add` / `fact_goal_update` | 新增。update 标 done 时自动追加一条 progress（联动防漏记） |
| `fact_phase_set` | 新增。设置 current_phase，自动记 progress |
| `fact_note_add` | 新增。写 progress 日志（"走到哪了"，与 decision 的"为什么这么定"区分） |
| `fact_rebind` | 新增。修 registry 路径失联（P1 治本工具） |
| `fact_init` | 改造。问 project_type → 写 phase 模板 + goals 骨架 + 注册 registry（P2：建档即注册） |
| `fact_status` | 改造。输出加"当前位置"段：current_phase + 各 goal 完成度 + 最近 3 条 progress。一段话回答"在哪、到什么位置" |
| `fact_archive` | 改造 v2。自检（goals 未闭环清单、open issues 去向）→ 拦截或通过 → registry 标 archived + archived_at。目录 mv 仍由 agent 人工执行（保持逐项确认） |
| `fact_index` | 改造。按 category/status 过滤 + 每行 os.path.exists 健康检查，失联标 stale 并提示 fact_rebind |

### 2.4 适时更新机制（P6/P7 治理）

时机卡在三个"天然节点"，不做 daemon/实时监控（runtime 无钩子，且该路线已被否）：

1. **写入时**：goal 完成、phase 切换自动落 progress（联动）。
2. **会话收尾**：skill 约定——项目会话结束前 `fact_note_add` 一条当日进展（写进 adai-orchestrator / research-project-resume）。
3. **会话恢复**：resume skill 补一步——拉 fact_status，发现 last_activity 超 14 天或 goals 全 open 但项目目录有新改动 → 提示补记。

progress.md 与 fact.db 漂移的治理：resume 检查时对比两者时间戳，不一致提示同步。约定式而非强制式（可接受残余风险，明确记入风险表）。

### 2.5 明确不做

- kanban 重复的任务执行视图；跨项目 dashboard（fact_index 过滤够用）
- 自动归档（mv 目录人工确认）；三级以上目标树
- 实时监控 / daemon（无钩子 + 已否 watchdog 路线）
- progress.md 废除（人读叙事有独立价值，做同步不做替代）

## 3. 迭代计划（三个里程碑，每个带测试闭环）

| 里程碑 | 内容 | 验证 |
|---|---|---|
| **M1 治本修复**（~半天） | fact_rebind + fact_index 健康检查 + 修 multiparticle-sim 失联 + 补注册缺失项目 | pytest 隔离库测试（FACT_INDEX_DB override，现有模式）+ 实库 registry 对账 4/4 健在 |
| **M2 目标层**（~1 天） | goals/progress 表 + phase 枚举 + goal/phase/note 工具 + fact_status 改造 + 存量回填脚本 | 单元测试 + 4 个现役 fact.db 空跑迁移 + coil-control 实库回填演练（预览 diff → 确认 → 执行） |
| **M3 归档与时效**（~半天） | fact_archive v2 自检拦截 + init 改造 + resume skill 补步骤 + skill 文档更新 | 归档自检用 mianshang（已 done，应通过）+ sheng-ziran（abandoned，应通过）+ 造一个 open issue 项目（应拦截） |

版本 0.1.0 → 0.2.0；每里程碑一个 git commit，M3 后推 GitHub（Aris-qin/hermes-fact-infra）。

## 4. 存量数据迁移

回填脚本（scripts/backfill_registry.py）：扫 `/workspace/projects/*/fact.db` + progress.md → 输出预览（建议 category / goals 骨架 / phase 推断）→ Q 逐项确认 → 执行。**脚本只做预览和执行，判断由 Q 完成**（符合"逐项确认再迁"偏好）。

- coil-control：COIL-FLOW/COIL-PRODUCT-01/COIL-TECH-01~04 决策保留，另建 goals（模块①~④ done，⑤⑥ active）
- coil-sim：7 tasks 挂到对应 goal（路线 H/A done；C1/COMSOL blocked 归 Phase"迭代生成"）
- aztc/liposome-sci：aztc 4 决策 + 2 实验挂 revision 流程 goal；liposome-sci 空壳按 paper 流程建档

## 5. 风险与开放问题

| 风险/问题 | 现判 | 待 Q 定 |
|---|---|---|
| 回填自动化程度 | 脚本预览 + 人工确认，不用 LLM 自动判断 | 确认 |
| progress.md 漂移残余风险 | resume 检查缓解，约定式非强制 | 接受与否 |
| 多入口并发写 fact.db | SQLite WAL 已开，实际单写者为主，风险低 | 知悉即可 |
| phase 枚举是否够表达 | 先四套模板上线，不够再加 | 用中观察 |
