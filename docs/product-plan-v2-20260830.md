# fact-infra v2 产品方案（v1.2，2026-08-31 敲定轮）

> 状态：**产品方案 v1.2 定稿（2026-08-31 敲定，全部待定项清零）**。评审记录见同目录 review-bot-20260830.md；技术方案见 tech-plan-v2-20260831.md（同步定稿）。
> **v1.2 变更**（对齐技术方案实测修正 R1-R4 + Q 拍板）：① 归档根定为 `已完成归档/` 唯一根（§5）；② stale 阈值定 14d（§2.4）；③ 迁移版本真源改 `PRAGMA user_version`（§2.3，技术决策 D1）；④ P2 数字复核：registry 5 行（aztc 已注册）、实库 6 个 = 5 真实 + 1 僵尸（R1）；⑤ 并发风险澄清：`connect(timeout=30)` 即 busy_timeout=30s，写锁等待保护已存在（R3）。
> v1.0 整合首轮评审 C1-C9；**v1.1 增量整合 8 份独立评审**（重复派发两批：21:39-22:01 批全败于后台 shell 无 PATH，22:02 批 8 份全部成功，M0 已执行），关键收敛见 §1.6。
> 本版决策记录：fact-infra-plugin/fact.db DECISION #1（采纳 C1-C9）+ DECISION #2（8 评审收敛）。

## 0. 定位声明

**fact-infra 是 Hermes 的事实储存库（source of truth），管两层事：**

1. **project 库管理**：`/workspace/projects/` 下所有项目的注册、分类、状态机（active → archived）、路径健康。
2. **单项目全流程 + 进度追踪**：以 Q 固定模块流（建档 → git → 产品设计 → 技术方案 → 迭代生成（迭代-测试闭环）→ 验证）为脊柱，记录"项目现在在哪一步、目标完成到什么位置"。

**分层边界（不重复造轮子）：**

| 层 | 载体 | 管什么 | 特征 |
|---|---|---|---|
| 执行层 | 会话与任务执行（agent 会话内执行、WebUI 任务面板） | 任务怎么干（战术） | 易变、按周 |
| **事实层（本插件）** | **fact.db + registry** | **项目在哪、干成了什么（战略）** | **稳定、按项目生命周期** |
| 叙事层 | progress.md | 给人看的时间线叙事 | 事实层的文档化投影，两者同步写 |

**代码部署关系（评审 B2 修订新增）**：开发仓库在 `/workspace/projects/fact-infra-plugin/`（git 管理）；安装副本在 `~/.hermes/plugins/fact-infra/`。开发在仓库进行，每个里程碑结束后同步到安装副本并重启会话/插件生效；副本无 .git，以仓库为唯一源。两者当前内容一致（commit 5f2d07e）。

## 1. 现状事实（2026-08-30 盘点，代码级核对 + review bot 复核）

Plugin：939 行（`__init__.py` 510 + `fact_store.py` 429），14 工具，项目内 4 表（tasks/decisions/issues/experiments）+ 中央库（project_registry/journals）。开发仓库 2 commits（v0.1.0 基线 + Claude Code 完善批）；安装副本非 git 管理。

实测问题清单（每条有证据；★ = 评审后新增/修正的条目）：

| # | 问题 | 证据 |
|---|---|---|
| P1 | registry 路径失联 | `multiparticle-sim` 指向 `magnetic-coil-control/multiparticle-sim/fact.db`，实际已迁 `magnetic-coil-sim/multiparticle/`（8-29 三线拆分遗留），registry 没人修 |
| P2 | 注册不强制 | 今天归档的 sheng-ziran、sz-mianshang-nanomotor 都不在 registry；registry 4 条 vs 实库 5 个 fact.db（★含 1 个 0 字节僵尸库，见 P8）对不上。★8-31 复核（R1）：registry 现 5 行（aztc-carbpolym-revision 已注册）、实库 6 个（5 真实 + 1 僵尸）；sheng-ziran / sz-mianshang-nanomotor 仍未注册——P2 本身成立 |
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

## 1.6 八评审收敛记录（v1.1 增量，2026-08-30 深夜）

同日该草案被重复派发两批（21:39-22:04，操作失误，同一 prompt 泛化变体）：21:39-22:01 批全部失败（后台 shell 无 PATH，`hermes: command not found`），22:02 批 8 个全部成功——**8 份独立评审，全部逐条消化**。下表共识度计数（x/7）为撰写时已读 7 份的快照；第 8 份（cb1e30，220300）送达未改变任何采纳结论，其独有增量见补遗⑦（glob 递归/回填 done 警告/否决落档/迁移备份/init 措辞）。**架构层零翻案**：三层模型、phase 单一真源、done_criteria 强制、不做 daemon、M1→M3 依赖顺序在全部 7 份中成立。增量共识（已全部采纳）：

| # | 收敛意见 | 出处（共识度） | 处置 |
|---|---|---|---|
| K1 | **fact_query 白名单遗漏**：status_of 与 fact_query 两处硬编码 4 表，v2 加 goals/events 必须同步扩，且 goal 缺明细查询工具 | 2/7 独立指出 | §2.3 加 fact_query 改造行 |
| K2 | **术语漂移**：§2.1 project_type vs §2.2 category 同概念两名 | 3/7 | 定：概念名 project_type，列名 category |
| K3 | **phase 软约束**：模板外 phase 应警告放行（多轮修回如 aztc 二审会被硬枚举卡死，agent 会开始塞自由文本，枚举名存实亡） | 2/7 独立指出 | §2.1 采纳，phase_set 不做顺序校验 |
| K4 | **外键形式化**：SQLite foreign_keys 默认 OFF，goal_id"外键"实为弱关联 | 1/7 | §2.2 注明应用层维护 |
| K5 | **M3 skill 交付归属**：research-project-resume 改的是 q-hf profile 的 skill（351 行，实测 0 处提及 fact_status），插件 repo 管不到，交付物须写明 | 2/7 | §3 M3 明确 |
| K6 | **补注册挪 M2**：M1 只做治本（rebind/健康检查/僵尸清理），注册回填与 goals 骨架同批做，避免 M1 验收数字反复变动 | 3/7 独立指出 | §3 采纳 |
| K7 | **done_criteria 分层强制**：新建走工具层必填（_need 模式），回填豁免（Q 预览确认时补写） | 3/7 | §2.1 采纳 |
| K8 | **staleness 前移**：不把宝押在 resume skill 触发上——fact_status 读取路径自带 stale 提示（last_activity 年龄 + goals 全 open），任何会话调一次 fact 工具就看到 | 2/7 | §2.3 fact_status 行采纳 |
| K9 | **归档顺序约定**：先 fact_archive 自检、后 mv 目录（20 个归档目录 0 库，mv 完才发现没记录就晚了）；归档后 db_path 复用 rebind 更新 | 2/7 | §2.3 fact_archive 行采纳 |
| K10 | **COIL-FLOW 处置**：升级为 goals 后原 decision 标 superseded 而非留 active | 1/7 | §4 采纳 |
| K11 | **中文目录项目**：4 个中文目录（前庭神经炎等）无 git 无 fact.db，v2 明确排除在注册范围外（slug 规范另议） | 2/7 | §4 采纳 |
| K12 | **M0 仓库卫生**：fact.db 被 commit 进 git 是真事故；安装目录 2 个游离 0 字节库待清 | 2/7 独立发现 | **已执行**（commit 175b337：.gitignore + fact.db 移出跟踪；2 个游离库已删） |
| K13 | phase_set 软守卫（切 phase 时列出未闭环 goals + confirm 字段）；**goals nudge**（写入工具回包在 48h 无 progress 且有 active goals 时附一行提醒） | 各 1/7 | §2.3 采纳（软守卫进 fact_phase_set；nudge 列为 M3 可选项） |
| K14 | **模板快照进 meta**：init 时把该类型 phase 序列存项目库，改模板不影响存量 | 1/7 | 采纳，写进 §2.2 events 段说明 |

未采纳（记录在案）：a2f74daa 份建议 phase_set"不校验顺序"与 cdf902 份"confirm 软守卫"同时采纳不冲突（跳转自由 + 切换前知情）；230d595/cb1e30 份建议砍 grant/revision/patent 模板到两套——不采纳（模板只是静态常量，零维护成本，上线后按实际项目逐个启用）；**348e6b 建议把 touch_activity 挂到 fact_status/fact_query（只读工具）——拒绝：K8 设计的前提就是只读工具不刷 last_activity，否则 staleness 检测永远读不到"落后"状态，自相矛盾**。**已拍板（Q 2026-08-31，定案）：d66cb3 建议 done_criteria 用 schema 级 NOT NULL（创建时必填）；与 K7 多数共识（工具层 _need 必填 + 回填豁免，3/7）冲突——维持 K7：NOT NULL 会逼"先占位后补判据"的人当场编判据，工具层必填既强制又留活路**。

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

- **Phase 软约束（评审 K3）**：`fact_phase_set` 允许跳转到模板外 phase——警告但放行，自动记 events。**不做顺序状态机**：多轮修回（aztc 二审）、方案回退都是真实流程，硬枚举会把 agent 逼回自由文本老路。轮次用 events 记"第二轮修回"即可。
- `fact_phase_set` 切换时自动记 events + **软守卫（K13）**：当前 phase 有未闭环 goals 时，回包列出清单并要求 confirm=true 才执行。
- **Goals 挂在 phase 下**（两层封顶：goal → subgoal）：每个 goal 必须有 `done_criteria`——**分层强制（评审 K7）**：新建走工具层必填（_need 模式），回填场景豁免（Q 预览确认时补写）。**建议格式约束为三类可验证形态之一（评审 C8）：产物路径存在 / 测试通过 / 外部事件返回（如审稿意见到手）**。可关联 tasks/issues/experiments（`goal_id` 可空列——**SQLite 外键默认 OFF（评审 K4），这是应用层维护的弱关联，删 goal 不级联**，存量不回填）。
- **goal 闭环规则（评审 C8）**：`fact_goal_update` 标 done 时列出挂接的未收尾 tasks/issues，要求 Q 明确选择"随 goal 关闭 / 保持 open 改挂其他 goal"，不允许静默半吊子。
- coil-control 的 COIL-FLOW 决策自然升级：流程从"一条决策"变成 phase 枚举 + 每模块一个 goal。

**设计取舍**：phase 单指针（非并行多 phase）——评审确认 aztc 在修回、coil 在编码，每个项目同一时刻确实只有一个当前位置；goal 判据强制写——没有判据的 goal 就是愿望。

**改类型迁移规则（评审 b236bb C-7）**：`fact_init` 重跑换 project_type 时——goals 保留、current_phase 重置为新模板首段、自动记一条 events。类型判定错了不至于毁掉已建的目标层。

**goal 归属补充（评审 a40801）**：goals.phase 允许 NULL = 项目级目标（不归属单一阶段的整体目标）；NULL 归属 goal 在 fact_status 单独一行展示。goal status 为 abandoned 时视同已闭环（M3 归档自检、goal 闭环检查同口径）。**回填豁免的边界（cb1e30 B6）：回填/存量 goal 的 done_criteria 允许空，但 `status→done` 且判据为空时警告不拦截——强制与豁免的边界写进工具 spec**。

### 2.2 新增数据模型（v0.2.0）

```sql
-- 项目库（新增；概念名 project_type，registry 列名 category——术语统一见 K2）
goals(id, title, done_criteria, status[active|done|abandoned],
      parent_goal_id NULL, phase NULL, origin[normal|backfilled],
      position, created_at, completed_at)
events(id, goal_id NULL, phase, text, refs JSON, created_at, updated_at)
-- refs 定义：JSON 数组，元素 {type: file|decision_key|issue_key|task_id, value}
-- 模板快照（K14）：init 时把该 project_type 的 phase 序列 JSON 存入项目 meta（key=phase_template），
-- 后续代码内模板常量迭代不影响存量项目
-- registry（加列）
ALTER project_registry ADD category TEXT;   -- 概念=project_type
ALTER project_registry ADD archived_at TEXT;
-- 既有表（加可空列，存量不动；goal_id 是应用层维护的弱关联，SQLite 外键默认 OFF，见 K4）
ALTER tasks    ADD goal_id INTEGER NULL;
ALTER issues   ADD goal_id INTEGER NULL;
ALTER experiments ADD goal_id INTEGER NULL;
```

### 2.3 工具面变化

| 工具 | 变化 |
|---|---|
| `fact_goal_add` / `fact_goal_update` | 新增。update 标 done 时自动记 events + 执行闭环检查（列出挂接未收尾项让 Q 决断） |
| `fact_phase_set` | 新增。只写 meta.current_phase（唯一真源），自动记 events。**软守卫（评审 K13）**：当前 phase 有未闭环 goals 时列出清单、要求 confirm=true；**软约束（K3）**：模板外 phase 警告但放行，不做顺序状态机 |
| `fact_note_add` | 新增。写 events 日志（"走到哪了"，与 decision 的"为什么这么定"区分） |
| `fact_rebind` | 新增。修 registry 路径失联；**顺手扩为状态修复工具（评审 C6）**：db 存在但 registry=archived 时提示 Q 确认后恢复 active（堵 P10） |
| `fact_init` | 改造。**新增必填参数 project_type（cb1e30 B9 措辞修正：工具无交互能力，"问"实为"由调用方 agent 传入"）** → 写 phase 模板快照 + goals 骨架 + 注册 registry（P2：建档即注册） |
| `fact_status` | 改造。输出加"当前位置"段：meta.current_phase + 最近 3 条 events。**goals 段输出规格（评审 C-2）：全部 active goal 逐条列出 + 各 phase 的 done 计数；完成度按 status 聚合、不按 current_phase 过滤；跨 phase 闭环的 goal 保持原归属 phase 标签**。**自带 stale 提示（评审 K8）**：输出 last_activity 年龄 + goals 全 open 警告——不依赖 resume skill 被触发，任何会话调一次就看到。**交叉校验（348e6b）**：current_phase 与 goal 状态明显脱钩（如 phase 已到"验证"但产品设计 goal 全 open）→ 输出警告 |
| `fact_query` | 改造（评审 K1）：白名单扩 goals/events（现状 status_of 与 fact_query 两处硬编码 4 表），补 goal 明细查询能力 |
| `fact_archive` | 改造 v2。自检（goals 未闭环清单、open issues 去向）→ 拦截或通过 → registry 标 archived + archived_at → **db_path 更新为归档新路径（复用 rebind 机制，评审 K9）**。**拦截语义（评审 C-7）：警告 + force=true 才执行，不硬失败**。**归档语义 = 封存只读（348e6b）：resolve_project_db 对 archived 行明确报"已归档，路径 X"**。**顺序约定（K9）：先 fact_archive 自检、后 mv 目录**。目录 mv 仍由 agent 人工执行。**归档后输出访问方式说明（348e6b）**。**建议 mv 目标 = `已完成归档/<slug>/`（Q 8-31 拍板：归档根唯一，见 §5）** |
| `fact_index` | 改造。按 category/status 过滤 + 每行 os.path.exists 健康检查，失联标 stale 并提示 fact_rebind；**每行带 last_activity 年龄提示（评审 b3d478 建议：stale 一眼可见，M1 顺手做）** |
| ★统一迁移入口（评审 C3） | `resolve_project_db` 命中后统一跑版本化 `_migrate_v2`：读 `PRAGMA user_version`（D1 拍板 2026-08-31：版本真源 = user_version；存量库首次打开把 meta.schema_version 一次性收敛进 user_version，此后 meta 键冻结只读），按版本阶梯执行 ALTER/CREATE（1→1.1→2 分步），**全部成功才写回新版本号；现有 `except sqlite3.Error: pass` 改为抛出——迁移失败必须让工具调用显式失败（d66cb3），不再吞错**。不再依赖 fact_init 触发——这是存量库拿到新表的唯一机制 |

### 2.4 适时更新机制（P6/P7 治理，评审 C7 修订：三节点 → 四节点）

1. **写入时**：goal 完成、phase 切换自动落 events（联动；touch_activity 已有 7 个调用点覆盖所有写型工具，基础设施现成）。
2. **会话收尾**：skill 约定——项目会话结束前 `fact_note_add` 一条当日进展（写进 adai-orchestrator / research-project-resume）。**风险明文化（评审 C7）：本节点与 P6 同源，agent 忘了收尾则失效，stale 无上界，恢复依赖节点 3/4**。
3. **会话恢复**：resume skill 补一步——拉 fact_status；**progress.md mtime 升格为正式信号（评审 C7 第四节点并入此处）：fact.db 最新写入 < progress.md mtime 即提示补记**。**双条件防误报（评审 C-9）：仅当 `now − last_activity_at > 14d` 且 `fact.db mtime 落后于项目目录最新文件 mtime` 才提示——目录也没动静的真休眠项目不打扰**；阈值可配（meta 或 plugin.yaml；**Q 8-31 拍板 14d**）。
4. **goals 全 open 但目录有近期改动** → 提示补记/补建 goal。

events.md 与 fact.db 漂移治理：resume 检查时对比时间戳，不一致提示同步。约定式而非强制式，残余风险已明文化。**注（348e6b）：插件 __init__.py L9 docstring"不做 markdown 双写"与本文 progress.md 同步写策略表述冲突，M2 一并改 docstring。**

### 2.5 明确不做

- 重复 WebUI 任务面板的任务执行视图；跨项目 dashboard（fact_index 过滤够用）
- 自动归档（mv 目录人工确认）；三级以上目标树
- 实时监控 / daemon（无钩子 + 已否 watchdog 路线）
- progress.md 废除（人读叙事有独立价值，做同步不做替代）

## 3. 迭代计划（三个里程碑，每个带测试闭环）

| 里程碑 | 内容 | 验收 |
|---|---|---|
| **M1 治本修复**（~半天；K6 修订：只做治本，补注册挪 M2） | ① ~~git 仓库核对~~ **已完成（M0，commit 175b337）**：.gitignore 建好、fact.db 移出跟踪、安装目录 2 个游离 0 字节库已删 ② fact_rebind + fact_index 健康检查 ③ **resolve 兜底修复（评审 C2）**：删除第 3 兜底或改为"目录存在**且** fact.db 存在才返回，否则 None+报错"；`_get_conn` 写路径加存在校验 ④ 清理 0 字节僵尸库（magnetic-coil-sim/fact.db；安装目录 2 个已在 M0 清掉）⑤ 修 multiparticle-sim 失联 **⑥ 关键否决落档（cb1e30 B7 批评成立：daemon 否决此前是口口相传，未落库）——补一条 decision 记录否决理由（无 session 钩子 + 单用户收益/成本不匹配 + 资源路线已由 WebUI 自身承担）** | pytest 隔离库测试（FACT_INDEX_DB override）+ registry↔实库 1:1 对账（含僵尸处置记录）+ 对不存在的目录跑 fact_status 应报错而非静默建库 |
| **M2 目标层 + 迁移入口 + 注册回填**（评审 C9 + K6：估时 **2 天**） | goals/events 表 + phase 枚举模板（7 类型，快照进项目 meta）+ goal/phase/note 工具（含闭环检查 + 软守卫）+ fact_status/fact_query 改造 + **统一迁移入口 _migrate_v2（评审 C3）** + **注册回填（从 M1 挪入，K6）：backfill_registry.py 扫描 → 预览 → Q 逐项确认（中文目录 4 项目排除，K11）** + plugin.yaml 升 0.2.0 | 单元测试 + 5 个现存 fact.db 空跑迁移（schema_version=2 断言）+ coil-control 实库回填演练（预览 diff → Q 确认 → 执行，git tag m2-backfill）。**迁移安全网（cb1e30 B8）：schema 迁移与回填同等破坏性——备份 → 迁移 → 校验行数 → 确认；补"旧 v1 库打开自动获得新列"测试** |
| **M3 归档与时效**（评审 C9：前置 git 后半天可保） | fact_archive v2 自检拦截 + init 改造 + fact_rebind 再激活扩展 + **resume skill 补步骤（K5 交付归属：改 q-hf profile 的 research-project-resume——插件 repo 管不到 profile skills，交付物单列）** + 可选：写入工具回包 goals nudge（K13）+ skill 文档更新 + 部署同步（仓库 → 安装副本）。**里程碑完成定义（348e6b）：每个 M 结束时 installed 与 repo 内容一致（md5 对比）** | 归档自检测试对象（348e6b 修正）：**用有 fact.db 的项目演练**——mianshang/sheng-ziran 测试前补建 fact.db（走 fact_init + 归档类型），或另造一个带库的测试项目；造 open issue 项目（应拦截）+ 再激活演练（P10 场景）+ resume 输出出现 fact_status 段 |

版本 0.1.0 → 0.2.0；每里程碑一个 git commit；M3 后推 GitHub（Aris-qin/hermes-fact-infra，PAT 走 q-hf config mcp_servers.github）。

## 4. 存量数据迁移

回填脚本（scripts/backfill_registry.py）：扫 `/workspace/projects/` 下全部 fact.db（**递归 maxdepth 3——cb1e30 B3：平面 glob `*/fact.db` 会漏掉 magnetic-coil-sim/multiparticle/fact.db 这类嵌套库**）+ progress.md → 输出预览（建议 category / goals 骨架 / phase 推断）→ Q 逐项确认 → 执行。**脚本只做预览和执行，判断由 Q 完成**（符合"逐项确认再迁"偏好）。**注册口径（d66cb3，Q 2026-08-31 确认）：顶层 20 目录 − fact-infra-plugin 自身 = 19 候选；排除中文目录 4 项（K11）→ 约 15 个注册候选；mihomo-mcp / reviewer-workflow 等基建目录算不算，M2 预览时由 Q 逐项定**。

- coil-control：COIL-FLOW/COIL-PRODUCT-01/COIL-TECH-01~04 决策保留，另建 goals（模块①~④ done，⑤⑥ active）；**COIL-FLOW 原决策标 superseded（评审 K10）**——流程已升级为 phase+goals 结构，不再由单条 decision 承载
- coil-sim：7 tasks 挂到对应 goal（路线 H/A done；C1/COMSOL blocked 归"迭代生成"）；**multiparticle 子项目表达（348e6b 二选一）：取 category=engineering + goals 扁平化，registry 不加 parent_slug 列（保持 registry 最小面）**
- aztc/liposome-sci：aztc 4 决策 + 2 实验挂 revision 流程 goal；liposome-sci 空壳按 paper 流程建档
- **中文目录 4 项目（前庭神经炎/投稿AR预测模型/过敏原检测/鼻气道自动重建）**：**v2 排除在注册范围外（评审 K11）**——无 git 无 fact.db，slug 规范未定；Q 认为需要纳入时再议（纳入则 M2 回填时由 Q 逐个定类型，评审 C4）

## 5. 风险与开放问题

| 风险/问题 | 现判 | 待 Q 定 |
|---|---|---|
| 回填自动化程度 | 脚本预览 + 人工确认，不用 LLM 自动判断 | **已确认（Q 2026-08-31）** |
| progress.md 漂移残余风险 | ★失效模式下 stale 无上界，恢复依赖 resume 提示 + 人工补记（评审 C7 明文化） | **已接受（Q 2026-08-31：约定式同步 + resume 提示兜底，失效模式已明文化）** |
| **归档根规范化（评审 a40801 提出）** | **已拍板（Q 2026-08-31）：`已完成归档/` 唯一根**（Q："_archive" 似临时站，会混乱）。fact_archive 建议 mv 目标 = `已完成归档/<slug>/`；fact_index 对 archived 项目 path_exists=False 只提示不报警；M3 归档验证用例路径按 `已完成归档/` 写。`_archive/` 旧区内容后续人工 mv 并入（逐项确认，属目录整理、不在插件代码范围） | 已定 |
| 多入口并发写 fact.db | SQLite WAL 已开（fact_store.py:178 实核）；★8-31 实测（R3）：`connect(timeout=30)` 即 busy_timeout=30s，写锁冲突等待 30s 而非立即失败——保护已存在，风险低。gateway 长驻进程需观察 WAL 文件增长（348e6b） | 已实测澄清 |
| phase 枚举是否够表达 | C4 修订后 7 类型上线，不够再加 | 用中观察 |
