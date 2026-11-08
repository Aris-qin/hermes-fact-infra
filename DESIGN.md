# v2.0.0 技术设计导览

发布版本 2.0.0，业务库 schema v3。旧设计存档在 docs/legacy/DESIGN-v0.3.md，不适用于当前实现。

## 边界

一项工作一个 SQLite fact.db；支持 project 和不强制 goal/task 的 light。中央 work_registry 与派生 catalog 仅用于导览，业务事实以本地库为准。期刊画像和研判后参考档案归 corpus，fact 不执行摄入、上传或删除。

## 数据与接口

plugin/v3.py 实现 work、items（goal/task）、records、记录关联、依赖、文件引用、proposals、history 和 request_receipts。仅注册 fact_create、fact_read、fact_plan、fact_record、fact_finish；内部旧 handler 不对模型公开。

计划通过 propose/apply/reject；收尾通过 prepare/confirm/continue。参数按 action 严格验证。排序与依赖分离，结构变化、重开和接管均经提案确认。确认输入是编排端声明，不是可信人类身份；session 仅审计，不强制同会话授权。

## 一致性

SQLite BEGIN IMMEDIATE 内写业务变化、历史和幂等回执。提案保存相关版本并在生效前重验，避免过时确认覆盖新状态。中央索引 best-effort 刷新，不充当事务真源。current 按当前库读取，history 追加。

建库先在同文件系统 staging 完整构建并 fsync，使用无覆盖 hard link 发布；发布后的回执可重放。断电持久性仍依赖底层文件系统，遗留 staging 不承诺自动清理。

## 迁移与验证

scripts/fact_maintenance.py 离线读取源库，SQLite backup 包含 WAL，生成独立候选、legacy 备份和 manifest；核对旧字段、ID、键和关系，无法解析引用列出人工检查。候选处于 imported_unreviewed，需独立 adopt 提案后才能写入。生产切换和回退必须另行安排，不原地自动迁移。

完整 action 契约见 docs/action-contracts-v3.md，迁移映射见 docs/migration-mapping-v3.md，发布复测见 docs/release-v2.0.0-verification.md。
