# 中央登记交接上线准备说明（离线流程）

结论：已提供可检查的 `prepare → verify → register → reindex` 离线维护流程，但不包含生产访问、文件切换、部署或重启。公开模型工具仍严格为五个，没有新增第六工具。

准备阶段使用 SQLite backup 只读快照旧中央库和各项目源库，保留完整 `project_registry` 原始列及 `journals`。候选库保存中央中文名称、原登记 slug、内部 slug、源路径、原状态/类别/活动字段以及迁移审核报告；不会编造 purpose。每个项目必须在 JSON 中显式给出最终 `fact.db` 路径，prepare 不会登记候选或切换文件。

slug 规则：内部 slug 是 canonical slug，旧中央 slug 是兼容 alias；两者都解析到同一个 work。alias 与其他 alias、主 slug 或 work ID 冲突会在任何目标登记变更前失败，不能静默覆盖。alias 单独存入中央库，重建 catalog 后仍保留。

审核规则：活动项目迁移后先保持 `imported_unreviewed`。存在未解析引用或无父 task 时，adopt 计划必须显式带 `acknowledge_migration_review: true`；确认只表示已知悉，报告仍为未解决，不会伪造链接。无父 task 保持可见，之后可通过普通确认计划分配。旧中央状态为 archived 的项目，审核 adopt 后仍为 `archived`，不会被普通 adopt 激活。

登记阶段只接受已经出现在清单明确最终路径、且内容与已验证候选完全一致的数据库。它再次检查 work ID、canonical slug、中文名称、完整性、外键和可信中央快照。整批中央写入在一个 SQLite transaction 内完成，注入失败测试证明不会留下半批登记；相同 request ID 精确重试返回原结果，不同请求冲突或最终文件改变会失败。catalog 是可重建派生物，登记提交与 catalog 重建明确分离。

命令见 [action-contracts-v3.md](action-contracts-v3.md)。所有命令输出 JSON；失败返回非零退出码。操作方发布最终文件时必须使用 no-clobber 流程，本实现不承诺跨多个 DB 文件的原子替换，也不声称超出 SQLite/底层文件系统的断电保证。

## 2026-11-10 独立 RED 修正与最新复测

本轮先阅读 `PARENT_CORRECTIONS.md`、`EXECUTION_BOUNDARY.md`，执行父级测试脚本并阅读保留的 `../logs/parent-red.log`，随后通过 pytest 重现/验证七个独立用例。父级文件仅定义 pytest 测试，直接运行脚本返回 0 不代表七项测试已经执行，因此最终同时保留直接执行和 pytest 的证据。没有访问生产库、配置或服务；没有部署、重启、提交或推送；没有运行联网模型夹具。全部新数据与日志仅写入当前隔离任务目录，保留继承的 Landlock 限制。

修正内容：

1. prepare 精确重试和新注册都校验旧中央库与各项目源库的逻辑快照；覆盖已提交 WAL、原始登记字段及 journals 等中央内容。指纹不使用 `-shm`，只读客户端或 checkpoint 不会被误判为内容变化。prepare 响应从校验过的计划重建，拒绝篡改响应和候选文件。
2. 最终路径不得重复或与源库、索引、SQLite sidecar、handoff 产物重叠；登记目标索引也受保护。登记 slug 必须是安全单段，不能逃出 staging 树。
3. 原有 `fact_plan` 的 `update(item_id,parent_id)` 支持既有 task 分配或改挂至有效 goal。必须经 propose/apply 确认，不推断父子链接；提案绑定 task、原/新 goal 的版本与 children_version，必要时还绑定根成员版本。改挂、成员版本、历史和 receipt 同事务提交；陈旧提案无副作用。
4. create、catalog refresh 和登记使用同一 ID/slug/alias 命名空间；已知冲突在发布本地 DB 前拒绝。中央写锁取得后重新核对 receipt 与命名空间，禁止同 work ID 被另一路径接管；刷新与重建 catalog 保留 aliases。
5. 候选目录通过独立 `central-associations.json` 关联保留的中央备份。中文名称、完整 raw registry snapshot、审核数量/原始行/未解析引用都从保留的源库与中央备份独立推导，不再信任候选自报或重新生成的 manifest。原始 meta 键值精确相等，NULL 不等于缺失；除规定的两项 enrichment 外，额外 metadata 会失败；源库已占用保留 enrichment 键时明确拒绝，绝不覆盖。
6. verify 检查实际被选中的候选/最终 DB 的当前 schema 和 WAL 内容，而不是拿候选代替最终库。register 在提交前独立验证两者。receipt 重查、全部命名空间冲突检查、DDL、整批登记与 receipt 写入均在 `BEGIN IMMEDIATE` 后同事务内完成。并发相同请求返回同一 receipt；失败回滚既有注册和 schema。
7. 已提交请求的精确重试仅重放原 receipt，即使源库或最终数据已推进，也不执行第二次登记。新请求不能把已登记 work 当成新 work 再登记，更不能覆盖推进后的最终数据。维护 CLI 错误返回非零码。

最新隔离复测结果（证据目录 `.evidence/corrections/`）：

- 父级七个独立测试：**7 passed**，`parent.log` / `parent.xml`；直接运行脚本也返回 0，记录在 `parent-script.log` 和 `exit-status.txt`。
- 新增仓库回归：**44 passed**，`regressions.log` / `regressions.xml`。覆盖源库与中央 WAL、checkpoint 等价、路径冲突/逃逸、响应篡改、保留备份对照、NULL/额外 meta、审核伪造、候选与最终 WAL/schema 损坏、并发 receipt、锁等待后的命名空间冲突、同 ID 异路径、alias 保留、改挂/陈旧版本/原子历史，以及 CLI 退出码。
- 全仓安全测试：**186 passed, 1 skipped**，`full-suite.log` / `full-suite.xml`。保留原 138 项测试、4 项 handoff 测试和新增 44 项回归；旧手工 E2E 仍在收集阶段跳过，未解除保护。原 handoff 回滚断言随修正强化为失败后连新建 schema 也不存在。
- `compileall -q plugin scripts`：**退出码 0**，`compileall.log` / `exit-status.txt`。初次继承的 pycache 目标位于受禁 home，内核拒绝写入；保留该失败日志 `compileall-blocked-inherited-cache.log`。随后显式设置 `PYTHONPYCACHEPREFIX` 到任务内的 `.evidence/corrections/runtime/pycache` 后重跑成功，未改变或放宽隔离。
- 公开工具仍严格五个：`fact_create`、`fact_read`、`fact_plan`、`fact_record`、`fact_finish`。离线维护没有增加模型工具。

### 保留限制

校验针对“生成 DB/manifest 损坏而原始备份及独立关联保留”的威胁模型，不宣称可以防御同时重写所有可信原始备份和关联文件的攻击者。checksum 不是数字签名。登记事务不能跨外部 SQLite 文件阻止其他写入者；正式交接仍须停止源编辑并固定发布文件。本流程从不发布或覆盖最终 DB，不提供跨多个工作 DB 的原子文件替换。

失败事务不会留下半批登记或 schema 变更，但连接一个原本不存在的新索引路径可能留下空 SQLite 文件。create 发布本地文件与中央登记也不是跨文件原子事务：崩溃窗口可由本地完整 receipt 精确重试恢复，不能把它描述为全局两阶段提交。confirmation 仍为调用方提供的审计说明，不是可信人类签名；承认审核不代表已经补齐缺失引用。上述结果仅证明隔离夹具内的实现，不是生产切换批准。
