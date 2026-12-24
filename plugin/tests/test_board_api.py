from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys

import pytest

from plugin import v3
from plugin.tests.test_board_read import board, call


@pytest.fixture
def api(board, tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    projects_db = pytest.importorskip("hermes_cli.projects_db")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from hermes_cli.plugin_host_http_auth import with_hosted_admission

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    folder = str(Path(board["db_path"]).parent)
    with projects_db.connect_closing(home / "projects.db") as con:
        project = projects_db.create_project(con, name="Visible Project", folders=[folder])
        other = projects_db.create_project(con, name="No Fact", folders=[str(tmp_path / "other")])
        private = projects_db.create_project(con, name="Private", folders=[str(tmp_path / "private")])
        with con:
            con.execute("UPDATE project_agents SET profile='other' WHERE project_id=?", (private,))

    # Hermes loads dashboard code by file, with a synthetic top-level module name.
    name = "hermes_dashboard_plugin_fact-infra"
    source = Path(__file__).resolve().parents[1] / "dashboard" / "plugin_api.py"
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    app = FastAPI()
    app.include_router(module.router, prefix="/api/plugins/fact-infra")
    authorized = TestClient(with_hosted_admission(app, True))
    denied = TestClient(with_hosted_admission(app, False))
    prefix = "/api/plugins/fact-infra/board"
    return authorized, denied, prefix, project, other, private


def test_rest_and_registered_tool_share_direct_read(api, board):
    client, denied, prefix, project, other, private = api
    assert denied.get(f"{prefix}/projects").status_code == 401
    projects = client.get(f"{prefix}/projects").json()["data"]
    assert {p["id"] for p in projects["projects"]} == {project, other}
    assert client.get(f"{prefix}/projects/{private}/works").status_code == 404
    works = client.get(f"{prefix}/projects/{project}/works").json()["data"]["works"]
    assert [w["work_id"] for w in works] == [board["work_id"]]
    assert "db_path" not in works[0]
    payload = dict(context=projects["context"], action="goal", work=board["work_id"], goal_id="g1")
    assert denied.post(f"{prefix}/projects/{project}/read", json=payload).status_code == 401
    assert client.post(f"{prefix}/projects/{project}/read", json=payload).json() == call(board, "goal", goal_id="g1")
    denied_work = client.post(f"{prefix}/projects/{other}/read", json=payload)
    assert denied_work.json()["error"]["code"] == "WORK_NOT_FOUND"
    assert client.post(f"{prefix}/projects/{project}/read",
                       json={**payload, "context": "old"}).json()["error"]["code"] == "STALE_CONTEXT"
    assert client.post(f"{prefix}/projects/{project}/read",
                       json={**payload, "action": "current"}).json()["error"]["code"] == "VALIDATION_ERROR"
    assert client.post(f"{prefix}/projects/{project}/read",
                       json={**payload, "work": board["db_path"]}).json()["error"]["code"] == "WORK_NOT_FOUND"
    Path(board["db_path"]).unlink()
    assert client.post(f"{prefix}/projects/{project}/read", json=payload).json()["error"]["code"] == "BROKEN_BINDING"


def test_old_execution_routes_are_gone(api):
    client, _, _, project, *_ = api
    assert client.get("/api/plugins/fact-infra/kanban/projects").status_code == 404
    assert client.post(f"/api/plugins/fact-infra/kanban/projects/{project}/execute", json={}).status_code == 404


def move(api, work, item, operation, version=1, *, group="g1", request=None, denied=False, **extra):
    client, unauthorized, prefix, project, *_ = api
    context = client.get(f"{prefix}/projects").json()["data"]["context"]
    payload = dict(context=context, work=work["work_id"], task_id=item, goal_id=group,
                   operation=operation, expected_version=version, request_id=request or operation+item, **extra)
    return (unauthorized if denied else client).post(f"{prefix}/projects/{project}/move", json=payload)


def test_write_authorized_versioned_and_audits_only_task(api, board, monkeypatch, tmp_path):
    def bad_audit(*args):
        pytest.fail("Board operation scanned all entities")

    # Patch the service copy loaded by the actual dashboard import shape.
    loaded = sys.modules["hermes_dashboard_plugin_fact-infra"]
    monkeypatch.setattr(loaded.v3, "_entity_state", bad_audit)
    assert move(api, board, "p00", "start", denied=True).status_code == 401
    assert move(api, board, "p00", "start", group="g2").json()["error"]["code"] == "GROUP_CONFLICT"
    assert move(api, board, "p00", "start", version=2).json()["error"]["code"] == "VERSION_CONFLICT"
    assert move(api, board, "p00", "warp").json()["error"]["code"] == "VALIDATION_ERROR"
    assert move(api, board, "p00", "cancel").json()["error"]["code"] == "CONFIRMATION_REQUIRED"
    started = move(api, board, "p00", "start").json()
    assert started["data"]["status"] == "active"
    assert move(api, board, "p00", "start").json() == started
    assert move(api, board, "p00", "return", 2, request="startp00").json()["error"]["code"] == "CONFLICT"
    assert move(api, board, "p00", "return", 2).json()["data"]["status"] == "planned"
    assert move(api, board, "p00", "complete", 3).json()["data"]["status"] == "done"
    assert move(api, board, "p00", "return", 4, request="illegal-return").json()["error"]["code"] == "INVALID_TRANSITION"
    assert move(api, board, "p00", "reopen", 4).json()["data"]["status"] == "planned"
    assert move(api, board, "p00", "cancel", 5, confirmed=True, reason="Scope change").json()["data"]["status"] == "cancelled"
    assert move(api, board, "p00", "restore", 6).json()["data"]["status"] == "planned"
    assert move(api, board, "hidden", "restore").json()["error"]["code"] == "NOT_FOUND"
    assert move(api, board, "unassigned", "return", group=None).json()["data"]["goal_id"] is None
    events = call(board, "evidence", section="history", task_id="p00")["data"]["items"]
    assert [row["operation"] for row in events] == [
        "board_start", "board_return", "board_complete", "board_reopen", "board_cancel", "board_restore"
    ]
    assert json.loads(events[4]["after_json"])["reason"] == "Scope change"
    assert not list(tmp_path.rglob("*kanban*"))


def test_reopen_requires_fresh_dependencies_even_with_valid_proposal(api, board):
    with closing(sqlite3.connect(board["db_path"])) as con, con:
        con.executemany("INSERT INTO dependencies VALUES(?,?)",
                        [("a1", "p00"), ("a2", "p00"), ("p02", "p00")])

    def prepare(item):
        return json.loads(v3.finish(dict(action="prepare", work=board["work_id"], target_type="task",
                                         target_id=item, request_id="prepare-"+item)))["data"]["proposal_id"]

    assert move(api, board, "p02", "start").json()["error"]["details"]["blockers"][0]["id"] == "p00"
    assert move(api, board, "p02", "complete").json()["error"]["code"] == "DEPENDENCY_BLOCKED"
    assert move(api, board, "p00", "complete").json()["ok"]
    assert move(api, board, "a2", "complete").json()["ok"]
    pending = prepare("a1")
    original = call(board, "task", task_id="a1")["data"]
    completed = call(board, "task", task_id="a2")["data"]
    assert move(api, board, "p00", "reopen", 2).json()["ok"]
    assert call(board, "task", task_id="a2")["data"] == completed
    assert move(api, board, "a1", "complete", 2).json()["error"]["code"] == "DEPENDENCY_BLOCKED"

    def confirm():
        return json.loads(v3.finish(dict(action="confirm", work=board["work_id"], proposal_id=pending,
                                         confirmation={"summary": "Verified"}, request_id="finish-a1")))

    assert confirm()["error"]["code"] == "DEPENDENCY_BLOCKED"
    assert call(board, "task", task_id="a1")["data"] == original
    with closing(sqlite3.connect(board["db_path"])) as con:
        assert con.execute("SELECT status FROM proposals WHERE id=?", (pending,)).fetchone()[0] == "pending"
    assert move(api, board, "p00", "complete", 3, request="recomplete").json()["ok"]
    assert move(api, board, "a1", "complete", 2).json()["data"]["proposal_id"] == pending
    assert confirm()["data"]["proposal_id"] == pending
    assert move(api, board, "a0", "complete").json()["error"]["code"] == "STALE_PROPOSAL"


def test_concurrent_writes_and_rollback_preserve_lane_revisions(api, board, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from plugin.tests.test_board_read import lane

    cursor = lane(board)["data"]["lanes"]["planned"]["cursor"]
    monkeypatch.setenv("FACT_FAULT_POINT", "receipt")
    refused = move(api, board, "p00", "start")
    assert refused.json()["error"]["code"] == "INJECTED_RECEIPT_FAILURE"
    assert not lane(board, cursor=cursor)["data"]["lanes"]["planned"]["reset"]
    assert call(board, "task", task_id="p00")["data"]["version"] == 1
    monkeypatch.delenv("FACT_FAULT_POINT")
    with ThreadPoolExecutor(max_workers=3) as threads:
        writes = list(threads.map(lambda item: move(api, board, item, "start").json(), ["p00", "p00", "p01"]))
    assert all(result["ok"] for result in writes)
    assert writes[0] == writes[1]
    with closing(sqlite3.connect(board["db_path"])) as con:
        assert con.execute("SELECT count(*) FROM history WHERE operation='board_start'").fetchone()[0] == 2
        assert con.execute("SELECT count(*) FROM history WHERE target_id='p00'").fetchone()[0] == 1
    assert lane(board, cursor=cursor)["data"]["lanes"]["planned"]["reset"]


def test_stale_proposal_and_unsupported_legacy_moves(api, board):
    prepared = json.loads(v3.finish(dict(action="prepare", work=board["work_id"], target_type="task",
                                        target_id="a1", request_id="prepare")))
    assert prepared["ok"]
    with closing(sqlite3.connect(board["db_path"])) as con, con:
        con.execute("UPDATE items SET title='Changed',version=version+1 WHERE id='a1'")
    assert move(api, board, "a1", "complete", 3).json()["error"]["code"] == "STALE_PROPOSAL"
    assert move(api, board, "a1", "return", 3).json()["error"]["code"] == "INVALID_TRANSITION"
    assert move(api, board, "p22", "start").json()["error"]["code"] == "INVALID_TRANSITION"
    assert call(board, "task", task_id="a1")["data"]["status"] == "awaiting_confirmation"
