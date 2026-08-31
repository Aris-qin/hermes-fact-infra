# fact-infra 真实数据阶段完成 + M3 进行中（2026-08-31 17:40 UTC）

> 恢复点：M2 代码 + 真实数据阶段全部完成；M3 代码由 codex(gpt-5.6-sol) 后台写作中。
> 上次权威恢复点：docs/state-20260831-restart-recovery.md（M2 代码完成时）。

## 已完成（本轮）

### M2 收尾（代码层，全部验证）
- backfill 判重修复 + apply 幂等（commit `21b8e31`）+ claude 独立审核 PASS → 跟进提交 `e443f6a`（42/42 测试）
- 版本 0.2.0，部署到安装副本（md5 验收）
- tag: `m2-goals`(afbb1bc) / `m2-backfill`(e443f6a)

### 真实数据阶段（Q 拍板试点后展开）
- **迁移试点**：aztc-carbpolym-revision 全链路 dry→real→smoke 通过（conclude，实验已入账）
- **批量迁移**：5 库全 uv0→2（aztc / magnetic-coil-control / multiparticle-sim / magnetic-liposome-sci / fact-infra-plugin 自身）
  - 行数守卫全过（fact-infra 88 decisions 一条不丢），.pre-v2.bak 在位
  - 脚本：`scripts/migrate_batch.py`（dry/real/all 三模式），commit `d2a3c3e`
- **backfill 注册**：10 候选全部注册成功
  - active 5：ar-review(4 goals) / ar-thbs1-paper / lipo-degradation / review-ai-fall-elderly / bnct-fe3o4-ba(6 goals)
  - archived 5：acs-nano-lnm-bto / bnct-dmsns-patent(4) / cell-therapy-review / nsfc-egfr / mihomo-mcp(7)
  - 中央索引：active 10 / archived 5，path_ok 全 true
- **遗留 gap**：backfill 注册未写 category 列（预览有建议 category，未落库）——待 M3 后补，Q 可拍板建议值

### Codex 派发（M3 写作）
- 模型持久化：codex → `gpt-5.6-sol`（~/.codex/config.toml）；claude → `claude-opus-4-8-A`（~/.claude/settings.json，已在位）
- M3 prompt：`docs/m3-codex-prompt.md`；运行日志：`docs/m3-codex-run-20260831.log`
- **Codex 正确启动姿势**（踩了 5 次坑后收敛）：
  - 后台进程 `$HOME` = profile home（`.../q-hf/home`），前台 `$HOME` = `/home/hermeswebui` → **必须用绝对路径**
  - codex 完整安装其实在**双份嵌套** npm-global：`.../q-hf/home/.hermes/profiles/q-hf/home/.npm-global/bin/codex`（.local 那个缺 codex-linux-x64）
  - PATH 需含：`.../q-hf/home/.local/bin`(node) + 双份嵌套 npm-global/bin(codex)
  - `MORECODE_API_KEY` = `cat .../q-hf/home/.codex/.morecode_key`
  - codex exec 参数：prompt 是**位置参数**，`-p` = `--profile`（不是 prompt！）；sandbox 用 `workspace-write`
  - 标准命令（后台）：
    ```
    export PATH=".../.local/bin:.../.hermes/profiles/q-hf/home/.npm-global/bin:/usr/local/bin:/usr/bin:/bin"
    export MORECODE_API_KEY="$(cat .../.codex/.morecode_key)"
    codex exec --sandbox workspace-write -C <repo> "<prompt>" > log 2>&1
    ```

## 进行中
- **M3**：codex 后台写作（proc_1ce6dcdf548c）→ 完成后 claude code 独立审核 → Adai 整合部署（version 0.3.0，md5 验收）

## 待办
1. M3 完成后：claude 审核 → 整合 → 部署 → 归档演练（mianshang/sheng-ziran 补建库走全流程）
2. backfill category 补写（建议值供 Q 拍板：ar-thbs1-paper=paper, ar-review=review, lipo-degradation=paper, review-ai-fall-elderly=review, bnct-fe3o4-ba=engineering, acs-nano-lnm-bto=paper, bnct-dmsns-patent=patent, cell-therapy-review=review, nsfc-egfr=grant, mihomo-mcp=infra）
3. resume skill 补 stale 提示步骤（K5，M3 交付物之一）
4. 归档区目录整理：`_archive/` 旧区并入 `已完成归档/`（人工 mv，Q 逐项确认，§11）

## git 状态
- HEAD: `d2a3c3e`（migrate_batch.py）
- 工作树：m3-codex-run 日志 + m3-codex-prompt.md 未提交（等 Codex 完成后一并处理，避免冲突）
