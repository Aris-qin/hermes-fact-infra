# fact-infra M2 启动会话中断（2026-08-31 08:30 UTC）

> Codex Prompt A 在 morecode 上游 API 中断时中断。codex schema/migration 代码已落地，测试未产出。当前可回真。

## 已完成（带可验证证据）

### Codex Prompt A 产出（部分）

- **plugin/fact_store.py**：592 行（原447，+188/-43）
  - `SCHEMA_VERSION = 2`
  - `PHASE_TEMPLATES` 7 类完整
  - `MigrationError(RuntimeError)`
  - 新增函数：`_table_names`, `_read_user_version`, `_set_user_version`, `_add_column_if_missing`, `_create_project_v2`, `_step_1_to_1_1`, `_step_1_1_to_2`, `_project_row_counts`, `_migrate_v2_project`, `_step_central_1_to_2`, `_migrate_v2_central`
  - `init_project_db` 改用 `_migrate_v2_project(conn, db_path)`
  - `init_central_db` 改用 `_migrate_v2_central(conn)`
  - goals/events DDL 已加（CHECK 约束、索引齐全）
  - tasks/issues/experiments 加 `goal_id INTEGER`
  - project_registry 加 `category, archived_at` 两列
  - D2 修正：迁移路径的 `except sqlite3.Error: pass` 已删
- **未做**：测试文件 (`test_m2_schema.py`)、conftest 工厂、`pytest` 运行、summary 报告
- **log**：`docs/codex-A-run-20260831.log`（2452 行）

### 重启尝试

- 08:25 重启 codex 写测试（session proc_cb376f9d39fc, PID 704）
- codex 启动后立刻 "Reconnecting... waiting for network" 卡死
- 实测：`curl https://2api.morecode.top/v1/chat/completions` 15秒超时 HTTP 000
- 实测：`curl http://127.0.0.1:9080/v1/chat/completions` 第一次 200、第二次 502（relay转发到 upstream 收到 bad gateway）
- **morecode 上游实际不可达**——不是 hermes 重启能解决的
- 我已 kill codex (PID 704) + relay (PID 970) 避免空耗
- **08:31 实测 morecode 上游间歇性故障**（5次 POST 测试）：
  - test 1: HTTP 200 / 2.4s ✅
  - test 2: HTTP 200 / 12.6s ⚠️（慢但通）
  - test 3-5: HTTP 000 / 15s 超时 ❌
  - **结论**：上游不是完全挂，是间歇超时/无响应——codex 跑长 prompt 时调到一半就会卡
- **hermes 重启不解决 morecode 上游问题**（Q 此前假设）

### 决定前的关键事实

- 5 个真实 fact.db 仍为 v1 schema（未迁移）
- codex 写的 `_migrate_v2_*` 代码尚未通过测试验证
- log 里 codex 在 reconnecting 3/5 时已经发了 4 次 apply patch，但第5次 patch（推测是测试文件）未发出

## 下一步选项（Q 选）

| 选项 | 动作 | 依赖 |
|---|---|---|
| **A. 我接管写测试** | 我直接写 `test_m2_schema.py` + 扩展 `conftest.py`，跑 pytest 验证 codex 的代码 | 无（不依赖 morecode） |
| **B. 等 morecode 上游恢复再启 codex** | 持续探测 upstream；恢复后重启 codex 写测试 | morecode 恢复时间未知 |
| **C. 切换 codex provider** | 改 codex config.toml 用 volcengine-agent/glm-5-3-flash（review-bot 验证过可通） | codex CLI 重新配置 |
| **D. 暂停 M2** | 当前会话结束，恢复点放这里 | — |

## 硬约束

- codex 已写代码未 commit；工作树脏但未影响已部署副本（~/.hermes/plugins/fact-infra/ 仍是 v0.1.0）
- 真库 5 个 fact.db 仍是 v1，未触发迁移（因为安装副本没动）

## 关键路径

- 仓库：`/workspace/projects/fact-infra-plugin/`（master 分支脏，含 codex A 部分产出）
- 准备文档：`docs/state-20260831-m2-prep.md`（commit f61683b）
- Codex A log：`docs/codex-A-run-20260831.log`（2452 行，4 个 patch 已应用）
- Codex A2 log：`docs/codex-A2-run-20260831.log`（17 行，仅 reconnect 失败记录）