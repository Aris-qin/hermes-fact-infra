import hashlib
import json
import sqlite3
from pathlib import Path

from plugin import v3
from scripts.completion_harness import _validated_model_args


def _legacy(path: Path):
    path.parent.mkdir(parents=True)
    con = sqlite3.connect(path)
    con.executescript("""
    CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);
    INSERT INTO meta VALUES('slug','legacy-slug');
    INSERT INTO meta VALUES('name','Legacy Name');
    INSERT INTO meta VALUES('purpose','Legacy Purpose');
    CREATE TABLE issues(id INTEGER PRIMARY KEY,issue_key TEXT,title TEXT,status TEXT,severity TEXT,hypothesis TEXT,created_at TEXT);
    INSERT INTO issues VALUES(1,'I-1','Issue','open','high','source hypothesis','old');
    PRAGMA user_version=2;
    """)
    con.commit(); con.close()


def _resign(candidate: Path):
    manifest_path = candidate.parent / "manifest.json"
    con = sqlite3.connect(candidate); con.row_factory = sqlite3.Row
    manifest = json.loads(manifest_path.read_text())
    manifest["logical"] = v3._logical_manifest(con)
    con.close()
    raw = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    manifest_path.write_bytes(raw)
    (candidate.parent / "manifest.sha256").write_text(hashlib.sha256(raw).hexdigest() + "\n")


def test_create_catalog_failure_returns_exact_immutable_receipt(tmp_path, monkeypatch):
    monkeypatch.setenv("FACT_WORKSPACE_ROOT", str(tmp_path / "workspace"))
    monkeypatch.setenv("FACT_INDEX_DB", str(tmp_path / "index.db"))
    monkeypatch.setattr(v3, "_update_catalog", lambda path: "injected catalog failure")
    args = {"action":"create","slug":"exact","purpose":"test","kind":"light","request_id":"create"}
    first = json.loads(v3.HANDLERS["fact_create"](args))
    replay = json.loads(v3.HANDLERS["fact_create"](args))
    con = sqlite3.connect(first["db_path"])
    persisted = json.loads(con.execute("SELECT response_json FROM request_receipts").fetchone()[0])
    con.close()
    assert first == replay == persisted
    assert first["warnings"][0]["code"] == "catalog_refresh_best_effort"


def test_verify_payload_mapping_meta_and_identity_are_backup_derived(tmp_path):
    source = tmp_path / "legacy" / "fact.db"; _legacy(source)
    corruptions = [
        "UPDATE records SET payload_json='{}'",
        "UPDATE legacy_map SET old_key='forged',new_type='item'",
        "UPDATE legacy_meta SET value='forged' WHERE key='purpose'",
        "UPDATE work SET purpose='forged'",
    ]
    for index, sql in enumerate(corruptions):
        candidate = Path(v3.migrate_candidate(source, tmp_path / f"candidate-{index}"))
        con = sqlite3.connect(candidate); con.execute(sql); con.commit(); con.close()
        _resign(candidate)
        assert not v3.verify_candidate(candidate)["ok"]


def test_model_isolation_allows_omitted_root_and_contains_relative_work(tmp_path):
    root=tmp_path / "fixture"; workspace=root / "workspace"; workspace.mkdir(parents=True)
    args, error=_validated_model_args("fact_create", {"action":"create"}, root, str(workspace))
    assert error is None and "root_path" not in args
    args, error=_validated_model_args("fact_create", {"root_path":str(workspace / ".." / "workspace")}, root, str(workspace))
    assert error is None
    args, error=_validated_model_args("fact_read", {"work":"work/demo/fact.db"}, root, str(workspace))
    assert error is None and args["work"] == str((workspace / "work/demo/fact.db").resolve())
    _, error=_validated_model_args("fact_read", {"work":"../../escape/fact.db"}, root, str(workspace))
    assert error == "work path escapes the fixture root"
