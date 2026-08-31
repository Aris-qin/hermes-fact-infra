#!/usr/bin/env python3
"""M2 backfill script for fact-infra.

Scans /workspace/projects/ for directory-based projects that don't yet have a
fact.db, previews them (--dry-run, default), and after Q confirms, registers
them + seeds goals from progress.md via the fact-infra plugin's storage layer.

Safety model (Q 2026-08-31):
  - preview-only by default; --apply writes
  - "预览 → Q 逐项确认 → 执行" — this script only previews + executes;
    the human decides which slugs go in
  - Chinese directory names are excluded per K11 (decision recorded)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SKIP_DIRS = {"_archive", "已完成归档", "_template", "_corpus", "fact-infra-plugin"}
K11_CHINESE_DIRS = {"前庭神经炎", "投稿AR预测模型", "过敏原检测", "鼻气道自动重建"}

CATEGORY_KEYWORDS = [
    (("review", "literature", "调研"), "review"),
    (("patent", "专利"), "patent"),
    (("grant", "nsfc", "基金"), "grant"),
    (("paper", "manuscript", "投稿"), "paper"),
    (("revision", "修回"), "revision"),
    (("clinical",), "clinical"),
    (("coil", "liposome", "magnetic"), "engineering"),
    (("fact-infra", "mcp", "tool"), "infra"),
]

H2_ACTIVE = ("now", "current", "in progress", "进行中", "当前")
H2_BACKLOG = ("next", "next steps", "todo", "待办", "下一步")
H2_DONE = ("done", "done recently", "completed", "完成")


def guess_category(name: str) -> str:
    low = name.lower()
    for keywords, cat in CATEGORY_KEYWORDS:
        if any(k in low for k in keywords):
            return cat
    return "engineering"


def progress_status(pmd_path: Path) -> str:
    if not pmd_path.exists():
        return "✗"
    size = pmd_path.stat().st_size
    return "✓" if size > 100 else "empty"


def is_chinese_dir(name: str) -> bool:
    return name in K11_CHINESE_DIRS


def walk_projects(root: Path, max_depth: int = 3):
    """Yield (project_dir, has_fact_db, is_zombie). depth<=max_depth."""
    root = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root):
        rel = Path(dirpath).relative_to(root)
        depth = len(rel.parts)
        if depth >= max_depth:
            dirnames[:] = []
            continue
        # prune skip dirs (exclude the root itself)
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not is_chinese_dir(d)]
        if depth == 0:
            continue
        fb = os.path.join(dirpath, "fact.db")
        has = os.path.isfile(fb)
        zombie = has and os.path.getsize(fb) == 0
        if has or progress_status(Path(dirpath) / "progress.md") != "✗":
            yield Path(dirpath), has, zombie


def registry_entries(index_db: str) -> dict:
    if not os.path.exists(index_db):
        return {}
    conn = sqlite3.connect(index_db)
    try:
        rows = conn.execute("SELECT slug, db_path, status FROM project_registry").fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        conn.close()
    return {r[0]: {"db_path": r[1], "status": r[2]} for r in rows}


def _resolve(p: Path) -> str:
    """Canonical path for db_path comparison.

    resolve() (symlink-following) is intentional and applied to BOTH sides
    of the comparison — scanned dir and registry db_path — so a symlinked
    project and its real path always compare equal (claude audit P1.1
    flagged a false-negative here, but the repro was wrong: with both
    sides canonicalized there is no mismatch to resolve).
    """
    return str(p.resolve())


def find_registered(reg: dict, slug: str, pdir: Path) -> tuple | None:
    """Match a scanned project dir against the central registry.

    Two-way match (fixes the multiparticle trap, 2026-08-31):
      1. slug hit — dir name equals a registered slug
      2. path hit — dir's fact.db path equals a registered db_path
        (e.g. magnetic-coil-sim/multiparticle registered as 'multiparticle-sim')
    Returns (slug, entry) when matched, else None.
    """
    if slug in reg:
        return slug, reg[slug]
    db = _resolve(pdir / "fact.db")
    for rslug, entry in reg.items():
        if entry.get("db_path") and _resolve(Path(entry["db_path"])) == db:
            return rslug, entry
    return None


def preview(projects_root: Path, index_db: str) -> list:
    """Return list of dicts for the preview table."""
    reg = registry_entries(index_db)
    rows = []
    for pdir, has, zombie in walk_projects(projects_root):
        slug = pdir.name
        pmd = pdir / "progress.md"
        pm = progress_status(pmd)
        cat = guess_category(slug)
        hit = find_registered(reg, slug, pdir)
        if hit:
            rslug, entry = hit
            path_ok = os.path.exists(entry["db_path"])
            reg_status = "yes (archived)" if entry["status"] == "archived" else "yes (active)"
            if not path_ok:
                reg_status = "broken (path mismatch)"
            status = "skip (already registered)"
            rows.append({
                "path": str(pdir), "slug": slug, "registry_slug": rslug, "category": cat,
                "progress": pm, "registered": reg_status, "status": status, "zombie": zombie,
            })
            continue
        if zombie:
            rows.append({
                "path": str(pdir), "slug": slug, "category": cat, "progress": pm,
                "registered": "no", "status": "zombie (0-byte)", "zombie": True,
            })
            continue
        rows.append({
            "path": str(pdir), "slug": slug, "category": cat, "progress": pm,
            "registered": "no", "status": "candidate", "zombie": False,
        })
    return rows


def extract_goals(pmd_path: Path):
    """Parse progress.md into goals list. Returns (name, [(title,status)])."""
    if not pmd_path.exists():
        return None, []
    text = pmd_path.read_text(encoding="utf-8", errors="replace")
    name = None
    m = re.search(r"^#\s+(.+)$", text, re.M)
    if m:
        name = m.group(1).strip()
    goals = []
    # split into H2 sections
    parts = re.split(r"^##\s+(.+)$", text, flags=re.M)
    # parts alternates: pre, h2title, sectionbody, h2title2, ...
    for i in range(1, len(parts) - 1, 2):
        h2 = parts[i].strip().lower()
        body = parts[i + 1]
        if any(k in h2 for k in H2_ACTIVE):
            status = "active"
        elif any(k in h2 for k in H2_BACKLOG):
            status = "active"
        elif any(k in h2 for k in H2_DONE):
            status = "done"
        else:
            status = "active"
        # first H3 or bullet under section = goal title
        m3 = re.search(r"^###\s+(.+)$", body, re.M)
        mull = re.search(r"^[-*]\s+(.+)$", body, re.M)
        if m3:
            title = m3.group(1).strip()
        elif mull:
            title = mull.group(1).strip()
        else:
            title = h2
        if title and title not in {g[0] for g in goals}:
            goals.append((title, status))
    return name, goals


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------


def init_project(pdir: Path, slug: str, name: str, fact_store) -> str:
    """Init a project db + register in central index. Returns db_path.

    Delegates to fact_store.ensure_project (idempotent init + registry
    upsert) per tech-plan §7 — the previously hand-rolled duplicate of
    that logic was removed 2026-08-31 (audit follow-up).
    """
    return fact_store.ensure_project(str(pdir), slug, name or slug)


def seed_goals(db_path: str, goals: list, fact_store) -> None:
    """Insert backfilled goals (origin='backfilled', done_criteria NULL).

    Idempotent (claude audit P2.2): goals.title has no UNIQUE constraint,
    so re-running apply on the same project would duplicate rows — skip
    titles already present instead.
    """
    existing = {r["title"] for r in fact_store._rows(db_path, "SELECT title FROM goals")}
    for title, status in goals:
        if title in existing:
            continue
        fact_store._exec(
            db_path,
            "INSERT INTO goals(title, status, origin, done_criteria) VALUES(?,?, 'backfilled', NULL)",
            (title, status),
        )


def archive_slug(slug: str, db_path: str, fact_store) -> None:
    idx = fact_store.central_db_path()
    fact_store._exec(idx, "UPDATE project_registry SET status='archived', archived_at=?, updated_at=? WHERE slug=?",
                     (fact_store.now_iso(), fact_store.now_iso(), slug))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="fact-infra M2 backfill registry")
    ap.add_argument("--projects-root", default="/workspace/projects",
                    help="scan root (default: /workspace/projects)")
    ap.add_argument("--apply", action="store_true", help="write (default: dry-run preview)")
    ap.add_argument("--only", default="", help="comma-separated slugs to restrict scope (required for --apply)")
    ap.add_argument("--archive", default="", help="comma-separated slugs to archive after init")
    ap.add_argument("--json", action="store_true", help="machine-readable preview")
    args = ap.parse_args(argv)

    repo_root = Path(__file__).resolve().parent.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    from plugin import fact_store  # noqa: E402  (plugin importable from repo root)

    root = Path(args.projects_root).resolve()
    if not root.exists():
        print(f"ERROR: projects root not found: {root}", file=sys.stderr)
        return 2

    rows = preview(root, fact_store.central_db_path())

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0

    # ---- preview table ----
    if not args.apply:
        print("=" * 100)
        print("backfill preview (dry-run)")
        print("=" * 100)
        cand = [r for r in rows if r["status"] == "candidate"]
        skips = [r for r in rows if r["status"] != "candidate"]
        print(f"candidates: {len(cand)}   skips: {len(skips)}")
        print()
        print("| 路径 | 建议 slug | 注册名(match) | 建议 category | progress.md | 已注册 | 状态 |")
        print("|---|---|---|---|---|---|---|")
        for r in rows:
            m = r.get("registry_slug", "—")
            print(f"| {r['path']} | {r['slug']} | {m} | {r['category']} | {r['progress']} | {r['registered']} | {r['status']} |")
        print()
        print("K11: 中文目录排除（不显示）: " + ", ".join(sorted(K11_CHINESE_DIRS)))
        print("提示: 预览只读。确认后运行 --apply --only slug1,slug2")
        return 0

    # ---- apply ----
    only = [s.strip() for s in args.only.split(",") if s.strip()]
    if not only:
        print("ERROR: --apply 需要 --only slug1,slug2", file=sys.stderr)
        return 2
    archive_set = {s.strip() for s in args.archive.split(",") if s.strip()}

    done, skipped, failed = [], [], []
    for r in rows:
        if r["slug"] not in only:
            continue
        if r["status"] != "candidate":
            skipped.append((r["slug"], r["status"]))
            continue
        # idempotence guard (claude audit P1.2): re-read registry for EVERY
        # slug — an earlier slug in this batch may have just written a path
        # that collides (two nested dirs, same fact.db), which a pre-loop
        # snapshot would miss
        reg = registry_entries(fact_store.central_db_path())
        still = find_registered(reg, r["slug"], Path(r["path"]))
        if still:
            skipped.append((r["slug"], f"skip (already registered as {still[0]})"))
            continue
        pdir = Path(r["path"])
        try:
            pmd = pdir / "progress.md"
            name, goals = extract_goals(pmd)
            db_path = init_project(pdir, r["slug"], name or r["slug"], fact_store)
            if goals:
                seed_goals(db_path, goals, fact_store)
            if r["slug"] in archive_set:
                archive_slug(r["slug"], db_path, fact_store)
            done.append(r["slug"])
            print(f"OK  {r['slug']}  goals={len(goals)}  archived={r['slug'] in archive_set}")
        except Exception as exc:
            failed.append((r["slug"], str(exc)))
            print(f"ERR {r['slug']}: {exc}", file=sys.stderr)
    print()
    print(f"done: {len(done)}  skipped: {len(skipped)}  failed: {len(failed)}")
    for s, why in skipped:
        print(f"  skip {s}: {why}")
    for s, why in failed:
        print(f"  FAIL {s}: {why}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())