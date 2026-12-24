import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from plugin import v3


def call(name, args):
    return json.loads(v3.HANDLERS[name](args))


def create_args(root, request_id="create"):
    return {"action": "create", "slug": "atomic", "name": "Atomic", "purpose": "test",
            "kind": "project", "root_path": str(root), "request_id": request_id}


def test_creation_is_atomic_no_clobber_and_concurrent_retry_exact(tmp_path, monkeypatch):
    monkeypatch.setenv("FACT_INDEX_DB", str(tmp_path / "index.db"))
    args = create_args(tmp_path / "workspace")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: call("fact_create", args), range(2)))
    assert results[0] == results[1]
    db_path = Path(results[0]["db_path"])
    con = sqlite3.connect(db_path)
    assert con.execute("pragma integrity_check").fetchone()[0] == "ok"
    assert con.execute("select count(*) from history where operation='create'").fetchone()[0] == 1
    assert con.execute("select count(*) from request_receipts").fetchone()[0] == 1
    con.close()
    assert not list(db_path.parent.parent.glob(".fact-create-*"))


def test_creation_abrupt_exit_never_publishes_incomplete_db(tmp_path):
    root = tmp_path / "workspace"
    index = tmp_path / "index.db"
    code = """
import json, os
from plugin import v3
args=json.loads(os.environ['ARGS'])
print(v3.HANDLERS['fact_create'](args))
"""
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).parents[2]), ARGS=json.dumps(create_args(root)),
               FACT_INDEX_DB=str(index), FACT_FAULT_POINT="create_before_publish")
    failed = subprocess.run([sys.executable, "-c", code], env=env, text=True, capture_output=True)
    assert failed.returncode != 0
    assert not (root / "projects" / "atomic" / "fact.db").exists()
    env["FACT_FAULT_POINT"] = "create_after_publish"
    failed = subprocess.run([sys.executable, "-c", code], env=env, text=True, capture_output=True)
    assert failed.returncode != 0
    db_path = root / "projects" / "atomic" / "fact.db"
    assert db_path.is_file()
    assert call("fact_create", create_args(root))["ok"]


def test_public_limits_reject_before_filesystem_touch(tmp_path, monkeypatch):
    monkeypatch.setenv("FACT_INDEX_DB", str(tmp_path / "index.db"))
    root = tmp_path / "workspace"
    bad = create_args(root)
    bad["purpose"] = {"nested": {"too": {"deep": [[[[[[[[[[[[1]]]]]]]]]]]]}}}
    result = call("fact_create", bad)
    assert result["error"]["code"] == "VALIDATION_ERROR"
    assert not root.exists() and not (tmp_path / "index.db").exists()
    bad = create_args(root)
    bad["name"] = "x" * 1001
    assert call("fact_create", bad)["error"]["code"] == "VALIDATION_ERROR"
    bad = create_args(root)
    bad["kind"] = True
    assert call("fact_create", bad)["error"]["code"] == "VALIDATION_ERROR"


def _legacy(path):
    path.parent.mkdir()
    con = sqlite3.connect(path)
    con.executescript("""
      CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT); INSERT INTO meta VALUES('schema_version','2');
      CREATE TABLE goals(id INTEGER PRIMARY KEY,title TEXT,status TEXT,parent_goal_id INTEGER,position INTEGER,created_at TEXT,completed_at TEXT);
      CREATE TABLE tasks(id INTEGER PRIMARY KEY,title TEXT,status TEXT,notes TEXT,goal_id INTEGER,completed_at TEXT,created_at TEXT,updated_at TEXT);
      CREATE TABLE issues(id INTEGER PRIMARY KEY,issue_key TEXT,title TEXT,status TEXT,severity TEXT,hypothesis TEXT,workaround TEXT,resolved_at TEXT,goal_id INTEGER,created_at TEXT,updated_at TEXT);
      CREATE TABLE experiments(id INTEGER PRIMARY KEY,issue_key TEXT,name TEXT,input_config TEXT,expected_result TEXT,actual_result TEXT,verdict TEXT,run_at TEXT,notes TEXT,goal_id INTEGER,created_at TEXT,updated_at TEXT);
      INSERT INTO goals VALUES(1,'G','active',NULL,1,'raw',NULL);
      INSERT INTO tasks VALUES(2,'T','done',NULL,1,'done','made','changed');
      INSERT INTO issues VALUES(3,'I-1','I','open','high',NULL,NULL,NULL,1,'made','changed');
      INSERT INTO experiments VALUES(4,'I-1','E','{}','yes','yes','pass','run',NULL,1,'made','changed');
    """)
    con.commit(); con.close()


def test_migration_manifest_and_relationship_corruption_detected(tmp_path):
    source = tmp_path / "legacy" / "fact.db"
    _legacy(source)
    candidate = Path(v3.migrate_candidate(source, tmp_path / "candidate"))
    assert v3.verify_candidate(candidate)["ok"]
    con = sqlite3.connect(candidate)
    con.execute("delete from record_relations")
    con.commit(); con.close()
    assert not v3.verify_candidate(candidate)["ok"]
    candidate = Path(v3.migrate_candidate(source, tmp_path / "candidate2"))
    manifest = candidate.parent / "manifest.json"
    data = json.loads(manifest.read_text())
    data["schema"] = 0
    manifest.write_text(json.dumps(data))
    assert not v3.verify_candidate(candidate)["ok"]
