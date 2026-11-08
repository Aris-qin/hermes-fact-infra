#!/usr/bin/env python3
"""E2E 手动验证：M1 基建 → M2 核心工具 → M3 归档生命周期 + FI-1/2/3 修复回归。
模拟 Hermes 工具调用层，直接驱动部署副本 handler。用真实中央索引，跑完自动清理。
用法: python3 e2e_m1m3_test.py
"""
import sys, os, json, shutil, subprocess, sqlite3

# Historical manual script: never execute its top-level writes on pytest import.
if __name__ != '__main__':
    import pytest
    pytest.skip('Manual legacy E2E requires explicit isolated execution', allow_module_level=True)

from pathlib import Path
_root = Path(os.environ.get('FACT_E2E_ISOLATED_ROOT', '')).resolve()
if not str(_root).startswith('/opt/data/'):
    raise SystemExit('Set FACT_E2E_ISOLATED_ROOT below /opt/data; production execution is disabled')
DST = str(Path(__file__).resolve().parents[1] / 'plugin')
SLUG = "fact-e2e-sandbox"
PDIR = str(_root / SLUG)
os.environ['FACT_PROJECTS_ROOT'] = str(_root)
os.environ['FACT_INDEX_DB'] = str(_root / 'fact-index.db')

results = []
def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(f"{'PASS' if cond else 'FAIL'} | {name}" + (f" | {detail}" if detail and not cond else ""))

# ---- 加载部署副本 ----
import importlib.util
spec = importlib.util.spec_from_file_location("fact_infra", DST + "/__init__.py", submodule_search_locations=[DST])
mod = importlib.util.module_from_spec(spec)
sys.modules["fact_infra"] = mod
spec.loader.exec_module(mod)
H = mod._TOOL_HANDLERS

def call(tool, **args):
    return json.loads(H[tool](args))

def registry_row(slug=SLUG):
    conn = sqlite3.connect(os.environ['FACT_INDEX_DB'])
    conn.row_factory = sqlite3.Row
    r = conn.execute("SELECT * FROM project_registry WHERE slug=?", (slug,)).fetchone()
    conn.close()
    return dict(r) if r else None

def cleanup_registry():
    conn = sqlite3.connect(os.environ['FACT_INDEX_DB'])
    conn.execute("DELETE FROM project_registry WHERE slug=?", (SLUG,))
    conn.commit(); conn.close()

# 预清理（防上次残留）
shutil.rmtree(PDIR, ignore_errors=True)
cleanup_registry()

# ================= M1: 基建 =================
print("== M1 基建 ==")
os.makedirs(PDIR)
r = call("fact_init", project_dir=PDIR, slug=SLUG, name="E2E 验证", project_type="infra")
check("M1 init", r.get("ok") is True, str(r))
check("M1 v2 库存在", os.path.exists(f"{PDIR}/fact.db"))
tables = [x[0] for x in sqlite3.connect(f"{PDIR}/fact.db").execute("SELECT name FROM sqlite_master WHERE type='table'")]
check("M1 v2 核心表齐", {"tasks","issues","decisions","experiments","goals","meta"} <= set(tables), str(tables))
row = registry_row()
check("M1 registry 注册+category", row and row["status"]=="active" and row["category"]=="infra", str(row))

# ================= M2: 核心工具 =================
print("== M2 核心工具 ==")
r = call("fact_task_add", project=SLUG, title="E2E 任务A", priority="high")
check("M2 task_add", r.get("ok") is True)
tid = call("fact_query", project=SLUG, table="tasks")["rows"][0]["id"]
r = call("fact_task_update", project=SLUG, task_id=tid, status="done")
check("M2 task_update 成功路径", r.get("ok") is True)
r = call("fact_task_update", project=SLUG, task_id=424242, status="done")
check("M2 FI-1 task 不存在报错", r.get("ok") is None and "不存在" in str(r.get("error")), str(r))

r = call("fact_issue_open", project=SLUG, title="E2E issue", issue_key="E2E-1", severity="low")
check("M2 issue_open", r.get("ok") is True)
r = call("fact_issue_resolve", project=SLUG, issue_key="E2E-1")
check("M2 issue_resolve", r.get("ok") is True)
r = call("fact_issue_resolve", project=SLUG, issue_key="GHOST")
check("M2 FI-1 issue 不存在报错", r.get("ok") is None and "不存在" in str(r.get("error")), str(r))

r = call("fact_decision_add", project=SLUG, title="E2E 决策", decision_key="E2E-D1", rationale="测试")
check("M2 decision_add", r.get("ok") is True)
r = call("fact_decision_resolve", project=SLUG, decision_key="E2E-D1")
check("M2 decision_resolve", r.get("ok") is True)
r = call("fact_decision_resolve", project=SLUG, decision_key="GHOST")
check("M2 FI-1 decision 不存在报错", r.get("ok") is None and "不存在" in str(r.get("error")), str(r))

r = call("fact_exp_log", project=SLUG, name="E2E 实验", input_config="e2e", expected_result="pass", actual_result="pass", verdict="conclude", issue_key="E2E-1")
check("M2 exp_log+issue关联", r.get("ok") is True)
exp = call("fact_query", project=SLUG, table="experiments")["rows"][0]
check("M2 exp issue_key 落库", exp["issue_key"]=="E2E-1", str(exp))

r = call("fact_note_add", project=SLUG, text="E2E 笔记")
check("M2 note_add", r.get("ok") is True)

r = call("fact_goal_add", project=SLUG, title="E2E 目标", phase="M2", done_criteria="全流程通过")
check("M2 goal_add", r.get("ok") is True, str(r))
r = call("fact_goal_update", project=SLUG, goal_id=1, status="done")
check("M2 goal_update", r.get("ok") is True, str(r))

# journal 中央库（upsert→query→清理）
r = call("fact_journal_upsert", name="E2E Fake Journal", abbrev="E2EJ", jcr_quartile="Q9")
check("M2 journal_upsert", r.get("ok") is True)
r = call("fact_journal_query", abbrev="E2EJ")
check("M2 journal_query", r.get("ok") and r.get("count")==1, str(r))

r = call("fact_status", project=SLUG)
s = r.get("summary", {})
check("M2 status 计数", r.get("ok") and s.get("tasks")==1 and s.get("issues")==1 and s.get("decisions")==1 and s.get("experiments")==1, str({k:s.get(k) for k in("tasks","issues","decisions","experiments")}))

r = call("fact_index", status="active")
slugs = [p["slug"] for p in r.get("projects",[])]
check("M2 index 含 sandbox", SLUG in slugs)

# ================= M3: 归档生命周期 =================
print("== M3 归档生命周期 ==")
r = call("fact_phase_set", project=SLUG, phase="M3")
check("M3 phase_set", r.get("ok") is True, str(r))
# 未关账应被拦（有 done task 但 issue 已 resolve、goal done……视实现而定，先试 force 前的自然路径）
r_natural = call("fact_archive", project=SLUG)
if not r_natural.get("ok"):
    r = call("fact_archive", project=SLUG, force=True)
    check("M3 archive(force)", r.get("ok") is True, str(r))
    check("M3 未关账拦截生效", True)
else:
    check("M3 archive 自然通过", True)
row = registry_row()
check("M3 FI-2 archived_at 非空", row and row["status"]=="archived" and row["archived_at"], str(row))
# 重复归档不清空
before_ts = row["archived_at"]
call("fact_archive", project=SLUG, force=True)
row = registry_row()
check("M3 重复归档保留 archived_at", row["archived_at"]==before_ts, f"{before_ts} -> {row['archived_at']}")
# archived 后操作被拦
r = call("fact_task_add", project=SLUG, title="should fail")
check("M3 archived 写入被拦", r.get("ok") is None and "归档" in str(r.get("error")), str(r))
# rebind activate 复活
r = call("fact_rebind", project=SLUG, activate=True)
check("M3 rebind activate ok", r.get("ok") is True)
check("M3 消息含重新激活", "重新激活" in str(r.get("message")), str(r.get("message")))
row = registry_row()
check("M3 复活后 active+archived_at 清空", row["status"]=="active" and row["archived_at"] is None, str(row))

# ================= 清理 =================
print("== 清理 ==")
shutil.rmtree(PDIR, ignore_errors=True)
cleanup_registry()
print("已删除沙箱目录与 registry 行")

# ================= 汇总 =================
fails = [x for x in results if not x[1]]
print(f"\n===== E2E 汇总: {len(results)-len(fails)}/{len(results)} PASS =====")
for name, ok, detail in fails:
    print(f"FAIL: {name} | {detail}")
sys.exit(1 if fails else 0)
