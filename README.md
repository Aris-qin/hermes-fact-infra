# hermes-fact-infra v2.1.0

面向 Hermes Agent 的项目与轻量工作事实层。发布版本是 **2.1.0**，SQLite 数据模型版本是 **schema v3**；二者不是同一个版本号。此版补齐 v2.0.0 的中央登记交接、多 profile 共享导览及升级校验。

## 这版解决什么

不再平铺十九个工具。围绕「目的 → goal → task → 执行记录 → 成果 → 用户确认完成」提供五个业务入口，恢复上下文时直接读取当前状态。

完整项目支持 goal/task 层级、排序、并行、显式依赖、修订与重开。轻量工作可以只记录目的、进展和成果，不强制建完整 goal/task。不规定固定阶段模板，也不提供 session 切换工具。

## 五个工具

| 工具 | action | 用途 |
| --- | --- | --- |
| `fact_create` | `create` | 建档：`project` 或 `light` |
| `fact_read` | `overview/current/detail/history` | 中央导览、当前状态、明细与历史 |
| `fact_plan` | `propose/apply/reject` | 提议并确认 goal/task、排序、依赖、修订与接管 |
| `fact_record` | `append/update/start/block` | 进展、issue、decision、experiment、result、note、文件引用 |
| `fact_finish` | `prepare/confirm/continue` | 收尾讨论、确认完成，以及整项工作的归档/恢复 |

所有写操作带 `request_id`。同请求同参数可重试，不同参数复用请求号报冲突。参数契约和边界见 [action contracts](docs/action-contracts-v3.md)。旧 handler 源码为兼容测试保留，不再注册十九个工具。

## 存储与职责

每项工作一个 `fact.db`，是业务事实唯一真源。`FACT_WORKSPACE_ROOT` 默认为 `/workspace`，新建完整项目在 `projects/<slug>/`，轻量工作在 `work/<slug>/`。`root_path` 可显式覆盖。标准 Hermes profiles 共用根目录中央索引；`FACT_INDEX_DB` 可显式覆盖，独立自定义 home 仍隔离。中央 `fact-index.db` 和派生 `catalog.json` 只做导览，不负责跨项目调度。

当前状态从事实库读取生成；历史随事实在同一 SQLite 事务中追加，不覆盖旧历史。Git 负责源码和可选导出归档，不是业务历史的唯一查询入口。

期刊画像和经过研判的项目参考档案属于 corpus。fact 只保存用途、关联和交接引用；没有实现自动上传或 corpus 接收确认。文件角色为 `temp/artifact/reference`，与交接状态分开。文件引用不会自动移动或删除文件，temp 的整理和清理须由调用方/用户处理。

## 确认与完成

goal/task 可批量提议，展示差异并由用户确认后 `apply`；新增和实质修订同样走提案。排序只是默认次序，只有显式依赖才阻断执行。

收尾先 `prepare`，询问是否结束、是否补实验方法/结果/笔记，再 `confirm`；不强制填写验收判据，不自动开始下一目标。提案与相关数据版本绑定，数据变化会使旧提案失效。

**安全边界：**`confirmation.summary` 由调用方提供，不是可信用户签名。session ID 仅作审计记录，处理器不强制相同 session 才能审批。编排端必须针对准确提案取得用户确认；不要把本插件当权限隔离或人类审批认证系统。

## 安装与升级

这是源码发布，不代表已在任何生产环境部署。请在对应 Hermes profile 中安装并启用 `plugin/` 下的插件，先在独立测试环境确认插件发现和工具注册。插件依赖 Hermes 提供的 `register_tool`、`register_skill` 接口；运行时数据层仅使用 Python 标准库。离线工具从仓库根目录运行。

**从旧版升级不是直接覆盖数据库。**旧 schema 不会自动原地升级到 v3。多项目应使用 handoff-prepare → handoff-verify → handoff-register 流程，见 [中央交接说明](docs/central-handoff-rollout-readiness-zh.md)。先冻结旧写入、保留源备份，最终路径必须显式给出；维护命令本身不替换文件。先备份并使用只读副本演练，在独立候选目录执行：

```sh
python3 scripts/fact_maintenance.py migrate --source /path/to/legacy-copy/fact.db --candidate /path/to/new-candidate
python3 scripts/fact_maintenance.py verify --work /path/to/new-candidate/fact.db
```

检查迁移清单及未解析引用，通过 `fact_plan` 的独立 `adopt` 提案并经用户确认接管后，再另行安排可回退部署。不要用历史 v2 原地迁移脚本操作 v3 库。详见 [迁移映射](docs/migration-mapping-v3.md)。

## 测试

开发依赖见 `requirements-dev.txt`，测试不需要模型密钥。测试需显式隔离 home、索引、工作根和临时路径：

```sh
sandbox=$(mktemp -d)
export TMPDIR="$sandbox" HERMES_HOME="$sandbox/home"
export FACT_INDEX_DB="$sandbox/index.db"
export FACT_WORKSPACE_ROOT="$sandbox/workspace" FACT_PROJECTS_ROOT="$sandbox/projects"
python3 -m pytest -q --basetemp="$sandbox/tests"
python3 -m compileall -q plugin scripts
```

旧手工 E2E 模块在 pytest 收集阶段受保护跳过，不可直接作为新版自动化入口。`scripts/completion_harness.py` 为可选 SDK/模型集成夹具：SDK 验证需要安装 Hermes；模型验证需要另行配置凭据并产生 API 费用，确认消息为模拟，不代表真人审批。

本次发布的实际复测与限制见 [v2.1.0 验证报告](docs/release-v2.1.0-verification.md)，更新内容见 [CHANGELOG](CHANGELOG.md)。

## 已知边界

通用生产迁移仍需按环境批准并保留回退；本次本机部署及基本测试见发布报告，真实 corpus 接收集成未完成。建库已验证进程崩溃原子发布，不承诺超出底层文件系统的断电持久性；崩溃遗留 staging 不会自动全盘清理。未知旧引用需人工复核。此前测试隔离事故见 [披露](docs/isolation-disclosure.md)，不宣称开发过程全程零越界。

`docs/legacy/` 和日期化旧文档是历史资料，不是 v2 当前操作指南。

## License

MIT，见 [LICENSE](LICENSE)。
