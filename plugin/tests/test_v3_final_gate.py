import json
import sqlite3
from pathlib import Path

import pytest

import plugin
from plugin import v3


def call(name, args, **ctx):
    return json.loads(v3.HANDLERS[name](args, **ctx))


@pytest.fixture
def work(tmp_path, monkeypatch):
    monkeypatch.setenv("FACT_WORKSPACE_ROOT", str(tmp_path / "workspace"))
    monkeypatch.setenv("FACT_INDEX_DB", str(tmp_path / "home" / "fact-index.db"))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    result = call("fact_create", {"action": "create", "slug": "gate", "name": "Gate",
        "purpose": "final gate", "kind": "project", "request_id": "create"})
    assert result["ok"], result
    return result


def apply(work, changes, key):
    proposed = call("fact_plan", {"action": "propose", "work": work["db_path"],
        "changes": changes, "request_id": key})
    assert proposed["ok"], proposed
    return call("fact_plan", {"action": "apply", "work": work["db_path"],
        "proposal_id": proposed["data"]["proposal_id"], "confirmation": {"summary": "approved"},
        "request_id": key + "-apply"})


def test_plan_stales_on_affected_item_but_not_unrelated_goal(work):
    made = apply(work, [{"op": "add", "ref": "a", "kind": "goal", "title": "A"},
        {"op": "add", "ref": "b", "kind": "goal", "title": "B"}], "seed")
    a, b = made["data"]["refs"]["a"], made["data"]["refs"]["b"]
    p = call("fact_plan", {"action": "propose", "work": work["db_path"], "request_id": "p",
        "changes": [{"op": "update", "item_id": a, "title": "A2"}]})
    assert apply(work, [{"op": "update", "item_id": b, "title": "B2"}], "other")["ok"]
    assert call("fact_plan", {"action": "apply", "work": work["db_path"], "proposal_id": p["data"]["proposal_id"],
        "confirmation": {"summary": "approved"}, "request_id": "p-apply"})["ok"]
    stale = call("fact_plan", {"action": "propose", "work": work["db_path"], "request_id": "stale-p",
        "changes": [{"op": "update", "item_id": a, "title": "A3"}]})
    assert call("fact_record", {"action": "start", "work": work["db_path"], "item_id": a,
        "expected_version": 2, "request_id": "start-a"})["ok"]
    result = call("fact_plan", {"action": "apply", "work": work["db_path"], "proposal_id": stale["data"]["proposal_id"],
        "confirmation": {"summary": "approved"}, "request_id": "stale-apply"})
    assert result["error"]["code"] == "STALE_PROPOSAL"


def test_parent_dependencies_block_child_start(work):
    made = apply(work, [{"op": "add", "ref": "pre", "kind": "goal", "title": "Prerequisite"},
        {"op": "add", "ref": "g", "kind": "goal", "title": "Goal"},
        {"op": "add", "ref": "t", "kind": "task", "parent_ref": "g", "title": "Task"},
        {"op": "depend", "item_ref": "g", "requires_ref": "pre"}], "deps")
    result = call("fact_record", {"action": "start", "work": work["db_path"],
        "item_id": made["data"]["refs"]["t"], "expected_version": 1, "request_id": "start"})
    assert result["error"]["code"] == "DEPENDENCY_BLOCKED"


def test_record_update_replaces_links_files_and_explicitly_clears_body(work):
    made = call("fact_record", {"action": "append", "work": work["db_path"], "request_id": "append",
        "records": [{"ref": "n", "kind": "note", "title": "N", "body": "body",
            "files": [{"locator": "missing.txt", "storage": "local", "role": "reference", "purpose": "evidence"}]}]})
    rid = made["data"]["refs"]["n"]
    updated = call("fact_record", {"action": "update", "work": work["db_path"], "record_id": rid,
        "expected_version": 1, "body": "", "links": [], "files": [], "request_id": "update"})
    assert updated["ok"], updated
    detail = call("fact_read", {"action": "record", "work": work["db_path"], "record_id": rid})["data"]
    assert detail["body"] == ""
    for section in ("links", "files"):
        result = call("fact_read", {"action": "evidence", "section": section,
                                    "work": work["db_path"], "record_id": rid})
        assert result["data"]["items"] == []


def test_local_symlink_escape_rejected_and_missing_child_marked_broken(work):
    root = Path(work["db_path"]).parent
    outside = root.parent / "outside"
    outside.mkdir()
    (root / "escape").symlink_to(outside, target_is_directory=True)
    escaped = call("fact_record", {"action": "append", "work": work["db_path"], "request_id": "escape",
        "records": [{"kind": "note", "title": "x", "body": "x", "files": [
            {"locator": "escape/file", "storage": "local", "role": "reference", "purpose": "x"}]}]})
    assert escaped["error"]["code"] == "VALIDATION_ERROR"
    made = call("fact_record", {"action": "append", "work": work["db_path"], "request_id": "missing",
        "records": [{"ref": "n", "kind": "note", "title": "x", "body": "x", "files": [
            {"locator": "missing/file", "storage": "local", "role": "reference", "purpose": "x"}]}]})
    detail = call("fact_read", {"action": "evidence", "section": "files", "work": work["db_path"], "record_id": made["data"]["refs"]["n"]})
    assert detail["data"]["items"][0]["broken_reference"] is True


def test_catalog_freshness_is_index_only(work):
    assert (Path(work["db_path"]).parents[3] / "home" / "catalog.json").is_file()
    db = sqlite3.connect(work["db_path"])
    db.execute("update work set revision=revision+1")
    db.commit(); db.close()
    overview = call("fact_read", {"action": "overview"})
    assert overview["data"]["catalog_freshness"] == "index_only"
    direct = call("fact_read", {"action": "work", "work": work["work_id"]})
    assert direct["data"]["work"]["revision"] == overview["data"]["works"][0]["observed_revision"] + 1


@pytest.mark.parametrize("point", ["history", "receipt"])
def test_fault_after_facts_rolls_back_everything(work, monkeypatch, point):
    db=sqlite3.connect(work["db_path"])
    before=(db.execute("select revision from work").fetchone()[0],db.execute("select count(*) from records").fetchone()[0],db.execute("select count(*) from history").fetchone()[0])
    db.close(); monkeypatch.setenv("FACT_FAULT_POINT",point)
    failed=call("fact_record", {"action":"append","work":work["db_path"],"request_id":"fault-"+point,
        "records":[{"kind":"note","title":"N","body":"B"}]})
    assert not failed["ok"]
    db=sqlite3.connect(work["db_path"])
    after=(db.execute("select revision from work").fetchone()[0],db.execute("select count(*) from records").fetchone()[0],db.execute("select count(*) from history").fetchone()[0])
    assert after==before


def test_register_uses_real_sdk_signature_and_registers_skill():
    calls=[]
    class Context:
        def register_tool(self, name, toolset, schema, handler, check_fn=None, requires_env=None,
                          is_async=False, description="", emoji="", override=False):
            calls.append(("tool",name,schema,handler))
        def register_skill(self, name, path: Path, description="", frontmatter=None):
            calls.append(("skill",name,path,None))
    plugin.register(Context())
    assert [x[1] for x in calls if x[0]=="tool"] == [s["name"] for s in v3.schemas()]
    assert [x[1] for x in calls if x[0]=="skill"] == ["fact-workflow"]
    json.dumps(v3.schemas())


def test_migration_reconstructs_links_and_verification_detects_payload_corruption(tmp_path):
    source=tmp_path/"legacy"/"fact.db"; source.parent.mkdir()
    db=sqlite3.connect(source)
    db.executescript("""
      CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT); INSERT INTO meta VALUES('schema_version','2');
      CREATE TABLE goals(id INTEGER PRIMARY KEY,title TEXT,status TEXT,parent_goal_id INTEGER,position INTEGER,created_at TEXT,completed_at TEXT);
      CREATE TABLE tasks(id INTEGER PRIMARY KEY,title TEXT,status TEXT,notes TEXT,goal_id INTEGER,completed_at TEXT,created_at TEXT,updated_at TEXT);
      CREATE TABLE issues(id INTEGER PRIMARY KEY,issue_key TEXT,title TEXT,status TEXT,severity TEXT,hypothesis TEXT,workaround TEXT,resolved_at TEXT,goal_id INTEGER,created_at TEXT,updated_at TEXT);
      CREATE TABLE experiments(id INTEGER PRIMARY KEY,issue_key TEXT,name TEXT,input_config TEXT,expected_result TEXT,actual_result TEXT,verdict TEXT,run_at TEXT,notes TEXT,goal_id INTEGER,created_at TEXT,updated_at TEXT);
      INSERT INTO goals VALUES(1,'G','active',NULL,1,'raw-date',NULL);
      INSERT INTO tasks VALUES(2,'T','done',NULL,1,'done-date','made','changed');
      INSERT INTO issues VALUES(3,'I-1','I','open','high',NULL,NULL,NULL,1,'made','changed');
      INSERT INTO experiments VALUES(4,'I-1','E','{}','yes','yes','pass','run',NULL,1,'made','changed');
    """); db.commit(); db.close()
    candidate=Path(v3.migrate_candidate(str(source),str(tmp_path/"candidate")))
    out=sqlite3.connect(candidate)
    assert out.execute("select count(*) from items where parent_id is not null").fetchone()[0] == 1
    assert out.execute("select count(*) from record_links").fetchone()[0] == 2
    assert out.execute("select count(*) from record_relations where relation='evidence_for'").fetchone()[0] == 1
    assert v3.verify_candidate(candidate)["ok"]
    out.execute("update records set legacy_payload='{}' where kind='issue'"); out.commit(); out.close()
    assert not v3.verify_candidate(candidate)["ok"]
