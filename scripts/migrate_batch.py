#!/usr/bin/env python3
"""M2 批量迁移器（2026-08-31）：对指定项目库做 dry→real 两步迁移。

用法:
  python3 scripts/migrate_batch.py dry   <slug>|<path> ...
  python3 scripts/migrate_batch.py real  <slug>|<path> ...
  python3 scripts/migrate_batch.py all   <slug>|<path> ...   # dry 全过才 real

每个项目: dry = 副本(SQLite backup API)迁移演练; real = 真实迁移(.pre-v2.bak 自动)。
报告行数守卫 + goals/events 空表 + .bak 生成。
"""
import shutil
import sqlite3
import sys
from pathlib import Path

REPO = Path("/workspace/projects/fact-infra-plugin")
sys.path.insert(0, str(REPO))
from plugin import fact_store  # noqa: E402

ROOT = Path("/workspace/projects")


def resolve(target: str) -> Path:
    p = Path(target)
    if p.is_absolute():
        return p
    return ROOT / target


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
    print(f"  [{label}] uv={uv} counts={counts} goals={goals} events={events} v2={'goals' in tables}")
    return uv, counts


def dry_run(pdir: Path) -> bool:
    db = pdir / "fact.db"
    if not db.exists():
        print(f"  !! 无 fact.db: {pdir}")
        return False
    tmp = Path("/tmp/migrate-pilot") / pdir.name
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    src = sqlite3.connect(str(db))
    dst = sqlite3.connect(str(tmp / "fact.db"))
    src.backup(dst)
    dst.close()
    src.close()
    before = report(str(tmp / "fact.db"), "copy-before")
    fact_store.init_project_db(str(tmp), pdir.name)
    after = report(str(tmp / "fact.db"), "copy-after ")
    ok = after[0] == 2 and before[1] == after[1]
    bak = tmp / "fact.db.pre-v2.bak"
    ok = ok and bak.exists() and bak.stat().st_size > 0
    print(f"  dry: {'OK' if ok else 'FAIL'}")
    return ok


def real_run(pdir: Path) -> bool:
    db = pdir / "fact.db"
    before = report(str(db), "real-before")
    fact_store.init_project_db(str(pdir), pdir.name)
    after = report(str(db), "real-after ")
    ok = after[0] == 2 and before[1] == after[1]
    bak = Path(str(db) + ".pre-v2.bak")
    ok = ok and bak.exists() and bak.stat().st_size > 0
    print(f"  real: {'OK' if ok else 'FAIL'} (.bak 在位)" )
    return ok


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    mode = sys.argv[1]
    targets = sys.argv[2:]
    if mode not in ("dry", "real", "all"):
        print(f"未知 mode: {mode}")
        return 2
    rc = 0
    for t in targets:
        pdir = resolve(t).resolve()
        print(f"=== {pdir.relative_to(ROOT) if pdir.is_relative_to(ROOT) else pdir} ===")
        if mode == "dry":
            ok = dry_run(pdir)
        elif mode == "real":
            ok = real_run(pdir)
        else:  # all
            ok = dry_run(pdir) and real_run(pdir)
        if not ok:
            rc = 1
            print(f"  !! {pdir.name} 失败")
    return rc


if __name__ == "__main__":
    sys.exit(main())
