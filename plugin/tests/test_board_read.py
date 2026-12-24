import json
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest

from plugin import register, v3


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.setenv("FACT_INDEX_DB", str(tmp_path / "index.db"))
    monkeypatch.setenv("FACT_WORKSPACE_ROOT", str(tmp_path / "works"))
    created = json.loads(v3.create(dict(action="create", kind="project", slug="board",
                                        purpose="Isolated test", request_id="create")))
    assert created["ok"], created
    path = created["db_path"]
    with closing(sqlite3.connect(path)) as con, con:
        for goal in ("g1", "g2"):
            insert(con, goal, kind="goal")
        for i in range(23):
            insert(con, f"p{i:02}", parent="g1", position=i, status="blocked" if i == 22 else "planned")
        for i in range(6):
            insert(con, f"a{i}", parent="g1", status="awaiting_confirmation" if i == 0 else "active",
                   updated=f"2026-01-01T00:00:00.{i}000001Z")
        insert(con, "archived", parent="g1", status="cancelled")
        insert(con, "hidden", parent="g1", status="cancelled", removed="yes")
        insert(con, "unassigned", status="active")
    return created


def insert(con, item, *, kind="task", parent=None, status="planned", position=0,
           updated="2026-01-01T00:00:00Z", removed=None):
    con.execute("""INSERT INTO items(id,kind,parent_id,title,description,status,position,
                   updated_at,created_at,removed_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (item, kind, parent, item, "body-" + item, status, position, updated, updated, removed))


def call(board, action, **args):
    return json.loads(v3.HANDLERS["fact_read"](dict(action=action, work=board["work_id"], **args)))


def lane(board, group="g1", selected="planned", **args):
    return call(board, "goal", goal_id=group, lane=selected, **args)


def test_registration_overview_and_targeted_read(board, monkeypatch):
    handlers = {}

    class Context:
        def register_tool(self, name, handler, **kwargs):
            handlers[name] = handler

        def register_skill(self, **kwargs):
            pass

    register(Context())
    assert [name for name in handlers if "read" in name] == ["fact_read"]

    def forbid(*args, **kwargs):
        pytest.fail("overview opened a Work")

    with monkeypatch.context() as patch:
        patch.setattr(v3, "_connect", forbid)
        overview = json.loads(handlers["fact_read"]({"action": "overview"}))
        assert overview["data"]["works"][0]["work_id"] == board["work_id"]
        assert "db_path" not in overview["data"]["works"][0]
    assert not call(board, "current")["ok"]
    work = call(board, "work")["data"]
    assert work["groups"][0]["counts"] == dict(planned=23, active=6, done=0, cancelled=1)
    assert all("cards" not in group and "status" not in group for group in work["groups"])
    initial = call(board, "goal", goal_id="g1")["data"]["lanes"]
    assert [len(initial[key]["cards"]) for key in initial] == [5, 5, 0, 0]
    assert initial["active"]["cards"][0]["id"] == "a5"
    assert set(initial["planned"]["cards"][0]) == {"id", "title", "status", "updated_at", "version"}
    assert call(board, "goal", goal_id=None)["data"]["lanes"]["active"]["cards"][0]["id"] == "unassigned"
    assert call(board, "task", task_id="p00")["data"]["description"] == "body-p00"
    assert call(board, "task", task_id="missing")["error"]["code"] == "NOT_FOUND"


def test_partition_revisions_and_pagination(board):
    first = lane(board)["data"]["lanes"]["planned"]
    cursor = first["cursor"]
    assert len(first["cards"]) == 10 and first["remaining"] == 13
    assert lane(board, "g2", cursor=cursor)["error"]["code"] == "CURSOR_SCOPE"
    assert lane(board, selected="active", cursor=cursor)["error"]["code"] == "CURSOR_SCOPE"
    with closing(sqlite3.connect(board["db_path"])) as con:
        with con:
            insert(con, "outside", parent="g2")
            con.execute("UPDATE items SET description='private' WHERE id='p00'")
        con.execute("UPDATE items SET title='rollback' WHERE id='p00'")
        con.rollback()
        page = lane(board, cursor=cursor)["data"]["lanes"]["planned"]
        assert not page["reset"] and len(page["cards"]) == 10 and page["remaining"] == 3
        rest = lane(board, cursor=page["cursor"])["data"]["lanes"]["planned"]
        assert [r["id"] for r in rest["cards"]] == ["p20", "p21", "p22"]
        with con:
            con.execute("UPDATE items SET parent_id='g2',status='active' WHERE id='p00'")
        changed = lane(board, cursor=cursor)["data"]
        assert set(changed["lanes"]) == {"planned"}
        assert changed["lanes"]["planned"]["reset"] and changed["lanes"]["planned"]["count"] == 22
        assert lane(board, "g2", "active")["data"]["lanes"]["active"]["count"] == 1
        with con:
            con.execute("DELETE FROM items WHERE parent_id='g1' AND status IN ('planned','blocked')")
        assert lane(board, cursor=cursor)["data"]["lanes"]["planned"]["count"] == 0
        with con:
            insert(con, "replacement", parent="g1")
        assert lane(board, cursor=cursor)["data"]["lanes"]["planned"]["reset"]


@pytest.mark.parametrize("appends", [0, 2])
def test_stale_planned_cursor_rebuilds_only_its_original_preview(board, appends):
    with closing(sqlite3.connect(board["db_path"])) as con, con:
        for i in range(23, 32):
            insert(con, f"p{i:02}", parent="g1", position=i)
    initial = call(board, "goal", goal_id="g1")["data"]["lanes"]
    planned = initial["planned"]
    assert [len(initial[name]["cards"]) for name in ("planned", "active")] == [5, 5]
    for i in range(appends):
        planned = lane(board, cursor=planned["cursor"])["data"]["lanes"]["planned"]
        assert not planned["reset"]
        assert [card["id"] for card in planned["cards"]] == [f"p{j:02}" for j in range(5 + 10*i, 15 + 10*i)]
        assert planned["remaining"] == 32 - (15 + 10*i)

    with closing(sqlite3.connect(board["db_path"])) as con, con:
        con.execute("UPDATE items SET title='updated' WHERE id='p00'")
        insert(con, "p32", parent="g1", position=32)

    changed = lane(board, cursor=planned["cursor"])["data"]["lanes"]
    assert set(changed) == {"planned"}
    reset = changed["planned"]
    assert reset["reset"]
    assert [card["id"] for card in reset["cards"]] == [f"p{i:02}" for i in range(5)]
    assert reset["cards"][0]["title"] == "updated"
    assert reset["count"] == 33 and reset["remaining"] == 28
    resumed = lane(board, cursor=reset["cursor"])["data"]["lanes"]["planned"]
    assert not resumed["reset"] and resumed["cards"][0]["id"] == "p05"
    assert len(resumed["cards"]) == 10 and resumed["remaining"] == 18
    untouched = lane(board, selected="active", cursor=initial["active"]["cursor"])["data"]["lanes"]["active"]
    assert not untouched["reset"] and [card["id"] for card in untouched["cards"]] == ["a0"]


@pytest.mark.parametrize("selected", ["done", "cancelled"])
def test_stale_expanded_archive_cursor_rebuilds_the_explicit_first_page(board, selected):
    with closing(sqlite3.connect(board["db_path"])) as con, con:
        for i in range(23):
            insert(con, f"arch{i:02}", parent="g1", status=selected)
    initial = call(board, "goal", goal_id="g1")["data"]["lanes"][selected]
    assert initial["cards"] == [] and initial["cursor"] is None
    expanded = lane(board, selected=selected)["data"]["lanes"][selected]
    assert len(expanded["cards"]) == 10 and expanded["cursor"]
    with closing(sqlite3.connect(board["db_path"])) as con, con:
        con.execute("UPDATE items SET title='updated' WHERE id='arch22'")

    changed = lane(board, selected=selected, cursor=expanded["cursor"])["data"]["lanes"]
    assert set(changed) == {selected}
    reset = changed[selected]
    assert reset["reset"] and len(reset["cards"]) == 10
    assert reset["count"] == initial["count"] and reset["remaining"] == initial["count"] - 10
    assert any(card["title"] == "updated" for card in reset["cards"])
    resumed = lane(board, selected=selected, cursor=reset["cursor"])["data"]["lanes"][selected]
    assert not resumed["reset"] and len(resumed["cards"]) == 10


def test_partition_cursor_validates_preview_capacity_and_upgrades_legacy_cursor(board, monkeypatch):
    from plugin import board_read

    current = call(board, "goal", goal_id="g1")["data"]["lanes"]["planned"]["cursor"]
    scope, payload = v3._decode_cursor(current)
    assert payload[3] == 5
    for bad_capacity in (True, 0, 4, 6, 11):
        bad = v3._encode_cursor([scope, [*payload[:3], bad_capacity]])
        assert lane(board, cursor=bad)["error"]["code"] == "VALIDATION_ERROR"

    with monkeypatch.context() as patch:
        patch.setattr(board_read, "PAGING_FORMAT", 1)
        old = call(board, "goal", goal_id="g1")["data"]["lanes"]["planned"]["cursor"]
    old_scope, old_payload = v3._decode_cursor(old)
    legacy = v3._encode_cursor([old_scope, old_payload[:3]])
    upgraded = lane(board, cursor=legacy)["data"]["lanes"]["planned"]
    assert upgraded["reset"] and len(upgraded["cards"]) == 5
    assert v3._decode_cursor(upgraded["cursor"])[1][3] == 5


def test_restore_rejects_prior_cursor(board, tmp_path):
    path = board["db_path"]
    cursor = lane(board)["data"]["lanes"]["planned"]["cursor"]
    backup = tmp_path / "backup.db"
    with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(backup)) as copy:
        source.backup(copy)
    backup.replace(path)
    assert lane(board, cursor=cursor)["data"]["lanes"]["planned"]["reset"]


def test_schema3_upgrade_preserves_source_rows_and_uses_partition_indexes(tmp_path):
    from plugin.board_read import FRACTION, LANE, SECONDS, VISIBLE

    path = tmp_path / "fact.db"
    v3._init_db(path, dict(id="legacy-id", slug="legacy", name="Legacy", purpose="fixture",
                           kind="project", created_at=v3.now()))
    with closing(sqlite3.connect(path)) as con, con:
        insert(con, "g", kind="goal")
        insert(con, "removed", parent="g", status="cancelled", removed="before-upgrade")
        dates = [
            ("a", "2026-01-01T00:15:00.999999Z"),
            ("b", "2026-01-01T08:15:00.999998+08:00"),
            ("c", "2026-01-01 00:15:01"),
        ]
        for task, date in dates:
            insert(con, task, parent="g", status="active", updated=date)
        con.execute("INSERT INTO history(operation,target_type,target_id,occurred_at) VALUES(?,?,?,?)",
                    ("legacy_remove", "task", "removed", v3.now()))
        assert not con.execute("SELECT 1 FROM sqlite_schema WHERE name='fact_board_epoch'").fetchone()
        before = {table: con.execute(f"SELECT * FROM {table}").fetchall() for table in ("items", "history", "work")}
    result = call({"work_id": str(path)}, "goal", goal_id="g")
    assert [card["id"] for card in result["data"]["lanes"]["active"]["cards"]] == ["c", "a", "b"]
    assert result["data"]["lanes"]["cancelled"]["count"] == 0
    assert call({"work_id": str(path)}, "evidence", section="history", task_id="removed")["data"]["items"]
    with closing(sqlite3.connect(path)) as con:
        for table, rows in before.items():
            assert con.execute(f"SELECT * FROM {table}").fetchall() == rows
        assert con.execute("PRAGMA user_version").fetchone()[0] == 3
        for lane_id, order, index in (
            ("planned", "position,id", "fact_board_plan"),
            ("active", f"{SECONDS} DESC,{FRACTION} DESC,id DESC", "fact_board_recent"),
            ("cancelled", f"{SECONDS} DESC,{FRACTION} DESC,id DESC", "fact_board_recent"),
        ):
            explains = con.execute(f"""EXPLAIN QUERY PLAN SELECT id,title,updated_at,version FROM items
                WHERE {VISIBLE} AND parent_id IS ? AND ({LANE})=? ORDER BY {order} LIMIT 10""", ("g", lane_id))
            plan = [row[3] for row in explains]
            print(lane_id, plan)
            assert any("SEARCH items USING INDEX " + index in row for row in plan)
            assert not any("TEMP B-TREE" in row for row in plan)


def test_plan_trigger_revisions_and_offline_in_place_restore(board, tmp_path):
    path = board["db_path"]
    initial = lane(board)["data"]["lanes"]["planned"]
    cursor = initial["cursor"]
    with closing(sqlite3.connect(path)) as work, closing(sqlite3.connect(tmp_path / "restore.db")) as backup:
        work.backup(backup)
        before = dict(work.execute("SELECT group_key,revision FROM fact_board_lanes WHERE lane='planned'"))
        proposal = json.loads(v3.plan(dict(action="propose", work=path, request_id="plan", changes=[
            {"op": "update", "item_id": "p00", "title": "new title"},
        ])))
        applied = json.loads(v3.plan(dict(action="apply", work=path, request_id="apply",
                                         proposal_id=proposal["data"]["proposal_id"], confirmation={"summary": "yes"})))
        assert applied["ok"]
        after = dict(work.execute("SELECT group_key,revision FROM fact_board_lanes WHERE lane='planned'"))
        assert after['["g1"]'] == before['["g1"]'] + 1
        assert lane(board, cursor=cursor)["data"]["lanes"]["planned"]["reset"]
        backup.backup(work)
        reset = subprocess.run([sys.executable, "scripts/fact_maintenance.py", "board-reset-cursors",
                                "--work", path], capture_output=True, text=True, check=True)
        assert json.loads(reset.stdout)["work_id"] == board["work_id"]
        assert lane(board, cursor=cursor)["data"]["lanes"]["planned"]["reset"]


def test_read_uses_one_snapshot_for_counts_cards_and_revision(board, monkeypatch):
    from plugin import board_read

    original = board_read._counts
    updated = False

    def concurrent_counts(con, group, selected=None):
        nonlocal updated
        result = original(con, group, selected)
        if not updated:
            with closing(sqlite3.connect(board["db_path"])) as writer, writer:
                insert(writer, "earlier", parent="g1", position=-1)
            updated = True
        return result

    monkeypatch.setattr(board_read, "_counts", concurrent_counts)
    first = lane(board)["data"]["lanes"]["planned"]
    assert first["count"] == 23 and first["cards"][0]["id"] == "p00"
    second = lane(board, cursor=first["cursor"])["data"]["lanes"]["planned"]
    assert second["reset"] and second["count"] == 24 and second["cards"][0]["id"] == "earlier"


def test_task_evidence_scopes_legacy_batch_history(board):
    args = dict(action="append", work=board["work_id"], request_id="batch", records=[
        {"ref": "linked", "kind": "note", "title": "Linked", "body": "task result",
         "links": [{"item_id": "p00", "relation": "evidence"}],
         "files": [{"locator": "output.txt", "storage": "local", "role": "artifact", "purpose": "output"}]},
        {"ref": "other", "kind": "note", "title": "Other", "body": "unrelated",
         "links": [{"item_id": "p01", "relation": "context"}]},
    ])
    made = json.loads(v3.record(args))
    ids = made["data"]["refs"]
    assert [r["id"] for r in call(board, "evidence", section="records", task_id="p00")["data"]["items"]] == [ids["linked"]]
    files = call(board, "evidence", section="files", task_id="p00")["data"]["items"]
    assert [r["locator"] for r in files] == ["output.txt"]
    history = call(board, "evidence", section="history", record_id=ids["linked"])["data"]["items"]
    assert ids["linked"] in history[-1]["after_json"] and ids["other"] not in history[-1]["after_json"]


def test_read_sql_does_not_load_unrelated_payloads(board, monkeypatch):
    from plugin import board_read

    queries = []
    paths = []
    original = board_read.read_only

    def traced(path):
        paths.append(str(path))
        con = original(path)
        con.set_trace_callback(queries.append)
        return con

    monkeypatch.setattr(board_read, "read_only", traced)
    assert json.loads(v3.read({"action": "overview"}))["ok"]
    assert paths == [str(v3._index_path())]
    assert not any("FROM work " in sql or "FROM items " in sql for sql in queries)
    for action, keys in [("work", {}), ("goal", {"goal_id": "g1"}), ("task", {"task_id": "p00"})]:
        paths.clear()
        queries.clear()
        result = call(board, action, **keys)
        print(action, len(queries), len(v3.dumps(result).encode()))
        assert result["ok"] and paths == [str(v3._index_path()), board["db_path"]]
        assert not any("legacy_payload" in sql or "FROM records" in sql or "FROM file_refs" in sql
                       or "FROM history" in sql for sql in queries)
        assert any("description" in sql for sql in queries) == (action == "task")
