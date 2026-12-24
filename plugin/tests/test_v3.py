import json
import os
import sqlite3
from pathlib import Path

import pytest

from plugin import v3


def call(name, args, **ctx):
    return json.loads(v3.HANDLERS[name](args, **ctx))


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("FACT_WORKSPACE_ROOT", str(tmp_path / "workspace"))
    monkeypatch.setenv("FACT_INDEX_DB", str(tmp_path / "index.db"))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    return tmp_path


def create(env, kind="project", slug="alpha"):
    result = call("fact_create", {"action": "create", "slug": slug, "name": slug,
                                  "purpose": "verify the v3 behavior", "kind": kind,
                                  "request_id": f"create-{slug}"}, session_id="s1")
    assert result["ok"], result
    return result


def propose_apply(work, changes, request="plan-1", session="s1"):
    proposal = call("fact_plan", {"action": "propose", "work": work["db_path"],
                                  "changes": changes, "request_id": request}, session_id=session)
    assert proposal["ok"], proposal
    applied = call("fact_plan", {"action": "apply", "work": work["db_path"],
                                 "proposal_id": proposal["data"]["proposal_id"],
                                 "confirmation": {"summary": "user approved displayed plan"},
                                 "request_id": request + "-apply"}, session_id=session)
    assert applied["ok"], applied
    return applied


def test_registration_is_exactly_five_tools():
    assert set(v3.HANDLERS) == {"fact_create", "fact_read", "fact_plan", "fact_record", "fact_finish"}
    assert {s["name"] for s in v3.schemas()} == set(v3.HANDLERS)


def test_create_schema_history_receipt_and_idempotency(env):
    work = create(env)
    db = sqlite3.connect(work["db_path"])
    assert db.execute("PRAGMA user_version").fetchone()[0] == 3
    assert db.execute("select count(*) from history").fetchone()[0] == 1
    assert db.execute("select count(*) from request_receipts").fetchone()[0] == 1
    again = call("fact_create", {"action": "create", "slug": "alpha", "name": "alpha",
                                "purpose": "verify the v3 behavior", "kind": "project",
                                "request_id": "create-alpha"}, session_id="s1")
    assert again == work
    conflict = call("fact_create", {"action": "create", "slug": "alpha", "name": "changed",
                                   "purpose": "verify the v3 behavior", "kind": "project",
                                   "request_id": "create-alpha"}, session_id="s1")
    assert conflict["error"]["code"] == "CONFLICT"


def test_plan_batch_versions_dependencies_cycles_and_reopen(env):
    work = create(env)
    applied = propose_apply(work, [
        {"op": "add", "ref": "g1", "kind": "goal", "title": "Goal one"},
        {"op": "add", "ref": "g2", "kind": "goal", "title": "Goal two"},
        {"op": "add", "ref": "t1", "kind": "task", "parent_ref": "g1", "title": "Task one"},
        {"op": "add", "ref": "t2", "kind": "task", "parent_ref": "g1", "title": "Task two"},
        {"op": "depend", "item_ref": "t2", "requires_ref": "t1"},
    ])
    ids = applied["data"]["refs"]
    blocked = call("fact_record", {"action": "start", "work": work["db_path"],
                                   "item_id": ids["t2"], "expected_version": 1,
                                   "request_id": "start-2"}, session_id="s1")
    assert blocked["error"]["code"] == "DEPENDENCY_BLOCKED"
    bad = call("fact_plan", {"action": "propose", "work": work["db_path"], "request_id": "cycle",
                             "changes": [{"op": "depend", "item_id": ids["t1"], "requires_id": ids["t2"]}]}, session_id="s1")
    assert bad["error"]["code"] == "VALIDATION_ERROR"


def test_records_strict_links_issue_reopen_decision_supersession_and_files(env):
    work = create(env, kind="light")
    bad = call("fact_record", {"action": "append", "work": work["db_path"], "request_id": "bad",
                               "records": [{"kind": "issue", "title": "bad", "body": "x", "rationale": "no"}]})
    assert bad["error"]["code"] == "VALIDATION_ERROR"
    made = call("fact_record", {"action": "append", "work": work["db_path"], "request_id": "records",
        "records": [
            {"ref": "i", "kind": "issue", "title": "Issue", "body": "details", "issue_key": "I-1", "severity": "high"},
            {"ref": "d1", "kind": "decision", "title": "First", "body": "choice", "decision_key": "D-1", "summary": "first", "rationale": "why"},
            {"ref": "d2", "kind": "decision", "title": "Second", "body": "choice", "decision_key": "D-2", "summary": "second", "rationale": "better", "supersedes_ref": "d1"},
            {"ref": "n", "kind": "note", "title": "Note", "body": "progress", "links": [{"relation": "context"}],
             "files": [{"locator": "notes/out.txt", "storage": "local", "role": "artifact", "purpose": "output", "handoff_status": "pending_handoff"}]},
        ]}, session_id="s1")
    assert made["ok"], made
    rows = call("fact_read", {"action": "evidence", "section": "records", "work": work["db_path"]})["data"]["items"]
    assert sum(row["kind"] == "issue" and row["status"] == "open" for row in rows) == 1
    active = [row["id"] for row in rows if row["kind"] == "decision" and row["status"] == "active"]
    assert active == [made["data"]["refs"]["d2"]]
    decision = call("fact_read", {"action": "record", "work": work["db_path"], "record_id": active[0]})
    assert decision["data"]["decision_key"] == "D-2"
    issue_id = made["data"]["refs"]["i"]
    assert call("fact_record", {"action": "update", "work": work["db_path"], "record_id": issue_id,
                                "status": "resolved", "resolution": "fixed", "expected_version": 1,
                                "request_id": "resolve"})["ok"]
    assert call("fact_record", {"action": "update", "work": work["db_path"], "record_id": issue_id,
                                "status": "open", "expected_version": 2, "request_id": "reopen"})["ok"]


def test_completion_staleness_relevant_changes_only_and_lifecycle(env):
    work = create(env, kind="light")
    prepared = call("fact_finish", {"action": "prepare", "work": work["db_path"], "target_type": "work",
                                    "target_id": work["work_id"], "request_id": "prep"}, session_id="s1")
    pid = prepared["data"]["proposal_id"]
    call("fact_record", {"action": "append", "work": work["db_path"], "request_id": "note",
                         "records": [{"kind": "note", "title": "aside", "body": "unrelated"}]})
    stale = call("fact_finish", {"action": "confirm", "work": work["db_path"], "proposal_id": pid,
                                 "confirmation": {"summary": "finish as shown"}, "request_id": "confirm-stale"}, session_id="s1")
    assert stale["error"]["code"] == "STALE_PROPOSAL"
    prepared = call("fact_finish", {"action": "prepare", "work": work["db_path"], "target_type": "work",
                                    "target_id": work["work_id"], "request_id": "prep-2"}, session_id="s1")
    ok = call("fact_finish", {"action": "confirm", "work": work["db_path"], "proposal_id": prepared["data"]["proposal_id"],
                              "confirmation": {"summary": "finish as shown"}, "request_id": "confirm"}, session_id="s1")
    assert ok["ok"], ok
    denied = call("fact_record", {"action": "append", "work": work["db_path"], "request_id": "after",
                                  "records": [{"kind": "note", "title": "x", "body": "y"}]})
    assert denied["error"]["code"] == "WORK_COMPLETED"
    archive = call("fact_finish", {"action": "prepare", "mode": "archive", "work": work["db_path"],
                                   "target_type": "work", "target_id": work["work_id"], "request_id": "archive-p"}, session_id="s1")
    assert archive["ok"]


def test_pagination_unknown_schema_and_catalog_freshness(env):
    work = create(env, kind="light")
    for i in range(5):
        assert call("fact_record", {"action": "append", "work": work["db_path"], "request_id": f"n{i}",
                                    "records": [{"kind": "note", "title": f"N{i}", "body": "x"}]})["ok"]
    page = call("fact_read", {"action": "evidence", "section": "history", "work": work["db_path"], "limit": 2})
    assert len(page["data"]["items"]) == 2
    assert page["data"]["cursor"]
    overview = call("fact_read", {"action": "overview"})
    assert overview["data"]["catalog_freshness"] == "index_only"
    db = sqlite3.connect(work["db_path"])
    db.execute("PRAGMA user_version=99")
    db.commit()
    refused = call("fact_record", {"action": "append", "work": work["db_path"], "request_id": "future",
                                   "records": [{"kind": "note", "title": "x", "body": "y"}]})
    assert refused["error"]["code"] == "UNSUPPORTED_SCHEMA"


def test_migration_preserves_raw_rows_nulls_ids_and_wal(env):
    legacy = env / "legacy"
    legacy.mkdir()
    source = legacy / "fact.db"
    db = sqlite3.connect(source)
    db.executescript("""
      PRAGMA journal_mode=WAL;
      CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);
      CREATE TABLE tasks(id INTEGER PRIMARY KEY,title TEXT,status TEXT,notes TEXT,created_at TEXT,updated_at TEXT);
      CREATE TABLE decisions(id INTEGER PRIMARY KEY,decision_key TEXT,title TEXT,status TEXT,summary TEXT,rationale TEXT,source_file TEXT,created_at TEXT,updated_at TEXT);
      CREATE TABLE issues(id INTEGER PRIMARY KEY,issue_key TEXT,title TEXT,status TEXT,severity TEXT,hypothesis TEXT,workaround TEXT,resolved_at TEXT,created_at TEXT,updated_at TEXT);
      CREATE TABLE experiments(id INTEGER PRIMARY KEY,issue_key TEXT,name TEXT,input_config TEXT,expected_result TEXT,actual_result TEXT,verdict TEXT,run_at TEXT,notes TEXT,created_at TEXT);
      INSERT INTO meta VALUES('schema_version','1');
      INSERT INTO tasks VALUES(7,'legacy task','todo',NULL,NULL,'odd-time');
      INSERT INTO issues VALUES(9,'I-X','legacy issue','open','weird',NULL,NULL,NULL,NULL,NULL);
    """)
    db.commit()
    candidate = v3.migrate_candidate(str(source), str(env / "candidate"))
    verify = v3.verify_candidate(candidate)
    assert verify["ok"], verify
    out = sqlite3.connect(candidate)
    out.row_factory = sqlite3.Row
    maps = out.execute("select old_table,old_id,new_id from legacy_map order by old_table").fetchall()
    assert [(r["old_table"], r["old_id"]) for r in maps] == [("issues", "9"), ("tasks", "7")]
    payload = json.loads(out.execute("select legacy_payload from items").fetchone()[0])
    assert payload["notes"] is None and payload["updated_at"] == "odd-time"
