# Changelog

## v2.1.0 — 2026-11-10

- 保持五工具接口和 schema v3，新增离线中央交接 prepare/verify/register。
- 保留中文项目名称、归档状态、原始登记及旧 slug 别名；未归属任务与缺失引用显式待复核。
- 交接校验涵盖源/WAL、候选/最终文件、原始备份、路径与别名冲突、并发回执及事务回滚。
- 支持经确认改挂既有 task；修复旧收尾/接管等边界。
- 标准 Hermes profiles 共用中央导览并识别 SDK context-local home；显式索引覆盖与独立测试 home 保持隔离。
- 发布包不含私有数据库、密钥或生产备份。


## v2.0.0 — 2026-11-08

Breaking release，来自隔离 v0.4.0 候选；数据库 schema 为 v3。

- 模型入口从十九个收敛为五个：fact_create、fact_read、fact_plan、fact_record、fact_finish。
- 支持完整项目和轻量工作，中央只做导览；移除公开期刊工具，期刊画像归 corpus。
- goal/task 计划提案、批量确认、排序、依赖、修订、重开与收尾确认。
- 统一有类型的事实记录和多对象关联；保留 issue resolution、decision 理由、experiment/result/note。
- 当前视图与追加历史分离，同事务写入；幂等回执、版本冲突和提案失效保护。
- 建库采用同文件系统无覆盖原子发布，新增进程崩溃、并发和失败清理回归。
- 离线迁移候选、只读源/WAL备份、旧字段/ID/关系核对、清单及显式接管；不自动迁移生产库。
- 增加严格参数类型、长度、深度、大小与 action 契约验证。
- 更新中文使用说明与发布验证记录，历史运维脚本标为 legacy。

确认字段不是可信人类认证，session 仅用于审计；生产 WebUI、真实库和 corpus 集成需要单独验证。发布不等于部署。
