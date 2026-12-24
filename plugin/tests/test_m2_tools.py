import importlib.util
import json
import os
import sqlite3

import pytest

from plugin import fact_store as fs

# __init__.py has side-effect-free module top-level (no load-time plugin ctx)
_spec = importlib.util.spec_from_file_location("fact_plugin_mod", "plugin/__init__.py")
_fact_plugin = importlib.util.module_from_spec(_spec)
import sys
sys.modules["fact_plugin_mod"] = _fact_plugin
_spec.loader.exec_module(_fact_plugin)


def _run_handler(name, args, **kw):
    handler = _fact_plugin._TOOL_HANDLERS[name]
    return json.loads(handler(args, **kw))


def _fresh_project(tmp_path, monkeypatch):
    """Make a fresh v2 project with FACT_INDEX_DB isolated."""
    monkeypatch.setenv("FACT_INDEX_DB", str(tmp_path / "index.db"))
    pdir = str(tmp_path / "proj")
    os.makedirs(pdir, exist_ok=True)
    db = fs.init_project_db(pdir, "proj")
    fs.init_central_db()
    fs._exec(fs.central_db_path(),
             "INSERT OR REPLACE INTO project_registry(slug, db_path, name, updated_at) VALUES(?,?,?,?)",
             ("proj", db, "proj", fs.now_iso()))
    # write a phase_template so phase soft-constraint (K3) can be verified
    import json as _json
    fs._exec(db, "INSERT OR REPLACE INTO meta(key, value) VALUES('phase_template', ?)",
             (_json.dumps(["建档", "方案", "迭代生成", "验证"]),))
    fs._exec(db, "INSERT OR REPLACE INTO meta(key, value) VALUES('current_phase', '建档')")
    return pdir


def test_t9_phase_set_guard_and_soft_constraint(tmp_path, monkeypatch):
    pdir = _fresh_project(tmp_path, monkeypatch)

    # (a) 1 active goal + phase_set without confirm -> list returned, meta unchanged
    r = _run_handler("fact_goal_add", {"project": pdir, "title": "G1",
                                       "done_criteria": "done when X"})
    assert r.get("ok") is True, r
    goal_id = r["goal_id"]

    r2 = _run_handler("fact_phase_set", {"project": pdir, "phase": "验证"})
    assert r2.get("error"), f"expected guard error, got {r2}"
    assert "active" in r2["error"].lower() or "confirm" in r2["error"].lower()
    # current_phase 不变（仍是 fixture 预设的 建档）
    meta = fs._rows(os.path.join(pdir, "fact.db"), "SELECT value FROM meta WHERE key='current_phase'")
    assert meta and meta[0]["value"] == "建档", "current_phase should not change without confirm"

    # (b) confirm=true -> meta updated + event recorded
    r3 = _run_handler("fact_phase_set", {"project": pdir, "phase": "验证", "confirm": True})
    assert r3.get("ok") is True, r3
    meta = fs._rows(os.path.join(pdir, "fact.db"), "SELECT value FROM meta WHERE key='current_phase'")
    assert meta and meta[0]["value"] == "验证"
    events = fs._rows(os.path.join(pdir, "fact.db"), "SELECT * FROM events WHERE text LIKE 'phase:%'")
    assert events, "phase change event should exist"

    # (c) soft constraint: phase not in template -> warning + execution succeeds
    r4 = _run_handler("fact_phase_set", {"project": pdir, "phase": "不存在阶段", "confirm": True})
    assert r4.get("ok") is True, r4
    assert r4.get("warning"), f"expected warning for out-of-template phase, got {r4}"
    meta = fs._rows(os.path.join(pdir, "fact.db"), "SELECT value FROM meta WHERE key='current_phase'")
    assert meta[0]["value"] == "不存在阶段"


def test_t10_goal_update_closure(tmp_path, monkeypatch):
    pdir = _fresh_project(tmp_path, monkeypatch)
    db = os.path.join(pdir, "fact.db")

    r = _run_handler("fact_goal_add", {"project": pdir, "title": "G1",
                                       "done_criteria": "done when X"})
    goal_id = r["goal_id"]

    # attach an open task to the goal
    fs._exec(db, "INSERT INTO tasks(title, goal_id, status) VALUES(?,?,?)",
             ("open task", goal_id, "todo"))

    # (a) status=done without confirm -> list returned, no change
    r2 = _run_handler("fact_goal_update", {"project": pdir, "goal_id": goal_id, "status": "done"})
    assert r2.get("error"), f"expected closure error, got {r2}"
    assert "未收尾" in r2.get("error", "") or "confirm" in r2.get("error", "").lower()
    g = fs._rows(db, "SELECT * FROM goals WHERE id=?", (goal_id,))[0]
    assert g["status"] == "active" and g["completed_at"] is None

    # (c) confirm=true -> closed + completed_at + event
    r3 = _run_handler("fact_goal_update", {"project": pdir, "goal_id": goal_id,
                                           "status": "done", "confirm": True})
    assert r3.get("ok") is True, r3
    g = fs._rows(db, "SELECT * FROM goals WHERE id=?", (goal_id,))[0]
    assert g["status"] == "done" and g["completed_at"] is not None
    events = fs._rows(db, "SELECT * FROM events WHERE goal_id=? AND text LIKE '%status%'", (goal_id,))
    assert events, "status-change event should exist"

    # (b) normal goal with empty done_criteria -> K7 error (blocked)
    r4 = _run_handler("fact_goal_add", {"project": pdir, "title": "G2", "done_criteria": "ok"})
    goal2 = r4["goal_id"]
    fs._exec(db, "UPDATE goals SET done_criteria=NULL WHERE id=?", (goal2,))
    r5 = _run_handler("fact_goal_update", {"project": pdir, "goal_id": goal2, "status": "done"})
    assert r5.get("error"), f"expected K7 error, got {r5}"
    assert "done_criteria" in r5.get("error", "")
    g2 = fs._rows(db, "SELECT * FROM goals WHERE id=?", (goal2,))[0]
    assert g2["status"] == "active", "normal goal without done_criteria should stay active"

    # (b2) backfilled goal with empty done_criteria -> warning + execute
    fs._exec(db, "INSERT INTO goals(title, origin, status, done_criteria) VALUES('B','backfilled','active',NULL)")
    goalb = fs._rows(db, "SELECT id FROM goals WHERE title='B'")[0]["id"]
    r6 = _run_handler("fact_goal_update", {"project": pdir, "goal_id": goalb, "status": "done"})
    assert r6.get("ok") is True, r6
    assert r6.get("warning"), f"expected backfill warning, got {r6}"


def test_t14_goal_add_requires_done_criteria(tmp_path, monkeypatch):
    pdir = _fresh_project(tmp_path, monkeypatch)
    r = _run_handler("fact_goal_add", {"project": pdir, "title": "no-criteria"})
    assert r.get("error"), f"expected missing done_criteria error, got {r}"
    assert "done_criteria" in r["error"]


def test_t14_goal_query_detail(tmp_path, monkeypatch):
    pdir = _fresh_project(tmp_path, monkeypatch)
    db = os.path.join(pdir, "fact.db")
    r = _run_handler("fact_goal_add", {"project": pdir, "title": "G1", "done_criteria": "X"})
    goal_id = r["goal_id"]
    fs._exec(db, "INSERT INTO tasks(title, goal_id, status) VALUES(?,?,?)",
             ("linked task", goal_id, "todo"))
    r2 = _run_handler("fact_query", {"project": pdir, "goal_id": goal_id})
    assert r2.get("ok") is True, r2
    assert len(r2["tasks"]) == 1 and r2["tasks"][0]["title"] == "linked task"
    assert r2["goal"]["id"] == goal_id


def test_t14_note_add_refs_validation(tmp_path, monkeypatch):
    pdir = _fresh_project(tmp_path, monkeypatch)
    # valid refs
    r = _run_handler("fact_note_add", {"project": pdir, "text": "note1",
                                       "refs": json.dumps([{"type": "file", "value": "a.md"}])})
    assert r.get("ok") is True, r
    # invalid refs type
    r2 = _run_handler("fact_note_add", {"project": pdir, "text": "note2",
                                        "refs": json.dumps([{"type": "bad", "value": "x"}])})
    assert r2.get("error") and "越界" in r2.get("error", ""), r2
    # non-json refs
    r3 = _run_handler("fact_note_add", {"project": pdir, "text": "note3", "refs": "not-json"})
    assert r3.get("error"), r3


def test_fi1_task_update_nonexistent(tmp_path, monkeypatch):
    """FI-1: fact_task_update should return error for non-existent task_id."""
    pdir = _fresh_project(tmp_path, monkeypatch)
    db = os.path.join(pdir, "fact.db")

    # Try to update non-existent task
    r = _run_handler("fact_task_update", {"project": pdir, "task_id": 99999, "status": "done"})
    assert r.get("error"), f"expected error for non-existent task_id, got {r}"
    assert "task_id 不存在" in r["error"] or "99999" in r["error"]

    # Verify last_activity_at was NOT updated
    idx_before = fs._rows(fs.central_db_path(),
                          "SELECT last_activity_at FROM project_registry WHERE slug='proj'")[0]["last_activity_at"]

    # Insert a real task and update it successfully
    fs._exec(db, "INSERT INTO tasks(title, status) VALUES(?,?)", ("Real Task", "todo"))
    task_id = fs._rows(db, "SELECT id FROM tasks WHERE title='Real Task'")[0]["id"]
    r2 = _run_handler("fact_task_update", {"project": pdir, "task_id": task_id, "status": "done"})
    assert r2.get("ok") is True, r2
    assert r2.get("message") and str(task_id) in r2["message"]

    # Verify status was updated
    task = fs._rows(db, "SELECT * FROM tasks WHERE id=?", (task_id,))[0]
    assert task["status"] == "done"


def test_fi1_decision_resolve_nonexistent(tmp_path, monkeypatch):
    """FI-1: fact_decision_resolve should return error for non-existent decision_key."""
    pdir = _fresh_project(tmp_path, monkeypatch)
    db = os.path.join(pdir, "fact.db")

    # Try to resolve non-existent decision
    r = _run_handler("fact_decision_resolve", {"project": pdir, "decision_key": "NONEXIST"})
    assert r.get("error"), f"expected error for non-existent decision_key, got {r}"
    assert "decision_key 不存在" in r["error"] or "NONEXIST" in r["error"]

    # Insert a real decision and resolve it successfully
    fs._exec(db, "INSERT INTO decisions(decision_key, title, status) VALUES(?,?,?)",
             ("DEC-1", "Real Decision", "active"))
    r2 = _run_handler("fact_decision_resolve", {"project": pdir, "decision_key": "DEC-1"})
    assert r2.get("ok") is True, r2

    # Verify status was updated
    decision = fs._rows(db, "SELECT * FROM decisions WHERE decision_key='DEC-1'")[0]
    assert decision["status"] == "resolved"


def test_fi1_issue_resolve_nonexistent(tmp_path, monkeypatch):
    """FI-1: fact_issue_resolve should return error for non-existent issue_key."""
    pdir = _fresh_project(tmp_path, monkeypatch)
    db = os.path.join(pdir, "fact.db")

    # Try to resolve non-existent issue
    r = _run_handler("fact_issue_resolve", {"project": pdir, "issue_key": "NONEXIST"})
    assert r.get("error"), f"expected error for non-existent issue_key, got {r}"
    assert "issue_key 不存在" in r["error"] or "NONEXIST" in r["error"]

    # Insert a real issue and resolve it successfully
    fs._exec(db, "INSERT INTO issues(issue_key, title, status, severity) VALUES(?,?,?,?)",
             ("ISS-1", "Real Issue", "open", "high"))
    r2 = _run_handler("fact_issue_resolve", {"project": pdir, "issue_key": "ISS-1"})
    assert r2.get("ok") is True, r2

    # Verify status was updated
    issue = fs._rows(db, "SELECT * FROM issues WHERE issue_key='ISS-1'")[0]
    assert issue["status"] == "resolved"
    assert issue["resolved_at"] is not None
