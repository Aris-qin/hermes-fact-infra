import json
import sqlite3
from pathlib import Path

from plugin import v3


def call(name, **args):
    return json.loads(v3.HANDLERS[name](args, session_id="regression"))


def create(tmp_path, monkeypatch):
    monkeypatch.setenv("FACT_WORKSPACE_ROOT", str(tmp_path / "ws"))
    monkeypatch.setenv("FACT_INDEX_DB", str(tmp_path / "index.db"))
    return call("fact_create", action="create", slug="parent", purpose="test",
                kind="light", request_id="create-parent")


def test_create_preserves_existing_folder_and_retry_repairs_catalog(tmp_path, monkeypatch):
    folder = tmp_path / "ws" / "work" / "parent"
    (folder / "temp").mkdir(parents=True)
    (folder / "temp" / "keep.txt").write_text("retain")
    made = create(tmp_path, monkeypatch)
    assert made["ok"] and (folder / "temp" / "keep.txt").read_text() == "retain"
    index = tmp_path / "index.db"
    con = sqlite3.connect(index)
    con.execute("DELETE FROM work_registry")
    con.commit(); con.close()
    assert create(tmp_path, monkeypatch) == made
    assert sqlite3.connect(index).execute(
        "SELECT COUNT(*) FROM work_registry WHERE work_id=?", (made["work_id"],)).fetchone()[0] == 1


def test_read_action_contracts_and_update_scalar_types(tmp_path, monkeypatch):
    made = create(tmp_path, monkeypatch)
    assert call("fact_read", action="overview", unexpected=True)["error"]["code"] == "VALIDATION_ERROR"
    assert call("fact_read", action="current", work=made["db_path"], id="ignored")["error"]["code"] == "VALIDATION_ERROR"
    note = call("fact_record", action="append", work=made["db_path"], request_id="append",
                records=[{"ref":"n", "kind":"note", "title":"N", "body":"B"}])
    result = call("fact_record", action="update", work=made["db_path"], request_id="update",
                  record_id=note["data"]["refs"]["n"], expected_version=1, title=False)
    assert result["error"]["code"] == "VALIDATION_ERROR"


def test_verify_requires_unchanged_backup(tmp_path):
    source = tmp_path / "legacy" / "fact.db"
    source.parent.mkdir()
    con = sqlite3.connect(source)
    con.executescript("CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);"
                      "INSERT INTO meta VALUES('schema_version','2');"
                      "CREATE TABLE tasks(id INTEGER PRIMARY KEY,title TEXT,status TEXT,notes TEXT,created_at TEXT,updated_at TEXT);"
                      "INSERT INTO tasks VALUES(1,'T','done',NULL,'old-date',NULL); PRAGMA user_version=2;")
    con.commit(); con.close()
    candidate = Path(v3.migrate_candidate(source, tmp_path / "candidate"))
    assert v3.verify_candidate(candidate)["ok"]
    (candidate.parent / "legacy.db").unlink()
    assert not v3.verify_candidate(candidate)["ok"]


def test_independent_lifecycle_graph_and_issue_regressions(tmp_path, monkeypatch):
    made = create(tmp_path, monkeypatch)
    work = made["db_path"]
    proposed = call("fact_plan", action="propose", work=work, request_id="structure",
                    changes=[{"op":"add", "ref":"t", "kind":"task", "parent_ref":"g", "title":"T"},
                             {"op":"add", "ref":"g", "kind":"goal", "title":"G"},
                             {"op":"add", "ref":"u", "kind":"task", "parent_ref":"g", "title":"U"}])
    applied = call("fact_plan", action="apply", work=work, request_id="structure-apply",
                   proposal_id=proposed["data"]["proposal_id"], confirmation={"summary":"yes"})
    ids = applied["data"]["refs"]
    assert sqlite3.connect(work).execute("SELECT parent_id FROM items WHERE id=?", (ids["t"],)).fetchone()[0] == ids["g"]
    prepared = call("fact_finish", action="prepare", work=work, request_id="prepare-task", mode="complete",
                    target_type="task", target_id=ids["t"])
    dep = call("fact_plan", action="propose", work=work, request_id="dep",
               changes=[{"op":"depend", "item_id":ids["t"], "requires_id":ids["u"]}])
    assert call("fact_plan", action="apply", work=work, request_id="dep-apply",
                proposal_id=dep["data"]["proposal_id"], confirmation={"summary":"yes"})["ok"]
    assert call("fact_finish", action="confirm", work=work, request_id="finish-stale",
                proposal_id=prepared["data"]["proposal_id"], confirmation={"summary":"yes"})["error"]["code"] == "STALE_PROPOSAL"

    issue = call("fact_record", action="append", work=work, request_id="issue",
                 records=[{"ref":"i", "kind":"issue", "title":"I", "body":"B"}])
    rid = issue["data"]["refs"]["i"]
    assert call("fact_record", action="update", work=work, request_id="resolve", record_id=rid,
                expected_version=1, status="resolved", resolution="fixed")["ok"]
    assert call("fact_record", action="update", work=work, request_id="clear", record_id=rid,
                expected_version=2, payload={})["error"]["code"] == "VALIDATION_ERROR"


def test_concurrent_dependency_proposals_revalidate_final_graph(tmp_path, monkeypatch):
    made = create(tmp_path, monkeypatch); work = made["db_path"]
    p = call("fact_plan", action="propose", work=work, request_id="goals",
             changes=[{"op":"add", "ref":"a", "kind":"goal", "title":"A"},
                      {"op":"add", "ref":"b", "kind":"goal", "title":"B"}])
    ids = call("fact_plan", action="apply", work=work, request_id="goals-apply",
               proposal_id=p["data"]["proposal_id"], confirmation={"summary":"yes"})["data"]["refs"]
    proposals=[]
    for request, left, right in (("ab", "a", "b"), ("ba", "b", "a")):
        proposals.append(call("fact_plan", action="propose", work=work, request_id=request,
                              changes=[{"op":"depend", "item_id":ids[left], "requires_id":ids[right]}])["data"]["proposal_id"])
    assert call("fact_plan", action="apply", work=work, request_id="ab-apply", proposal_id=proposals[0], confirmation={"summary":"yes"})["ok"]
    assert call("fact_plan", action="apply", work=work, request_id="ba-apply", proposal_id=proposals[1], confirmation={"summary":"yes"})["error"]["code"] == "VALIDATION_ERROR"
