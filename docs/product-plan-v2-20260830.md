# fact-infra v2 产品方案（v1.0 定稿，2026-08-30）

> 状态：**产品方案定稿**。评审记录见同目录 review-bot-20260830.md；下接技术方案 → 迭代生成（迭代-测试闭环）→ 验证。
> 本版已整合 review bot 评审 C1-C9 全部修订（决策记录：fact-infra-plugin/fact.db DECISION #1）。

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

**代码部署关系（评审 B2 修订新增）**：开发仓库在 `/workspace/projects/fact-infra-plugin/`（git 管理）；安装副本在 `~/.hermes/plugins/fact-infra/`。开发在仓库进行，每个里程碑结束后同步到安装副本并重启会话/插件生效；副本无 .git，以仓库为唯一源。两者当前内容一致（commit 5f2d07e）。

## 1. 现状事实（2026-08-30 盘点，代码级核对 + review bot 复核）

Plugin：939 行（`__init__.py` 510 + `fact_store.py` 429），14 工具，项目内 4 表（tasks/decisions/issues/experiments）+ 中央库（project_registry/journals）。开发仓库 2 commits（v0.1.0 基线 + Claude Code 完善批）；安装副本非 git 管理。

实测问题清单（每条有证据；★ = 评审后新增/修正的条目）：

| # | 问题 | 证据 |
|---|---|---|
| P1 | registry 路径失联 | `multiparticle-sim` 指向 `magnetic-coil-control/multiparticle-sim/fact.db`，实际已迁 `magnetic-coil-sim/multiparticle/`（8-29 三线拆分遗留），registry 没人修 |
| P2 | 注册不强制 | 今天归档的 sheng-ziran、sz-mianshang-nanomotor 都不在 registry；registry 4 条 vs 实库 5 个 fact.db（★含 1 个 0 字节僵尸库，见 P8）对不上 |
| P3 | 无目标层 | 4 张表全是事件型记录，答不了"项目整体逻辑 + 当前位置"。coil-control 把 Q 六模块流程塞在一条 decision 里（COIL-FLOW，decisions 表逐字核实） |
| P4 | 无分类 | ★顶层 20 个项目目录（评审实测，草案原写 16 口径不明）无类型标签，fact_index 平铺 |
| P5 | 归档不走 fact | 8-30 手动 mv 归档 2 项目，registry 无 archived_at；★归档侧两个区并存（`_archive/` 8+ 分组目录，`已完成归档/` 10 目录），全部 0 个 fact.db；★`nsfc-egfr` 顶层与归档区双份存在 |
| P6 | 时效性缺口 | last_activity_at 只在写型 fact 工具调用时刷新（7 个 touch_activity 点，评审逐一核实；只读工具不刷），会话干了活但没用 fact 工具 → 状态 stale |
| P7 | 双记录漂移 | coil-control progress.md 已记"模块④完成"，fact.db 无对应 task/progress 记录（评审实核） |
| ★P8 | resolve 兜底造僵尸库 | `resolve_project_db` 第 3 兜底（fact_store.py:313-315）目录存在即返回 `<dir>/fact.db` 不检查存在性，`_get_conn` connect 即建 0 字节空库，后续查询报错被吞 → **静默返回全 0 假结果**。现行证据：0 字节 `magnetic-coil-sim/fact.db`（19:37）+ 插件目录 `fact_index.db`（20:58）、`project_registry.db`（18:32）两个游离库 |
| ★P9 | 迁移触发点缺失 | `schema_version` 只写不读（:226-227 写入，全库无读取）；`init_project_db` 唯一入口是 `fact_init` → 存量库拿不到新表，v2 上线后第一次对存量库 `fact_goal_add` 即 `no such table: goals` |
| ★P10 | 再激活路径缺失 | `ensure_project` upsert（:276-282）不动 status → 归档项目重新 fact_init 后库复活但 registry 仍 archived，永久不一致 |

## 1.5 评审结论与分歧（存档）

Review bot（volcengine-agent/glm-5-3-flash，session 20260830_220351_8fc41f）评审草案 v0.9：10 条 B 类问题，**9 条成立已全部采纳**（C1-C9）；1 条口径分歧——

- **B2-git**：评审称"插件目录根本没有 .git"。核实：**安装副本** `~/.hermes/plugins/fact-infra/` 确实无 .git（评审查的是这里），但**开发仓库** `/workspace/projects/fact-infra-plugin/` 有 .git 且 2 commits。两者都属实 → 结论：评审的 B2-git 部分推翻，但暴露出部署关系未成文，已补入 §0。

其余修正（评审对，草案错）：实库 5 个非 4（含僵尸）；顶层 20 目录非 16；归档区两个非一个；nsfc-egfr 双份。

## 2. 产品设计

### 2.1 核心概念模型：三层

```
L0 项目库层  registry     —— 有哪些项目、什么类型、什么状态、路径健在吗
L1 流程层    phase+goals  —— 项目在六模块流程的哪一步、目标拆解完成度
L2 事实层    4 表 + events —— 决策/问题/实验/任务/进展的逐条事实
```

**Phase（流程位置）设计：**

- **单一真源（评审 C1 修订）：`meta.current_phase` 是 phase 的唯一真源**。registry 不存 phase（fact_index 列表页反正要逐库做 exists 健康检查，顺手读 meta）；goals.phase 列保留但**定义为"归属记录"（goal 属于哪个阶段的产物），不是"当前指针"**。`fact_phase_set` 只写 meta.current_phase；`fact_status` 只读 meta.current_phase。明文规则：两者不一致时以 meta 为准。
- phase 是**受控枚举**，按项目类型给模板（枚举值统一用本节 §0 的模块命名，评审指出的"迭代生成 vs 编码自测"措辞已统一）：

| project_type | phase 模板（评审 C4 修订后） |
|---|---|
| engineering（coil 类） | 建档 → git → 产品设计 → 技术方案 → 迭代生成 → 验证 |
| paper | 选题 → 检索 → 大纲 → 初稿 → 投稿 → 修回 → 发表 |
| review | 选题 → 检索 → 综合大纲 → 撰写 → 定稿（letter/短文类走 paper 模板裁剪） |
| revision | 意见分析 → 补实验 → 写作 → 提交 |
| grant | 方向确定 → 本子撰写 → 形式审查 → 函评 → 会评 → 提交 |
| patent | 交底 → 撰写 → 提交 → 答复 |
| clinical / infra | 建档 → 方案 → 迭代生成 → 验证（通用四段；clinical 类具体归属在 M2 回填时由 Q 逐个定） |

- `fact_phase_set` 切换 phase 时自动记一条 events。
- **Goals 挂在 phase 下**（两层封顶：goal → subgoal）：每个 goal 必须有 `done_criteria`，**建议格式约束为三类可验证形态之一（评审 C8）：产物路径存在 / 测试通过 / 外部事件返回（如审稿意见到手）**。可关联 tasks/issues/experiments（`goal_id` 可空外键，存量不回填）。
- **goal 闭环规则（评审 C8）**：`fact_goal_update` 标 done 时列出挂接的未收尾 tasks/issues，要求 Q 明确选择"随 goal 关闭 / 保持 open 改挂其他 goal"，不允许静默半吊子。
- coil-control 的 COIL-FLOW 决策自然升级：流程从"一条决策"变成 phase 枚举 + 每模块一个 goal。

**设计取舍**：phase 单指针（非并行多 phase）——评审确认 aztc 在修回、coil 在编码，每个项目同一时刻确实只有一个当前位置；goal 判据强制写——没有判据的 goal 就是愿望。

### 2.2 新增数据模型（v0.2.0）

```sql
-- 项目库（新增）
goals(id, title, done_criteria, status[active|done|abandoned],
      parent_goal_id NULL, phase, position, created_at, completed_at)
events(id, goal_id NULL, phase, text, refs JSON, created_at)   -- 评审 C9：progress 改名 events
-- registry（加列）
ALTER project_registry ADD category, archived_at   -- 评审 C1：不再加 phase 列
-- 既有表（加可空列，存量不动）
ALTER tasks/issues/experiments ADD goal_id NULL
```

### 2.3 工具面变化

| 工具 | 变化 |
|---|---|
| `fact_goal_add` / `fact_goal_update` | 新增。update 标 done 时自动记 events + 执行闭环检查（列出挂接未收尾项让 Q 决断） |
| `fact_phase_set` | 新增。只写 meta.current_phase（唯一真源），自动记 events |
| `fact_note_add` | 新增。写 events 日志（"走到哪了"，与 decision 的"为什么这么定"区分） |
| `fact_rebind` | 新增。修 registry 路径失联；**顺手扩为状态修复工具（评审 C6）**：db 存在但 registry=archived 时提示 Q 确认后恢复 active（堵 P10） |
| `fact_init` | 改造。问 project_type → 写 phase 模板 + goals 骨架 + 注册 registry（P2：建档即注册） |
| `fact_status` | 改造。输出加"当前位置"段：meta.current_phase + 各 goal 完成度 + 最近 3 条 events |
| `fact_archive` | 改造 v2。自检（goals 未闭环清单、open issues 去向）→ 拦截或通过 → registry 标 archived + archived_at。目录 mv 仍由 agent 人工执行 |
| `fact_index` | 改造。按 category/status 过滤 + 每行 os.path.exists 健康检查，失联标 stale 并提示 fact_rebind |
| ★统一迁移入口（评审 C3） | `resolve_project_db` 命中后统一跑版本化 `_migrate_v2`：读 meta.schema_version，按版本阶梯执行 ALTER/CREATE，写回版本号。不再依赖 fact_init 触发——这是存量库拿到新表的唯一机制 |

### 2.4 适时更新机制（P6/P7 治理，评审 C7 修订：三节点 → 四节点）

1. **写入时**：goal 完成、phase 切换自动落 events（联动；touch_activity 已有 7 个调用点覆盖所有写型工具，基础设施现成）。
2. **会话收尾**：skill 约定——项目会话结束前 `fact_note_add` 一条当日进展（写进 adai-orchestrator / research-project-resume）。**风险明文化（评审 C7）：本节点与 P6 同源，agent 忘了收尾则失效，stale 无上界，恢复依赖节点 3/4**。
3. **会话恢复**：resume skill 补一步——拉 fact_status；**progress.md mtime 升格为正式信号（评审 C7 第四节点并入此处）：fact.db 最新写入 < progress.md mtime 即提示补记**。
4. **goals 全 open 但目录有近期改动** → 提示补记/补建 goal。

events.md 与 fact.db 漂移治理：resume 检查时对比时间戳，不一致提示同步。约定式而非强制式，残余风险已明文化。

### 2.5 明确不做

- kanban 重复的任务执行视图；跨项目 dashboard（fact_index 过滤够用）
- 自动归档（mv 目录人工确认）；三级以上目标树
- 实时监控 / daemon（无钩子 + 已否 watchdog 路线）
- progress.md 废除（人读叙事有独立价值，做同步不做替代）

## 3. 迭代计划（三个里程碑，每个带测试闭环）

| 里程碑 | 内容 | 验收 |
|---|---|---|
| **M1 治本修复 + 建仓部署**（~半天） | ① **git 仓库核对（评审 C5）**：仓库已存在（2 commits），补 git status 确认 clean、远端待配（M3 后推）② fact_rebind + fact_index 健康检查 ③ **resolve 兜底修复（评审 C2）**：删除第 3 兜底或改为"目录存在**且** fact.db 存在才返回，否则 None+报错"；`_get_conn` 写路径加存在校验 ④ 清理 3 个 0 字节僵尸库 ⑤ 修 multiparticle-sim 失联 + 补注册缺失项目（**口径：顶层 20 目录 − fact-infra-plugin（infra 自身）= 19 个候选，M1 盘点时逐个过**） | pytest 隔离库测试（FACT_INDEX_DB override）+ registry↔实库 1:1 对账（**含僵尸处置记录**，非"4/4 健在"）+ 对不存在的目录跑 fact_status 应报错而非静默建库 |
| **M2 目标层 + 迁移入口**（评审 C9：估时改 **1.5 天**） | goals/events 表 + phase 枚举模板（按 C4 修订后的 7 类型）+ goal/phase/note 工具（含闭环检查）+ fact_status 改造 + **统一迁移入口 _migrate_v2（评审 C3）** + 存量回填脚本 + plugin.yaml 升 0.2.0 | 单元测试 + 5 个现存 fact.db（含僵尸处置后）空跑迁移 + coil-control 实库回填演练（预览 diff → Q 确认 → 执行） |
| **M3 归档与时效**（评审 C9：前置 git 后半天可保） | fact_archive v2 自检拦截 + init 改造 + fact_rebind 再激活扩展 + resume skill 补步骤 + skill 文档更新 + 部署同步（仓库 → 安装副本） | 归档自检用 mianshang（done 应通过）+ sheng-ziran（abandoned 应通过）+ 造 open issue 项目（应拦截）+ 再激活演练（P10 场景） |

版本 0.1.0 → 0.2.0；每里程碑一个 git commit；M3 后推 GitHub（Aris-qin/hermes-fact-infra，PAT 走 q-hf config mcp_servers.github）。

## 4. 存量数据迁移

回填脚本（scripts/backfill_registry.py）：扫 `/workspace/projects/*/fact.db` + progress.md → 输出预览（建议 category / goals 骨架 / phase 推断）→ Q 逐项确认 → 执行。**脚本只做预览和执行，判断由 Q 完成**（符合"逐项确认再迁"偏好）。

- coil-control：COIL-FLOW/COIL-PRODUCT-01/COIL-TECH-01~04 决策保留，另建 goals（模块①~④ done，⑤⑥ active）
- coil-sim：7 tasks 挂到对应 goal（路线 H/A done；C1/COMSOL blocked 归"迭代生成"）
- aztc/liposome-sci：aztc 4 决策 + 2 实验挂 revision 流程 goal；liposome-sci 空壳按 paper 流程建档
- ★四个中文临床项目（前庭神经炎/投稿AR预测模型/过敏原检测/鼻气道自动重建）：类型归属 M2 回填时由 Q 逐个定（评审 C4）

## 5. 风险与开放问题

| 风险/问题 | 现判 | 待 Q 定 |
|---|---|---|
| 回填自动化程度 | 脚本预览 + 人工确认，不用 LLM 自动判断 | 确认 |
| progress.md 漂移残余风险 | ★失效模式下 stale 无上界，恢复依赖 resume 提示 + 人工补记（评审 C7 明文化） | 接受与否 |
| 多入口并发写 fact.db | SQLite WAL 已开（fact_store.py:178 实核），实际单写者为主，风险低 | 知悉即可 |
| phase 枚举是否够表达 | C4 修订后 7 类型上线，不够再加 | 用中观察 |
