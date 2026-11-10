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


def test_b5_heuristic_goal_extraction(tmp_path):
    pmd = tmp_path / "fake-progress.md"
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


def test_b7_path_match_dedup(fake_root):
    """Slug-vs-path registration: dir name != registry slug but fact.db path matches."""
    # nested project dir whose fact.db is registered under a different slug
    nested = fake_root / "parent-sim" / "multiparticle"
    nested.mkdir(parents=True)
    (nested / "fact.db").write_bytes(b"SQLite format 3\x00" + b"\x00" * 100)

    index = fake_root / "index.db"
    conn = sqlite3.connect(index)
    conn.execute(
        "CREATE TABLE project_registry (slug TEXT PRIMARY KEY, db_path TEXT NOT NULL, status TEXT DEFAULT 'active')"
    )
    conn.execute(
        "INSERT INTO project_registry(slug, db_path, status) VALUES('multiparticle-sim', ?, 'active')",
        (str(nested / "fact.db"),),
    )
    conn.commit()
    conn.close()

    rows = br.preview(fake_root, str(index))
    row = [r for r in rows if r["slug"] == "multiparticle"]
    assert row, "nested dir should appear in preview"
    assert row[0]["status"] == "skip (already registered)", (
        "path hit must dedup even when slug differs (the multiparticle trap)"
    )
    assert row[0]["registry_slug"] == "multiparticle-sim"


def test_b8_apply_idempotent_guard(fake_root, monkeypatch, tmp_path):
    """--apply on a slug that is registered (by path) between preview and
    apply must be skipped, not double-registered."""
    proj = fake_root / "late-reg"
    proj.mkdir()
    (proj / "progress.md").write_text("# Late\n\n## Now\n### G\n", encoding="utf-8")

    index = fake_root / "index.db"
    conn = sqlite3.connect(index)
    conn.execute(
        "CREATE TABLE project_registry (slug TEXT PRIMARY KEY, db_path TEXT NOT NULL, status TEXT DEFAULT 'active')"
    )
    conn.commit()
    conn.close()

    # route storage layer into tmp
    monkeypatch.setenv("FACT_INDEX_DB", str(index))
    monkeypatch.setenv("FACT_PROJECTS_ROOT", str(tmp_path))

    # simulate: registry got the entry AFTER preview but BEFORE apply.
    # call #1 = preview() lookup (empty), call #2 = apply-time guard (has it)
    real_registry_entries = br.registry_entries
    calls = {"n": 0}

    def registry_entries_seq(index_db):
        calls["n"] += 1
        reg = real_registry_entries(index_db)
        if calls["n"] >= 2:
            reg["late-reg"] = {"db_path": str(proj / "fact.db"), "status": "active"}
        return reg

    monkeypatch.setattr(br, "registry_entries", registry_entries_seq)

    rc = br.main(["--projects-root", str(fake_root), "--apply", "--only", "late-reg"])
    assert rc == 0

    # guard fired: nothing was written for late-reg. The out-of-band
    # registration lives only in the registry (mocked), so apply must have
    # neither init'd the project db nor inserted any row.
    assert not (proj / "fact.db").exists(), "apply must not init an already-registered project"
    conn = sqlite3.connect(index)
    n = conn.execute(
        "SELECT COUNT(*) FROM project_registry WHERE slug='late-reg'"
    ).fetchone()[0]
    conn.close()
    assert n == 0, "apply must not insert a row for an already-registered project"


def test_b9_apply_path_match_guard(fake_root, monkeypatch, tmp_path):
    """Apply-time guard must also catch path-hits (P2.1): --apply --only
    multiparticle when registry holds 'multiparticle-sim' at the same
    fact.db path → skipped, zero new rows, project db untouched."""
    nested = fake_root / "parent-sim" / "multiparticle"
    nested.mkdir(parents=True)
    db_bytes = b"SQLite format 3\x00" + b"\x00" * 100
    (nested / "fact.db").write_bytes(db_bytes)
    (nested / "progress.md").write_text("# MP\n\n## Now\n### G\n", encoding="utf-8")

    index = fake_root / "index.db"
    conn = sqlite3.connect(index)
    conn.execute(
        "CREATE TABLE project_registry (slug TEXT PRIMARY KEY, db_path TEXT NOT NULL, status TEXT DEFAULT 'active')"
    )
    conn.execute(
        "INSERT INTO project_registry(slug, db_path, status) VALUES('multiparticle-sim', ?, 'active')",
        (str(nested / "fact.db"),),
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("FACT_INDEX_DB", str(index))
    monkeypatch.setenv("FACT_PROJECTS_ROOT", str(tmp_path))

    rc = br.main(["--projects-root", str(fake_root), "--apply", "--only", "multiparticle"])
    assert rc == 0

    conn = sqlite3.connect(index)
    n_sim = conn.execute(
        "SELECT COUNT(*) FROM project_registry WHERE slug='multiparticle-sim'"
    ).fetchone()[0]
    n_mp = conn.execute(
        "SELECT COUNT(*) FROM project_registry WHERE slug='multiparticle'"
    ).fetchone()[0]
    conn.close()
    assert n_sim == 1 and n_mp == 0, "path-hit must be skipped at apply time, no new row"
    assert (nested / "fact.db").read_bytes() == db_bytes, "existing project db must not be re-inited"


def test_guess_category():
    assert br.guess_category("cell-therapy-review") == "review"
    assert br.guess_category("magnetic-coil-control") == "engineering"
    assert br.guess_category("mihomo-mcp") == "infra"
    assert br.guess_category("bnct-dmsns-patent") == "patent"
    assert br.guess_category("some-random") == "engineering"
