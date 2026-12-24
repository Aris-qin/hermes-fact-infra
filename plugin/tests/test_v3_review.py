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


def create(env, kind="project", slug="review"):
    result = call("fact_create", {"action": "create", "slug": slug, "name": slug,
        "purpose": "review corrections", "kind": kind, "request_id": "create-" + slug})
    assert result["ok"], result
    return result


def apply(work, changes, key="p"):
    proposed = call("fact_plan", {"action": "propose", "work": work["db_path"],
        "changes": changes, "request_id": key})
    assert proposed["ok"], proposed
    result = call("fact_plan", {"action": "apply", "work": work["db_path"],
        "proposal_id": proposed["data"]["proposal_id"], "confirmation": {"summary": "approved"},
        "request_id": key + "-apply"})
    assert result["ok"], result
    return result


def test_slug_and_work_id_resolution_and_catalog_conflict(env):
    first = create(env, slug="one")
    assert call("fact_read", {"action": "work", "work": "one"})["ok"]
    assert call("fact_read", {"action": "work", "work": first["work_id"]})["ok"]
    db = sqlite3.connect(env / "index.db")
    db.execute("update work_registry set work_id='copied-id' where slug='one'")
    db.commit(); db.close()
    second = create(env, slug="two")
    assert second["ok"]
    rows = sqlite3.connect(env / "index.db").execute("select slug,work_id from work_registry order by slug").fetchall()
    assert rows == [("one", "copied-id"), ("two", second["work_id"])]


def test_plan_nested_validation_forward_refs_and_exact_staleness(env):
    work = create(env)
    bad = call("fact_plan", {"action": "propose", "work": work["db_path"], "request_id": "bad",
        "changes": [{"op": "add", "ref": "g", "kind": "goal", "title": "G", "bogus": 1}]})
    assert bad["error"]["code"] == "VALIDATION_ERROR"
    made = apply(work, [{"op": "add", "ref": "g", "kind": "goal", "title": "G"}], "make")
    gid = made["data"]["refs"]["g"]
    proposal = call("fact_plan", {"action": "propose", "work": work["db_path"], "request_id": "future",
        "changes": [{"op": "add", "ref": "t", "kind": "task", "parent_id": gid, "title": "T"}]})
    assert proposal["ok"]
    assert call("fact_record", {"action": "append", "work": work["db_path"], "request_id": "note",
        "records": [{"kind": "note", "title": "unrelated", "body": "x"}]})["ok"]
    result = call("fact_plan", {"action": "apply", "work": work["db_path"],
        "proposal_id": proposal["data"]["proposal_id"], "confirmation": {"summary": "approved"},
        "request_id": "future-apply"})
    assert result["ok"], result


def test_item_transition_versions_and_removed_dependency(env):
    work = create(env)
    made = apply(work, [{"op": "add", "ref": "g", "kind": "goal", "title": "G"},
        {"op": "add", "ref": "a", "kind": "task", "parent_ref": "g", "title": "A"},
        {"op": "add", "ref": "b", "kind": "task", "parent_ref": "g", "title": "B"},
        {"op": "depend", "item_ref": "b", "requires_ref": "a"}], "items")
    a, b = made["data"]["refs"]["a"], made["data"]["refs"]["b"]
    assert call("fact_record", {"action": "start", "work": work["db_path"], "item_id": a,
        "expected_version": 99, "request_id": "wrong"})["error"]["code"] == "VERSION_CONFLICT"
    apply(work, [{"op": "remove", "item_id": a}], "remove")
    assert call("fact_record", {"action": "start", "work": work["db_path"], "item_id": b,
        "expected_version": 1, "request_id": "blocked"})["error"]["code"] == "DEPENDENCY_BLOCKED"


def test_record_relations_strict_update_and_file_escape(env):
    work = create(env, kind="light")
    made = call("fact_record", {"action": "append", "work": work["db_path"], "request_id": "r",
        "records": [{"ref": "a", "kind": "decision", "title": "A", "body": "a", "summary": "a", "rationale": "x"},
                    {"ref": "b", "kind": "note", "title": "B", "body": "b",
                     "relations": [{"target_ref": "a", "relation": "supports"}]}]})
    assert made["ok"], made
    detail = call("fact_read", {"action": "evidence", "section": "links", "work": work["db_path"], "record_id": made["data"]["refs"]["b"]})
    assert any(link["relation"] == "supports" for link in detail["data"]["items"])
    bad = call("fact_record", {"action": "update", "work": work["db_path"], "record_id": made["data"]["refs"]["b"],
        "status": "done", "expected_version": 1, "request_id": "bad-update"})
    assert bad["error"]["code"] == "VALIDATION_ERROR"
    escaped = call("fact_record", {"action": "append", "work": work["db_path"], "request_id": "escape",
        "records": [{"kind": "note", "title": "x", "body": "x", "files": [{"locator": "../secret",
          "storage": "local", "role": "reference", "purpose": "x"}]}]})
    assert escaped["error"]["code"] == "VALIDATION_ERROR"


def test_completion_digest_notes_restore_status_and_replay(env):
    work = create(env)
    made = apply(work, [{"op": "add", "ref": "g", "kind": "goal", "title": "G"}], "goal")
    gid = made["data"]["refs"]["g"]
    assert call("fact_record", {"action": "block", "work": work["db_path"], "item_id": gid,
        "expected_version": 1, "reason": "waiting", "request_id": "block"})["ok"]
    prep = call("fact_finish", {"action": "prepare", "work": work["db_path"], "target_type": "goal",
        "target_id": gid, "request_id": "prep"})
    assert prep["ok"]
    cont = call("fact_finish", {"action": "continue", "work": work["db_path"],
        "proposal_id": prep["data"]["proposal_id"], "request_id": "continue"})
    assert cont["ok"]
    row = sqlite3.connect(work["db_path"]).execute("select status from items where id=?", (gid,)).fetchone()
    assert row[0] == "blocked"
    replay = call("fact_finish", {"action": "continue", "work": work["db_path"],
        "proposal_id": prep["data"]["proposal_id"], "request_id": "continue-again"})
    assert replay == cont


def test_reads_are_bounded_and_schema_contract_is_discoverable(env):
    work = create(env, kind="light")
    schema = {x["name"]: x for x in v3.schemas()}["fact_record"]
    records = schema["parameters"]["properties"]["records"]["items"]
    assert "properties" in records and records["properties"]["kind"]["enum"]
    result = call("fact_read", {"action": "overview", "limit": True})
    assert result["error"]["code"] == "VALIDATION_ERROR"


def test_zero_byte_migration_rejected_without_candidate(env):
    source = env / "zero.db"; source.touch()
    candidate = env / "candidate"
    with pytest.raises(ValueError):
        v3.migrate_candidate(str(source), str(candidate))
    assert not candidate.exists()
