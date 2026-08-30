# fact-infra v2 草案评审报告（2026-08-30）

> 评审人：reviewer bot（volcengine-agent / glm-5-3-flash，session 20260830_220351_8fc41f）
> 评审对象：product-plan-v2-draft-20260830.md（v0.9）
> 处置结论：9 条 B 采纳（C1-C9 全部落入 v1.0 定稿）；B2-git 为口径分歧（评审查的是安装副本，仓库有 .git），详见定稿 §1.5。

## 核验口径

实读：草案全文（132 行）、fact_store.py（429 行）、__init__.py 注册块（14 工具逐一核对）。实测：中央库 registry 全表、4 个实库内容、目录树、mtime、归档区。日期以实测文件系统为准。

**总体**：草案现状盘点质量高——P1/P3/P6/P7 逐条实核全部属实，方案建立在真实痛点上。但有一个自相矛盾的核心概念缺陷（B1）、一个漏掉的最重要代码级 bug（B3）、几处现状事实数字错误（B2）。M3 有一个前提当前不成立（git）。

## A. 站得住的部分

- **A1 三层概念模型成立**：L2 就是现状 4 表，L0 是现状 registry 加列，L1 是唯一净新增（2 新表 + 4 新工具 + status/index 改造）。迁移面小，v1 已有 _migrate 幂等迁移先例（fact_store.py:199-213）。
- **A2 phase 受控枚举方向正确**：P3 证据实核成立——COIL-FLOW 把六模块流程塞在一条 decision 里（magnetic-coil-control/fact.db decisions 表逐字核实）。自由叙事已被实践证明失效。
- **A3 单指针声明本身对**：aztc 在修回、coil 在编码，每个项目同一时刻确实只有一个当前位置，多指针是伪需求。
- **A4 done_criteria 强制合理**："没有判据的 goal 是愿望"成立。
- **A5 不做 daemon 站得住**：touch_activity 在 __init__.py 有 7 个调用点（162/196/220/240/266/285/316），覆盖所有写型工具；research-project-resume、adai-orchestrator 挂点真实存在。
- **A6 M1→M3 依赖顺序正确**：先修数据完整性再加目标层。明确不做清单与 plugin.yaml 分层声明（"kanban 管任务执行，fact 管事实记录"）一致。
- **A7 P7 治理方向对**：coil-control progress.md 第 5 行"2026-08-29 晚间 — 技术方案定稿（模块④完成）✅"，fact.db 6 条决策全是技术方案内容、tasks 0 条——漂移确凿。

## B. 问题部分

- **B1 phase 存储三处出现，与"单指针"自相矛盾 —— 概念缺陷，全案最重**：草案 L58 说 meta.current_phase 单指针，但 L69 goals 表有 phase 列，L72 registry 又 ADD phase。fact_phase_set 写哪个？fact_status 读哪个？不一致时信谁？这是 source of truth 的定义问题。附带：§0 模块⑤"迭代生成（迭代-测试闭环）"与 engineering 模板"编码自测"措辞不统一。
- **B2 现状事实数字错误/口径分歧 —— 事实错误**：①"git 2 commits"——安装副本无 .git（后核实为口径分歧：评审查的 ~/.hermes/plugins/，仓库在 projects/fact-infra-plugin/ 有 2 commits）；②实库 5 个 fact.db 非 4（含 0 字节僵尸 magnetic-coil-sim/fact.db）；③归档侧两个区（_archive/ 8+分组、已完成归档/ 10）非一个区 7 项；nsfc-egfr 顶层与归档区双份；④"16 现役"口径不明，实测顶层 20 目录。
- **B3 resolve 第 3 兜底制造 0 字节僵尸库 —— 与现状冲突，草案漏了最重要的修复点**：fact_store.py:313-315 目录存在即返回 <dir>/fact.db 不检查存在性；_get_conn（:175）connect 即建 0 字节文件；查询报错被 :331 吞掉 → 静默返回全 0 假结果。现行证据：0 字节 magnetic-coil-sim/fact.db（19:37）+ 插件目录 fact_index.db（20:58）、project_registry.db（18:32）。fact_rebind 只修 registry 指针，治不了兜底行为。
- **B4 schema_version 只写不读，迁移触发点只在 fact_init —— 遗漏**：:226-227 写入无读取；init_project_db 唯一入口是 fact_init（__init__.py:81）→ 存量库拿不到新表；草案"空跑迁移"没有可落地的代码路径。上线后第一次对存量库 fact_goal_add 即 no such table: goals。
- **B5 phase 模板类型集与实际项目谱系错位 —— 设计粗糙**：paper/review 未区分长 review 与 letter；patent/clinical/infra 三种性质共用"通用四段"偷懒；grant 三步与 Q 模块化风格不匹配；四个中文临床项目归属未判。
- **B6 归档项目再激活路径未定义 —— 遗漏**：ensure_project upsert（:276-282）不动 status → 归档后重新 fact_init，库复活但 registry 仍 archived，永久不一致。
- **B7 三节点中节点 2 与 P6 同一失效模式 —— 概念缺陷（弱）**：会话收尾依赖 agent 自觉，忘了收尾防线失效且 stale 无上界；progress.md mtime 是 filesystem 级事实，应升格为正式信号源。
- **B8 done_criteria 无可验证性约束 —— 概念缺陷（弱）**：强制必填 ≠ 强制可验证，会写出"把实验做好"式伪判据。
- **B9 goal 与既有表闭环缺口 —— 遗漏（弱）**：goal 标 done 不检查挂接 tasks/issues 是否收尾，goal_id 可空外键反而让半吊子状态不可见。
- **B10 估时偏乐观 —— 计划问题（弱）**：M2 含迁移机制+回填脚本 1 天紧；M3 含 init 改造+两个 skill 文档+从零建仓，半天紧。

## C. 修改建议（全部采纳）

- **C1**（→B1）：phase 收敛单一真源 = meta.current_phase；registry 不加 phase 列；goals.phase 定义为"归属记录"非"当前指针"；统一模块⑤措辞。
- **C2**（→B3）：M1 加 ① resolve 删第 3 兜底或改"目录存在且 fact.db 存在才返回，否则 None+报错"；_get_conn 写路径加存在校验；② 清理 3 个 0 字节僵尸库；验收改"registry↔实库 1:1 对账（含僵尸处置记录）"。
- **C3**（→B4）：M2 加统一迁移入口：resolve 命中后跑版本化 _migrate_v2（读 schema_version，按版本阶梯执行，写回版本号），不再依赖 fact_init。
- **C4**（→B5）：模板集第一版重过：paper/review 拆开或加 letter；patent 拆出（撰写→提交→答复）；grant 细化（方向确定→本子撰写→形式审查→函评→会评→提交）；四个中文项目回填时由 Q 逐个定。
- **C5**（→B2）：M1 前置/并入 git 核对；补注册口径写入草案（20 − infra 自身 = 19 候选）。
- **C6**（→B6）：fact_rebind 扩为"修复路径/状态不一致"工具：db 存在但 registry=archived 时提示确认后恢复 active。
- **C7**（→B7）：适时更新加第四节点：resume 检查将 progress.md mtime 升格为正式信号（fact.db 最新写入 < mtime 即提示补记）；风险表明文化"stale 无上界，恢复依赖 resume 提示+人工补记"。
- **C8**（→B8/B9）：done_criteria 格式约束（产物路径/事件/测试三类）；fact_goal_update 标 done 时列出挂接未收尾项，Q 明确选择"随 goal 关闭 / 改挂其他 goal"。
- **C9**（小项）：progress 表改名 events；plugin.yaml 与 M2 同步 0.2.0；M2 估时 1.5 天、M3 前置 git 后半天可保。

## 五个指定决策的总裁决

| 决策 | 裁决 | 一句话 |
|---|---|---|
| 三层概念模型 | 成立，但 B1 必须先修 | L1 是合理净新增，phase 三处存储与单指针宣言矛盾是概念级硬伤 |
| phase 枚举+模板 vs 自由文本 | 方向对，类型集错位（B5） | P3 证据支持枚举；模板第一版与实际项目谱系不匹配 |
| goals 两层封顶+done_criteria 强制 | 合理（A4） | 封顶克制正确；判据需可验证性约束（B8），闭环规则缺失（B9） |
| 三节点无 daemon | 站得住（A5），防线有缺口（B7） | 节点 2 与 P6 同一失效模式；progress.md mtime 应升格为第四节点 |
| M1-M3 切分 | 顺序对，内容有洞（B2/B3/B4/C5） | 依赖顺序正确；M1 缺僵尸库清理与 git 前提，M2 缺迁移入口机制 |

**结论：方案骨架可以过，按 C1-C9 修订后再进技术方案。其中 C2（兜底行为）和 C3（迁移入口）是 v1 代码里的真 bug 级问题，不是设计取舍，没有讨论空间。**
