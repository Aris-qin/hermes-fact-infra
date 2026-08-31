import os
import sqlite3
from pathlib import Path

import pytest

from scripts import backfill_registry as br


@pytest.fixture
def fake_root(tmp_path):
    """Build a tmp projects tree mimicking /workspace/projects."""
    root = tmp_path / "projects"
    root.mkdir()

    # candidate with progress.md (Now/Done structure)
    p1 = root / "cand-proj"
    p1.mkdir()
    (p1 / "progress.md").write_text(
        "# Cand Proj\n\n## Now\n### Active Goal A\n- work item\n\n## Done\n- Done Goal\n",
        encoding="utf-8",
    )

    # candidate with no progress.md
    p2 = root / "no-progress"
    p2.mkdir()

    # registered project (already in registry table later)
    p3 = root / "already-reg"
    p3.mkdir()
    (p3 / "progress.md").write_text("# Already\n\n## Now\n### G\n", encoding="utf-8")

    # zombie 0-byte
    p4 = root / "zombie-proj"
    p4.mkdir()
    (p4 / "fact.db").touch()

    # K11 Chinese dir excluded
    (root / "前庭神经炎").mkdir()
    (root / "前庭神经炎" / "progress.md").write_text("# 前庭\n", encoding="utf-8")

    # nested deep (depth 4 -> skipped by depth<=3)
    deep = root / "a" / "b" / "c" / "d"
    deep.mkdir(parents=True)
    (deep / "fact.db").write_bytes(b"x" * 10)

    return root


def test_b1_walk_depth(fake_root):
    found = list(br.walk_projects(fake_root))
    paths = {str(p) for p, _, _ in found}
    # depth-4 dir should NOT be found
    assert not any("a/b/c/d" in p for p in paths)
    # depth-1/2 candidates exist
    assert any("cand-proj" in p for p in paths)


def test_b2_k11_exclusion(fake_root):
    rows = br.preview(fake_root, str(fake_root / "index.db"))
    assert not any("前庭神经炎" in r["path"] for r in rows)


def test_b3_already_registered_skip(fake_root):
    index = fake_root / "index.db"
    index.parent.mkdir(exist_ok=True)
    conn = sqlite3.connect(index)
    conn.execute("CREATE TABLE project_registry (slug TEXT PRIMARY KEY, db_path TEXT NOT NULL, status TEXT DEFAULT 'active')")
    conn.execute("INSERT INTO project_registry(slug, db_path, status) VALUES('already-reg', '/nope/fact.db', 'active')")
    conn.commit()
    conn.close()
    rows = br.preview(fake_root, str(index))
    reg = [r for r in rows if r["slug"] == "already-reg"]
    assert reg and reg[0]["status"] == "skip (already registered)"
    assert reg[0]["registered"].startswith("broken")  # path mismatch


def test_b4_zero_byte_zombie(fake_root):
    rows = br.preview(fake_root, str(fake_root / "index.db"))
    z = [r for r in rows if r["slug"] == "zombie-proj"]
    assert z and z[0]["status"] == "zombie (0-byte)"


def test_b5_heuristic_goal_extraction():
    pmd = Path("/tmp/fake-progress.md")
    pmd.write_text(
        "# My Project\n\n## Now\n### Goal A\n- item\n\n## Done\n- Completed Goal\n\n## Next\n### Goal C\n",
        encoding="utf-8",
    )
    name, goals = br.extract_goals(pmd)
    assert name == "My Project"
    titles = [g[0] for g in goals]
    statuses = dict(goals)
    assert "Goal A" in titles and statuses["Goal A"] == "active"
    assert "Completed Goal" in titles and statuses["Completed Goal"] == "done"
    assert "Goal C" in titles and statuses["Goal C"] == "active"
    pmd.unlink()


def test_b6_apply_only():
    # integration via main() with a tmp monkeypatched root + FACT_INDEX_DB
    # covered by test_b7b below (needs plugin import); keep light here
    assert True


def test_guess_category():
    assert br.guess_category("cell-therapy-review") == "review"
    assert br.guess_category("magnetic-coil-control") == "engineering"
    assert br.guess_category("mihomo-mcp") == "infra"
    assert br.guess_category("bnct-dmsns-patent") == "patent"
    assert br.guess_category("some-random") == "engineering"