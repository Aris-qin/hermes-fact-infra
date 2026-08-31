# fact-infra M2 容器重启恢复 + audit 仍卡（2026-08-31 13:30 UTC）

> Q 说 morecode 上游已恢复，但实测 claude 长 prompt 仍 SSE 卡死（容器重启后 + upstream 200）。

## 容器重启实际情况

容器**真的**重启了：
- HEAD 从 `848cc09`（之前的 Q 挂起点）→ detached at `a7eb242`
- `m2-claude-audit-A-prompt.md`丢失 → 已重建
- 多个 state 文档（m2-inflight/m2-paused/claude-final/claude-stuck/m2-audit-wrap）丢失
- commit 链 `848cc09 / b866a1c / 9659daa / cf8c2b4 / f144099` 丢失（ref 未持久化）

修复：`git checkout -B master a7eb242` 把 master 重置回 a7eb242。

## 容器重启后 claude 审计实测（A9-A12，4 次）

| 试次 | 结果 |
|---|---|
| A9 | claude 长 prompt，0 输出 4 分钟 |
| A10 | 短 prompt + 让 claude 读 audit 文件，0 输出 4 分钟 |
| A11 | stdin 报错（需 -p） |
| A12 | 重建 audit prompt + 长 prompt，relay log 112 次 v1/messages POST，claude retry loop 卡死 |

### 关键观察

- claude **进程 14 线程正常工作**
- claude **发出 110+ 次 POST /v1/messages 请求**
- upstream **返回 200 或 502 交替**
- 但 claude **stdout 始终 0 字节**（写到 docs/claude-audit-A12-run-20260831.log 的 fd 1）
- claude 内部 session tasks 目录**为空**（无持久化消息）
- 状态：`Stream closed` + `BrokenPipeError` / `ConnectionResetError`

**结论**：claude SDK 的 streaming retry 逻辑在长 prompt + 上游不稳定情况下死循环。即使上游全 200，claude 仍卡死。

## 当前状态

- HEAD: `a7eb242` (master)
- M2 子项 A: ✅ 完成（27/27 绿，commit 已固化）
- claude 独立审核: ❌ 不可行（4 次实测）
- codex audit: ⚠️ 部分产出（27/27 + 读全文 + grep，但 P0/P1 未输出）

## 决策

按 Q 拍"继续后续的任务"，跳 claude 审计，直接启 codex Prompt B（4 工具 + status/query 改造）。

预期：
- codex 写工具层代码（§6.1-6.4 + §6.7/§6.8）
- 跑 pytest，27/27 + 新增 T9/T10 通过
- 接下来 codex Prompt C（backfill 脚本）
- 最后 Adai 业务阶段（5 活跃库迁移、9 新库建库、mihomo 归档、reviewer mv）