import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

from plugin import v3


def call(name, args):
    return json.loads(v3.HANDLERS[name](args))


def make_work(tmp_path, monkeypatch):
    monkeypatch.setenv("FACT_WORKSPACE_ROOT", str(tmp_path / "workspace"))
    monkeypatch.setenv("FACT_INDEX_DB", str(tmp_path / "index.db"))
    return call("fact_create", {"action": "create", "slug": "last", "purpose": "batch",
        "kind": "light", "request_id": "create"})


def test_public_schemas_validate_real_examples_and_reject_unknowns(tmp_path, monkeypatch):
    work = make_work(tmp_path, monkeypatch)
    schemas = {s["name"]: s["parameters"] for s in v3.schemas()}
    append = {"action": "append", "work": work["db_path"], "request_id": "append", "records": [{
        "kind": "experiment", "title": "E", "body": "B", "input_config": {"seed": 1},
        "links": [{"relation": "context"}], "files": [{"locator": "x", "storage": "external",
        "role": "reference", "purpose": "p", "source_locator": "src"}]}]}
    assert set(append) <= set(schemas["fact_record"]["properties"])
    assert call("fact_record", append)["ok"]
    update = {"action": "update", "work": work["db_path"], "request_id": "update",
        "record_id": call("fact_read", {"action": "evidence", "section": "records", "work": work["db_path"]})["data"]["items"][0]["id"],
        "expected_version": 1, "title": "E2", "body": "B2", "payload": {"seed": 2},
        "links": [], "relations": [], "files": []}
    assert set(update) <= set(schemas["fact_record"]["properties"])
    bad = dict(update, unknown=True)
    assert not set(bad) <= set(schemas["fact_record"]["properties"])
    change = schemas["fact_plan"]["properties"]["changes"]["items"]["properties"]
    assert {"name", "purpose", "kind"} <= set(change)
    record = schemas["fact_record"]["properties"]["records"]["items"]["properties"]
    assert {"supersedes_id", "supersedes_ref"} <= set(record)
    assert record["input_config"]["type"] == ["object", "string"]
    invalid_bool = call("fact_plan", {"action": "propose", "work": work["db_path"], "request_id": "bool",
        "changes": [{"op": "add", "kind": "goal", "title": "G", "position": True}]})
    assert invalid_bool["error"]["code"] == "VALIDATION_ERROR"


def test_work_summary_and_explicit_record_paging(tmp_path, monkeypatch):
    work = make_work(tmp_path, monkeypatch)
    for i in range(4):
        assert call("fact_record", {"action": "append", "work": work["db_path"], "request_id": f"r{i}",
            "records": [{"kind": "result", "title": str(i), "body": "b", "result": "ok"}]})["ok"]
    summary = call("fact_read", {"action": "work", "work": work["db_path"]})["data"]
    assert set(summary) == {"work", "groups"}
    assert summary["groups"] == [{"goal_id": None, "parent_id": None, "title": "未归属",
                                  "counts": dict(planned=0, active=0, done=0, cancelled=0)}]
    args = {"action": "evidence", "section": "records", "work": work["db_path"], "limit": 2}
    first = call("fact_read", args)["data"]
    second = call("fact_read", dict(args, cursor=first["cursor"]))["data"]
    assert len(first["items"]) == len(second["items"]) == 2
    assert {row["title"] for row in first["items"]+second["items"]} == {"0", "1", "2", "3"}
    assert second["cursor"] is None


def test_records_cursor_is_revision_bound(tmp_path, monkeypatch):
    work = make_work(tmp_path, monkeypatch)
    for i in range(3):
        call("fact_record", {"action": "append", "work": work["db_path"], "request_id": f"r{i}",
            "records": [{"kind": "note", "title": str(i), "body": "b"}]})
    first = call("fact_read", {"action": "evidence", "work": work["db_path"], "section": "records", "limit": 2})
    assert first["ok"] and first["data"]["cursor"]
    call("fact_record", {"action": "append", "work": work["db_path"], "request_id": "later",
        "records": [{"kind": "note", "title": "later", "body": "b"}]})
    stale = call("fact_read", {"action": "evidence", "work": work["db_path"], "section": "records",
        "limit": 2, "cursor": first["data"]["cursor"]})
    assert stale["error"]["code"] == "CURSOR_STALE"


def test_history_anchor_keyset_ignores_later_writes_and_rejects_bad_cursor(tmp_path, monkeypatch):
    work = make_work(tmp_path, monkeypatch)
    for i in range(3):
        call("fact_record", {"action": "append", "work": work["db_path"], "request_id": f"r{i}",
            "records": [{"kind": "note", "title": str(i), "body": "b"}]})
    first = call("fact_read", {"action": "evidence", "section": "history", "work": work["db_path"], "limit": 2})["data"]
    call("fact_record", {"action": "append", "work": work["db_path"], "request_id": "later",
        "records": [{"kind": "note", "title": "later", "body": "b"}]})
    second = call("fact_read", {"action": "evidence", "section": "history", "work": work["db_path"], "limit": 20,
        "cursor": first["cursor"]})["data"]
    assert len(first["items"]) + len(second["items"]) == 4 and second["cursor"] is None
    assert all(x["request_id"] != "later" for x in second["items"])
    assert call("fact_read", {"action": "evidence", "section": "history", "work": work["db_path"], "cursor": "-1"})["error"]["code"] == "VALIDATION_ERROR"


def test_concurrent_idempotency_conflict_and_busy(tmp_path, monkeypatch):
    work = make_work(tmp_path, monkeypatch)
    payload = {"action": "append", "work": work["db_path"], "request_id": "same",
        "records": [{"kind": "note", "title": "N", "body": "B"}]}
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: call("fact_record", payload), range(2)))
    assert results[0] == results[1]
    db = sqlite3.connect(work["db_path"])
    assert db.execute("select count(*) from records").fetchone()[0] == 1
    assert db.execute("select count(*) from history where request_id='same'").fetchone()[0] == 1
    db.close()
    monkeypatch.setenv("FACT_SQLITE_TIMEOUT", "0.01")
    lock = sqlite3.connect(work["db_path"], timeout=1)
    lock.execute("begin immediate")
    busy = call("fact_record", dict(payload, request_id="busy"))
    lock.rollback(); lock.close()
    assert busy["error"]["code"] == "DB_BUSY" and busy["error"]["retryable"] is True


def test_concurrent_conflict_and_plan_confirmation_replays_original(tmp_path, monkeypatch):
    work = make_work(tmp_path, monkeypatch)
    base = {"action": "append", "work": work["db_path"], "request_id": "collision"}
    payloads = [dict(base, records=[{"kind": "note", "title": title, "body": "B"}]) for title in ("A", "B")]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda value: call("fact_record", value), payloads))
    assert sorted(r["ok"] for r in results) == [False, True]
    assert next(r for r in results if not r["ok"])["error"]["code"] == "CONFLICT"
    proposed = call("fact_plan", {"action": "propose", "work": work["db_path"], "request_id": "p",
        "changes": [{"op": "add", "ref": "g", "kind": "goal", "title": "G"}]})
    confirms = [{"action": "apply", "work": work["db_path"], "proposal_id": proposed["data"]["proposal_id"],
        "confirmation": {"summary": "yes"}, "request_id": f"confirm-{i}"} for i in range(2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        confirmed = list(pool.map(lambda value: call("fact_plan", value), confirms))
    assert confirmed[0] == confirmed[1]
    db = sqlite3.connect(work["db_path"])
    assert db.execute("select count(*) from items where title='G'").fetchone()[0] == 1
    assert db.execute("select count(*) from history where operation='plan_apply'").fetchone()[0] == 1


def test_history_contains_real_record_before_after(tmp_path, monkeypatch):
    work = make_work(tmp_path, monkeypatch)
    made = call("fact_record", {"action": "append", "work": work["db_path"], "request_id": "a",
        "records": [{"ref": "n", "kind": "note", "title": "N", "body": "old"}]})
    rid = made["data"]["refs"]["n"]
    call("fact_record", {"action": "update", "work": work["db_path"], "request_id": "u",
        "record_id": rid, "expected_version": 1, "body": "new"})
    row = sqlite3.connect(work["db_path"]).execute(
        "select before_json,after_json from history where request_id='u'").fetchone()
    before, after = map(json.loads, row)
    assert before["records"][rid]["body"] == "old"
    assert after["records"][rid]["body"] == "new"
