# claude audit A10 完整报告（实际完成，2026-08-31）

> A10 是之前启动的 claude 进程，在容器中实际完成了审计（118 行），只是 stdout 延迟 flush。
> 分段审核 + 完整报告双路径均产出。Adai 已逐项实证。原始 log: docs/claude-audit-A10-run-20260831.log

## P0 判定

| # | 发现 | 实证 | 判定 |
|---|---|---|---|
| P0-1 | empty schema_version 会裸 ValueError | 实测 NO ERROR（已有 `except ValueError → MigrationError`）| **误报驳回** |
| P0-2 | backup check-then-copy 非原子（race）| 代码确认成立，但迁移一次性+单进程，风险极低 | **记录不修** |
| P0-3 | meta-only 库无 schema_version 行 → 报"未知schema版本:0" | 3/3 复现 MigrationError | **真实 bug → 已修复**（新建 v2 schema + return）|

## P1 判定

| # | 发现 | 判定 |
|---|---|---|
| P1-1 | DELETE 去重丢数据无警告 | 记录（central 迁移已有 dedupe 现状）|
| P1-2 | 收敛事务独立于迁移事务（crash 窗口）| 记录（顺序固定 1→2，低危）|
| P1-3 | _step_1_to_1_1 的 UPDATE 不覆盖未来 insert | 不改（v2 表有 DEFAULT）|
| P1-4 | 行数校验粒度粗（只查 COUNT）| 不改（纵深防御已够）|

## 采纳修复

1. **central legacy 结构校验**（c03ab0b）：project_registry 缺 db_path → MigrationError
2. **P0-3 meta-only 库修复**（本次）：v2 全量创建 + user_version=2

## 结论

- claude 审计 A10 完整产出 3 P0 + 4 P1
- 1 条误报（P0-1，claude 未读 to try-except）
- 1 条真实修（P0-3）
- 1 条已修（central P1 在 c03ab0b）
- 其余记录在案不阻塞 M2