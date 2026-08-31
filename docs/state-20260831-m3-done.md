# fact-infra M3 完成（2026-08-31 18:20 UTC）

> 权威恢复点：M2 真实数据阶段 + M3 代码/审核/部署全部完成。唯一遗留 = 归档演练（需新会话注入 0.3.0 工具面）。
> 前序：docs/state-20260831-realdatadone-m3-running.md（M3 进行中时）。

## M3 完成状态

- **codex(gpt-5.6-sol) 实现**：commit `61823b0`（fact_init project_type / archive v2 / rebind activate / status stale / index 过滤 / ensure_project category）
- **claude code 审核**：AUDIT-VERDICT FAIL（P0:2/P1:2/P2:3）→ Adai 修复 6 项（P0-2 幂等、P1-1 rebind 原子、P1-2 未注册拦截、P2-1 stale 深度、P2-3 空 category；P2-2 SQL false alarm 驳回）+ **补 12 测试**
- **测试**：54/54 全绿（42 基线 + test_m3.py 12 新）
- **部署**：version 0.3.0，md5 三文件一致，tag `m3-archive`(61823b0)
- **category 补写**：中央索引 15 行全部落 category（paper 3 / review 3 / engineering 4 / infra 2 / grant 1 / patent 1 / revision 1）

## 真实数据阶段（M2 收尾，已全完成）
- 5 库 v1→v2 迁移（aztc/coil-control/multiparticle-sim/liposome-sci/fact-infra 自身），.bak 在位
- 10 候选 backfill 注册（active 5 + archived 5），中央索引 15 行

## 交付物单列（K5）
- research-project-resume skill：新增 **Step 7.5 fact stale 交叉核对**（fact_status stale_warning/current_phase/goals/warning 段 → resume 表标 [I] stale/[I] phase 漂移；archived 提示 activate；不刷 last_activity）

## 唯一遗留：M3 归档演练（需新会话）
- 前提：新会话注入 0.3.0 工具面（fact_archive v2 / fact_rebind activate 等）
- 对象：mianshang / sheng-ziran（**先补建 fact.db**，走 fact_init 归档类型）+ 造 open-issue 项目（应拦截）
- 演练点：① archive 自检拦截（open goals/issues 无 force → 拦截）② force 通过 ③ rebind activate 再激活 ④ mihomo-mcp 目录 mv 到 `已完成归档/`（§11 人工项）
- 附：`_archive/` 旧区并入 `已完成归档/`（人工 mv，Q 逐项确认）

## git 状态
- HEAD: `61823b0`（M3 全量），tags: m1-deployed/m2-goals/m2-backfill/m3-archive/v1.1-product-final/v1.2-plans-final
- 未提交：state 文档（本文件）
