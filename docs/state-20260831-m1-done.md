# 会话交接：fact-infra M1 完成并部署（2026-08-31 07:30 UTC）

> 用途：Q 开新会话后的恢复点。本文件是唯一权威状态，会话记忆不作为依据。
> 旧交接 `state-20260831-handoff.md` 已过时（其使命全部完成，仅作历史存档）。

## 当前位置：M1 完成 + 已部署，下一步 M2

**回退锚点**：tag `v1.2-plans-final`（两方案定稿，代码冻结点）；M1 代码 commit `1021d0c`。

## 已完成（全部验证过）

1. **两份方案敲定**（tag `v1.2-plans-final`，DECISION #3/#4）：
   - 产品方案 v1.2：归档根=`已完成归档/` 唯一根、stale=14d、done_criteria 维持 K7、漂移风险接受、基建目录 M2 逐项定
   - 技术方案 `docs/tech-plan-v2-20260831.md`：D1=user_version、D2=单事务、D3 修正案（保 timeout=30，不引入 busy_timeout=5000）
2. **M1 治本修复**（三代理流水线：codex 写 → claude 审 → Adai 裁定+终验，commit `1021d0c`）：
   - resolve 第 3 兜底删除 + `_get_conn` 纯打开语义（P8 治本，0 字节库双保险拒绝）
   - archived 项目拒绝语义（P10 前置）+ `fact_rebind` 工具（多候选不猜路径）+ fact_index 健康检查（path_ok）
   - multiparticle-sim registry 死路径已修复（P1）
   - 僵尸库 `magnetic-coil-sim/fact.db` 已删；DAEMON-VETO-01 已落档 decisions
   - 测试 19/19 全绿（原 14 + T4/T5/T8/T12/T13）
   - claude 审核 4 P0 中 2 采纳 2 驳回（fs.os 误报，实测 `fs.os is os=True`）——不盲从审核，逐项实证
3. **M1 已部署**（2026-08-31 07:30 UTC）：rsync 到 `~/.hermes/plugins/fact-infra/`，md5 三文件一致，安装副本冒烟 5/5 通过。**新工具面须新会话生效**（15 工具：14+rebind）
4. 环境：pytest 已装（/usr/lib）；relay `morecode-relay.py` 已修（read1 透传防 SSE 饿死）需随容器重启重拉；codex/claude CLI 配置见 memory

## 未做 / 等待中

- **M2 未开工**（~2 天）：goals/events 表 + user_version 迁移（§3/§4）+ 5 新工具 + status/query/index 改造 + 回填脚本 `scripts/backfill_registry.py`（预览→Q 逐项确认→执行；基建目录候选不预设排除）
- **M3 未开工**（~半天）：archive v2 + init 改造（project_type 必填）+ rebind 再激活扩展 + stale 14d 提示 + resume skill 补步骤（K5：改 q-hf profile 的 research-project-resume，交付单列）+ 部署同步
- M2 开工方式：沿用三代理流水线（codex 写→claude 审→Adai 裁定终验）或纯 codex 执行，Q 选

## 约束（不要违反）

- 回填/归档 mv 一律"预览 → Q 逐项确认 → 执行"，脚本只预览、判断由 Q 完成
- 迁移安全网：备份 → 迁移 → 校验行数 → 确认（cb1e30 B8）
- 不做 daemon/watchdog（DAEMON-VETO-01）；不引入 busy_timeout=5000（R3 修正案）
- 每里程碑一个 commit + installed/repo md5 一致验收；写码 TDD（pytest）
- 不 git push（GitHub 推送是 M3 之后的动作）

## 新会话第一步

1. 验证新工具面生效：调 fact_rebind 或 fact_index 看 path_ok 字段
2. Q 指令开工 M2 → 按技术方案 §10 里程碑映射执行（先 goals/events DDL + 迁移，测试先行）
3. 回填预览时：基建目录（mihomo-mcp/reviewer-workflow 等）单列候选供 Q 逐项定

## 关键路径

- 两方案：`docs/product-plan-v2-20260830.md`（v1.2）+ `docs/tech-plan-v2-20260831.md`
- 仓库：`/workspace/projects/fact-infra-plugin/`（真源）；安装副本 `~/.hermes/plugins/fact-infra/`
- 中央库：`~/.hermes/fact-index.db`（registry 5 行，multiparticle-sim 已修活）；项目库 5 个 fact.db
- fact 账：16 tasks（14 closed/2 open: #14 M2M3、部署后验证）+ 87 decisions + EXP #1（M1 流水线 conclude）
