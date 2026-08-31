# 会话存档：fact-infra v2 产品方案 → 技术方案交接（2026-08-31 01:08 UTC）

> **⚠ 已过时（2026-08-31 敲定轮）**：本文件的任务全部完成——产品方案 v1.2 定稿 + 技术方案敲定（tag `v1.2-plans-final`，DECISION #3/#4）。最新权威状态 = 两份方案文档 + fact.db 决策记录；本文件仅作历史存档保留。

> 用途：Q 重开会话后的恢复点。本文件是唯一权威状态，会话记忆不作为依据。
> 回退锚点：`git checkout v1.1-product-final`（产品方案 v1.1 定稿 tag，commit b9ffc2a）

## 已做（全部验证过）

1. **产品方案 v1.1 定稿**：`docs/product-plan-v2-20260830.md`（HEAD b9ffc2a）。8 份成功评审、约 50 条意见全部逐条消化：采纳进正文 / 拒绝附理由（2 条）/ 分歧待 Q 拍板（1 条）。60 处评审标记可追溯。评审全文存 `docs/review-bot-20260830.md`。
2. **执行层改名**：文档里 "Hermes kanban" 专名已去掉，改"会话与任务执行（agent 会话内执行、WebUI 任务面板）"——避开 WebUI kanban 任务重合（Q 8-31 要求）。
3. **M0 仓库卫生已执行**（175b337）：.gitignore 建好、fact.db 移出 git 跟踪、安装目录 2 个游离 0 字节库已删。
4. **可回退档已存**：tag `v1.1-product-final`；工作树 clean。
5. **fact.db 狗粮已吃**：fact-infra-plugin 自己的 fact.db 建好，2 条 task + DECISION #1（C1-C9）+ DECISION #2（K1-K14）已入账。
6. **技术方案环境探测完毕**（2026-08-31 01:08）：
   - Python 3.12.14 / SQLite 3.53.0，json1 可用，`PRAGMA user_version` 可读写（当前全 0 未用）
   - WAL 已开（fact_store.py:178）；**busy_timeout 未设置**（grep 0 处）
7. **reviewer bot 已切 volcengine-agent:glm-5-3-flash**（morecode 额度枯竭）；调用必须绝对路径 `~/.hermes/profiles/q-hf/home/.local/bin/hermes`。

## 未做 / 等待中

- **技术方案文档未写**：`docs/tech-plan-v2-20260831.md`（DDL、_migrate_v2 规格、工具参数/返回/错误规格表、测试矩阵、部署回退程序）——等 Q 拍板 D1/D3 后动笔。
- **M1 未开工**（治本 6 项：迁移门控前置、resolve 兜底、僵尸库、multiparticle-sim 失联、否决落档、fact_index 年龄提示）。
- M2/M3 未启动。

## 待 Q 拍板（一个都不能少，按阻塞程度排序）

**技术层 3 项**（技术方案动笔前）：
- D1 schema 版本号锚点：**A. PRAGMA user_version（推荐）** / B. 沿用 meta 表（现状只写不读）
- D2 迁移事务边界：推荐 BEGIN IMMEDIATE → 全部 DDL → 写版本 → COMMIT，失败整体 ROLLBACK 并抛出（产品方案已定，默认按推荐走）
- D3 并发加固：**A. busy_timeout=5000 进 _get_conn（推荐）** / B. 不加

**产品层 5 项**（M1-M3 期间陆续要用）：
- ① 方案放行 → 开 M1；② done_criteria 层级：维持 K7 工具层必填+回填豁免（默认）vs NOT NULL；③ stale 阈值 14d（默认）vs 7d；④ 归档根：`_archive/` 唯一根 vs 双区并存（`已完成归档/` 是 Q 刚在用的区）；⑤ progress.md 漂移残余风险接受与否。

## 约束（不要违反）

- **不自动重启、不自动执行下阶段**：Q 回来只给 fact + 选项菜单（本文件即菜单）。
- 技术方案批准后才写码；每里程碑一个 commit + installed/repo md5 一致验收。
- 写码纪律：TDD（pytest + tmp_path 工厂 + FACT_INDEX_DB 环境变量覆盖，均已在方案定稿）。
- 回填/归档 mv 一律"预览 → Q 逐项确认 → 执行"。

## 下次会话第一步

1. Q 答 D1/D3（一个字母各一个）→ 2. 写 `docs/tech-plan-v2-20260831.md` → 3. Q 批 → 4. M1 开工（迭代-测试闭环）。
若 Q 只说"按推荐"，即 D1=A、D2=推荐、D3=A，直接进第 2 步。

## 关键路径

- 方案终稿：`/workspace/projects/fact-infra-plugin/docs/product-plan-v2-20260830.md`
- 评审存档：`docs/review-bot-20260830.md`；本文件：`docs/state-20260831-handoff.md`
- 插件源码（安装副本）：`/home/hermeswebui/.hermes/plugins/fact-infra/`（939 行，14 工具，v0.1.0）
- 项目仓库：`/workspace/projects/fact-infra-plugin/`（git 真源；安装副本由 rsync 同步，M3 交付物）
- 中央库：`/home/hermeswebui/.hermes/fact-index.db`；项目库 5 个 fact.db（coil-sim 的在 `magnetic-coil-sim/multiparticle/` 嵌套层）
- 回退：`git -C /workspace/projects/fact-infra-plugin checkout v1.1-product-final`

## 已知噪音（勿处理）

昨晚 21:39-22:04 重复派发评审的后台死进程还会有零星"completed"迟到通知，全部 `command not found` 或重复正文，已清点（18 个），无需任何动作。
