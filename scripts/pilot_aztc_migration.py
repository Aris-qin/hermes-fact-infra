#!/usr/bin/env python3
"""M2 试点（2026-08-31, Q：拿一个活跃项目 dry run）：aztc 库 v1→v2 迁移。

modes:
  dry  — 副本演练（SQLite backup API 复制，规避 WAL 丢数据），跑同一迁移代码路径
  real — 真实迁移（.pre-v2.bak 由迁移函数自动创建）
  smoke — 真实迁移后新工具冒烟（seed 1 goal + 1 event + 读回验证）
"""
import shutil
import sqlite3
import sys
from pathlib import Path

REPO = Path("/workspace/projects/fact-infra-plugin")
sys.path.insert(0, str(REPO))
from plugin import fact_store  # noqa: E402

AZTC = Path("/workspace/projects/aztc-carbpolym-revision")
SLUG = "aztc-carbpolym-revision"


def report(db: str, label: str):
    conn = sqlite3.connect(db)
    uv = conn.execute("PRAGMA user_version").fetchone()[0]
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    counts = {
        t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        for t in ("tasks", "decisions", "issues", "experiments") if t in tables
    }
    goals = conn.execute("SELECT COUNT(*) FROM goals").fetchone()[0] if "goals" in tables else None
    events = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] if "events" in tables else None
    conn.close()
    print(f"[{label}] user_version={uv} counts={counts} goals={goals} events={events} "
          f"v2tables={'goals' in tables and 'events' in tables}")
    return uv, counts, goals, events


def make_copy(tmp: Path) -> Path:
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    src = sqlite3.connect(str(AZTC / "fact.db"))
    dst = sqlite3.connect(str(tmp / "fact.db"))
    src.backup(dst)
    dst.close()
    src.close()
    return tmp


mode = sys.argv[1] if len(sys.argv) > 1 else "dry"

if mode == "dry":
    tmp = make_copy(Path("/tmp/m2-pilot"))
    before = report(str(tmp / "fact.db"), "copy-before")
    fact_store.init_project_db(str(tmp), SLUG)
    after = report(str(tmp / "fact.db"), "copy-after ")
    assert after[0] == 2, f"user_version 应为 2, 实际 {after[0]}"
    assert before[1] == after[1], f"行数不一致: {before[1]} -> {after[1]}"
    assert after[2] == 0 and after[3] == 0, "goals/events 应为空表"
    bak = tmp / "fact.db.pre-v2.bak"
    assert bak.exists() and bak.stat().st_size > 0, ".pre-v2.bak 未生成"
    print("DRY-RUN OK: 副本迁移通过（v2 表建立 / 行数守卫 / .bak 生成）")

elif mode == "real":
    before = report(str(AZTC / "fact.db"), "real-before")
    fact_store.init_project_db(str(AZTC), SLUG)
    after = report(str(AZTC / "fact.db"), "real-after ")
    assert after[0] == 2, f"user_version 应为 2, 实际 {after[0]}"
    assert before[1] == after[1], f"行数不一致: {before[1]} -> {after[1]}"
    bak = AZTC / "fact.db.pre-v2.bak"
    assert bak.exists() and bak.stat().st_size > 0, ".pre-v2.bak 未生成"
    print("REAL MIGRATION OK: aztc 库已升 v2（.bak 在位可回滚）")

elif mode == "smoke":
    db = str(AZTC / "fact.db")
    # events 真实 DDL: goal_id / phase / text NOT NULL / refs / created_at
    # 幂等：先清上次冒烟可能的残留
    fact_store._exec(db, "DELETE FROM events WHERE goal_id IN (SELECT id FROM goals WHERE title LIKE '[smoke]%')")
    fact_store._exec(db, "DELETE FROM goals WHERE title LIKE '[smoke]%'")
    fact_store._exec(db, "INSERT INTO goals(title, done_criteria, status, origin) VALUES(?,?,?,?)",
                     ("[smoke] M2 试点验证目标", "本行由 M2 试点脚本写入并删除", "active", "normal"))
    gid = fact_store._rows(db, "SELECT id FROM goals WHERE title LIKE '[smoke]%'")[-1]["id"]
    fact_store._exec(db, "INSERT INTO events(goal_id, phase, text) VALUES(?,?,?)",
                     (gid, "pilot", "M2 试点：goals/events 冒烟写入"))
    ev = fact_store._rows(db, "SELECT COUNT(*) AS n FROM events WHERE goal_id=?", (gid,))[0]["n"]
    g = fact_store._rows(db, "SELECT title, done_criteria, origin FROM goals WHERE id=?", (gid,))[0]
    assert ev == 1 and g["origin"] == "normal" and g["done_criteria"], "冒烟读回校验失败"
    # 清理冒烟数据
    fact_store._exec(db, "DELETE FROM events WHERE goal_id=?", (gid,))
    fact_store._exec(db, "DELETE FROM goals WHERE id=?", (gid,))
    left = fact_store._rows(db, "SELECT COUNT(*) AS n FROM goals WHERE title LIKE '[smoke]%'")[0]["n"]
    assert left == 0, "冒烟数据未清理干净"
    print(f"SMOKE OK: goal(id={gid})+event 写入/读回/清理 全通过，库已还原为冒烟前状态")

else:
    sys.exit(f"未知 mode: {mode}")
