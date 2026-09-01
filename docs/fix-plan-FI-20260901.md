# fact-infra 缺陷诊断与修复方案（2026-09-01）

## 结论摘要

源码复核后，FI-1 仍存在：三个更新 handler 调用的存储层 `_exec()` 不返回 `rowcount`，因此不存在的 id/key 会被当作成功。FI-2、设计缺口-1、设计缺口-2 在当前工作树中已经有对应实现，但应补充回归测试并确认部署版本包含这些改动。FI-3 属于兼容性设计问题，建议读取侧容错、写入侧逐步统一，不做历史库批量迁移。

## FI-1：不存在目标仍返回成功（High）

### 根因

- `plugin/fact_store.py:_exec`（约第 218 行）执行 SQL 后直接 commit，返回类型为 `None`，丢弃 `sqlite3.Cursor.rowcount`。
- `plugin/__init__.py:_h_fact_task_update`（536-575 行）执行 `UPDATE tasks ... WHERE id=?` 后无命中检查。
- `plugin/__init__.py:_h_fact_decision_resolve`（594-614 行）执行 `UPDATE decisions ... WHERE decision_key=?` 后无命中检查。
- `plugin/__init__.py:_h_fact_issue_resolve`（640-660 行）执行 `UPDATE issues ... WHERE issue_key=?` 后无命中检查。

### 修改方案

1. 在存储层新增 `_exec_change(db_path, sql, params=()) -> int`（或将 `_exec` 改为返回 int，但需审查所有调用方）：执行并提交后返回 cursor.rowcount；异常仍回滚/向上抛出。
2. 三个 handler 使用该返回值；`rowcount == 0` 时不得调用 `touch_activity`，直接返回错误：
   - task：`task_id 不存在: {task_id}`；
   - decision：`decision_key 不存在: {decision_key}`；
   - issue：`issue_key 不存在: {issue_key}`。
3. 成功路径保持现有 `ok=true`、消息和时间戳语义。建议先用 `SELECT ... WHERE key` 也可，但单条 UPDATE + rowcount 更少竞态。

### 测试建议

在 `plugin/tests/test_m2_tools.py`（或现有写工具测试文件）增加：初始化隔离项目后，分别调用三 handler 的不存在目标，断言返回 `error` 且 `ok` 不存在/为 false；再调用已存在目标，断言成功、状态和时间戳更新，并可断言中央 `last_activity_at` 仅在成功时变化。若新增 `_exec_change`，在 `plugin/tests/test_fact_store.py` 增加 rowcount=1/0 用例。

## FI-2：归档缺少 `archived_at`（Medium）

### 根因定位与现状

当前 `plugin/__init__.py:_h_fact_archive`（291-321 行）已计算 `now = fs.now_iso()`，并执行 `UPDATE project_registry SET status='archived', archived_at=?, updated_at=? ...`；中央 schema/migration 在 `plugin/fact_store.py:_CENTRAL_TABLES`（约 168-185 行）和 `_step_central_1_to_2`（约 389-391 行）也已声明/补列。因此描述的 NULL 现象对应旧部署代码或旧数据，不是当前工作树该函数的行为。

### 修改/校验方案

发布时确认上述版本已部署；保持归档更新为同一 `now_iso()` 写入 `archived_at` 与 `updated_at`。对已 archived 且 `archived_at IS NULL` 的历史行，可提供一次性审计/修复脚本按归档时间（无法确定时按 `updated_at`）回填，脚本需先预览再执行，不改 fact.db。

### 测试建议

在 `plugin/tests/test_m3.py::test_archive_force_bypasses` 增加 ISO 格式断言及重复归档断言（第二次归档不清空时间）；增加 legacy central fixture（无 `archived_at`）迁移后归档用例，断言列存在且写入非 NULL。

## FI-3：时间戳格式混存（Low）

### 根因

项目表 DDL（`plugin/fact_store.py:_PROJECT_TABLES`，约 40-130 行）使用 SQLite `datetime('now')` 默认值（`YYYY-MM-DD HH:MM:SS`）；业务更新在 `plugin/fact_store.py:now_iso`（约 205 行）及 handlers 中写入 `YYYY-MM-DDTHH:MM:SSZ`。已有 15 个项目库包含前一种格式，直接全量迁移风险高。

### 修改方案

- 不改表默认值、不迁移历史行；所有新业务写入继续统一 `now_iso()`（UTC ISO-8601 Z）。
- 读取侧建立容错解析 helper（例如接受 `...Z`、带 offset、SQLite naive 格式并按 UTC 解释），用于排序/年龄计算；不能依赖字符串字典序比较两种格式。
- 文档注明格式兼容策略；未来新建表可考虑应用层显式写入，避免新增默认格式。

### 测试建议

在 `plugin/tests/test_fact_store.py` 增加混合格式记录的解析、排序和 stale 年龄计算用例；覆盖 `datetime('now')`、`now_iso()`、带 `+00:00` 三种输入及非法值降级行为。不要要求历史行被重写。

## 设计缺口-1：`fact_init` category

### 根因定位与现状

当前入口 `plugin/__init__.py:_h_fact_init`（约 80-105 行）要求 `project_type`，并调用 `fs.ensure_project(..., category=project_type)`；schema 含 `category`，`ensure_project`（`plugin/fact_store.py:458-478`）执行 registry upsert。因此当前代码已覆盖该缺口；“category=NULL”应视为旧版本或旧行。

### 修改/校验方案

保留 `project_type` 作为必填并映射到 registry.category；对已存在 NULL category 的同 slug 重跑 init 应补写 category（现有 COALESCE 逻辑需保留）。不建议再引入同义 `category` 参数，避免 API 术语漂移。

### 测试建议

现有 `plugin/tests/test_m3.py::test_t1_fact_init_writes_template_and_category` 已覆盖；补充 legacy registry category=NULL 重跑 init 后变为传入 project_type 的回归用例。

## 设计缺口-2：`fact_rebind(activate=true)` 未恢复 active

### 根因定位与现状

当前 `plugin/__init__.py:_h_fact_rebind`（约 246-284 行）在 archived 且 activate=true 时执行单条 UPDATE，同时设置 `status='active'`、`archived_at=NULL`、新 `db_path` 和 `updated_at`。因此当前工作树已修复该缺口；旧实测对应旧版本。

### 修改/校验方案

保持单条更新的原子性；activate=false 对 archived 仍返回确认错误；activate=true 必须同时恢复 status、清空 archived_at、更新路径。成功消息可补充“项目已重新激活”，便于调用方识别。

### 测试建议

现有 `plugin/tests/test_m3.py::test_t13_rebind_archived_requires_activate` 已覆盖状态、时间戳和路径；补充断言成功消息含“激活”，并覆盖候选路径多于一个时 activate 不得修改 registry。

## 测试基建说明

`plugin/tests/conftest.py` 提供 `FACT_INDEX_DB`、`FACT_PROJECTS_ROOT` 的临时目录隔离，以及 `make_project` 多 schema fixture；handler 测试采用直接调用 `_TOOL_HANDLERS` 并 `json.loads`。新增用例应复用这些 fixture，避免访问真实 `~/.hermes/fact-index.db`。

## 一页纸摘要

- **必须修复 FI-1**：让存储层返回 `rowcount`，三个 update/resolve handler 在 0 行时返回明确“不存在”错误，且不更新时间活动。
- **FI-2 当前代码已修**：archive 已写 `archived_at=now_iso()`；重点是确认部署版本并补 legacy migration/重复归档回归。
- **FI-3 不做历史迁移**：新写入统一 ISO Z；读取统一容错解析 SQLite naive 与 ISO 格式。
- **category 缺口当前已修**：`fact_init.project_type -> registry.category`，补 NULL 旧行回归测试。
- **rebind 缺口当前已修**：activate=true 原子恢复 active、清空 archived_at、更新路径；补消息和多候选保护测试。
- **测试落点**：FI-1 进 `test_m2_tools.py`/`test_fact_store.py`；其余主要扩展 `test_m3.py`，全部通过 `conftest.py` 临时索引隔离。
