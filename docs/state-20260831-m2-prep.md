# fact-infra M2 启动准备（2026-08-31）

> 这是 M2 开工前的完整状态文档。三份 codex prompt 已落档，等待调起 codex。

## 上下文确认

读取 `state-20260831-m1-done.md` 后：
- M1 治本修复已部署（commit 1021d0c, 2026-08-31 07:30 UTC）
- 工具面已注入本会话（fact_index 返回 5 个活跃项目；fact_rebind 可用）
- 新事实：read_file 显示多份评审 decision 行（ID 1-50 全是同一决定的复制粘贴），是 review bot 重复派发 + Adai 工具去重失败的历史遗留；不影响 M2

## M2 范围最终确定（Q 2026-08-31 拍板）

| 类别 | 候选 | 处理 |
|---|---|---|
| 活跃科研库（已有 fact.db）| 4 个：aztc / coil-control / liposome-sci / fact-infra-plugin | migrate v1→v2 |
| 多子项目库（multiparticle） | 1 个：multiparticle-sim | registry 已修活，仅 schema 迁移 |
| 休眠科研项目（有 progress.md 无 fact.db）| 9 个：acs-nano-lnm-bto / ar-review / ar-thbs1-paper / bnct-dmsns-patent / bnct-fe3o4-ba / cell-therapy-review / lipo-degradation / nsfc-egfr / review-ai-fall-elderly | fact_init 新建 + goals 启发式回填 |
| 基建工具 mihomo-mcp | 1 个 | fact_init → goals 启发式回填 → fact_archive → mv `已完成归档/mcp-mihomo/` |
| 基建工具 reviewer-workflow | 1 个 | **不入 fact-infra**，直接 mv `已完成归档/reviewer-workflow/` |
| 中文目录（前庭神经炎 / 投稿AR预测模型 / 过敏原检测 / 鼻气道自动重建）| 4 个 | K11 排除；Q 决定"以后做这些项目时再补建库" |

总计真实数据操作 = **15 个 fact.db 操作 + 2 个目录 mv**

## M2 流水线（Q 拍板："codex/claude 不需要知道现有项目"）

| 阶段 | 内容 | 执行者 | 状态 |
|---|---|---|---|
| Prompt A | §3 DDL + §4 _migrate_v2 双阶梯 + §8.1 conftest 工厂 + 8 测试（T1/T2/T3/T7/T8/T11/T15/T16）| Codex CLI | prompt 已落档 `docs/m2-codex-prompt-A-schema.md` |
| Audit A | 审核 A 产出 P0/P1 列表（参考 M1：fs.os 误报案例逐项实验求证）| Claude Code | 待调起 |
| Prompt B | §6.1-6.4 四新工具 + §6.7/§6.8 status/query 改造 + T9/T10 测试 | Codex CLI | prompt 已落档 `docs/m2-codex-prompt-B-tools.md` |
| Audit B | 审核 B 产出 P0/P1 | Claude Code | 待调起 |
| Prompt C | §7 backfill_registry.py 预览脚本 + B1-B7 测试 | Codex CLI | prompt 已落档 `docs/m2-codex-prompt-C-backfill.md` |
| 整合 | 跑 pytest 全绿；md5 验收 | Adai（当前会话） | 待 |
| 部署 | rsync 到 ~/.hermes/plugins/fact-infra/ + md5 + 新会话生效 + 5 个活跃库迁移 | Adai | 待 |
| 真实数据 | backfill --dry-run 预览 → Q 逐项确认 → --apply --only | Adai | 待 |
| 归档 | mihomo-mcp mv + reviewer-workflow mv | Adai | 待 |
| Tag | git tag m2-goals | Adai | 待 |

## 待 Q 拍板

1. **是否现在调起 codex 启动 Prompt A？**（relay `morecode-relay.py` 须先验证可达）
2. 是否一次性派三个 codex prompt（A+B+C 并行）还是串行（A 完成 → 评审 → B → 评审 → C）？
3. Q 偏好（M1 历史节奏）：M1 用串行+三代理（codex → claude → Adai），19/19 测试绿，本次建议沿用。

## 关键路径

- M2 spec: `/workspace/projects/fact-infra-plugin/docs/tech-plan-v2-20260831.md`
- M1 完成: `/workspace/projects/fact-infra-plugin/docs/state-20260831-m1-done.md`
- Codex prompts: `/workspace/projects/fact-infra-plugin/docs/m2-codex-prompt-{A,B,C}-*.md`
- 测试矩阵: tech-plan §8.2
- 中央库: `~/.hermes/fact-index.db`（5 行 registry，multiparticle-sim 已修活）

## 约束（不要违反）

- 回填/归档 mv 一律"预览 → Q 逐项确认 → 执行"，脚本只预览、判断由 Q 完成
- 迁移安全网：备份 → 迁移 → 校验行数 → 确认（cb1e30 B8）
- 不做 daemon/watchdog（DAEMON-VETO-01）；不引入 busy_timeout=5000（R3 修正案）
- 每里程碑一个 commit + installed/repo md5 一致验收；写码 TDD（pytest）
- 不 git push（GitHub 推送是 M3 之后的动作）
- 中文目录排除（K11）：前庭神经炎 / 投稿AR预测模型 / 过敏原检测 / 鼻气道自动重建
- reviewer-workflow 不入 fact-infra（仅 mv）
- mihomo-mcp：建库后归档（status='archived'，archived_at 不空），不参与活跃视图