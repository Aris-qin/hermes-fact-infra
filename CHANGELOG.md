# Changelog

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
