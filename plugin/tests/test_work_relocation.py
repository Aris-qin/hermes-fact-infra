import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from plugin import v3
from scripts.work_relocation import apply_relocations, preview_relocations


@pytest.fixture
def index(tmp_path, monkeypatch):
    index_path = tmp_path / "index.db"
    monkeypatch.setenv("FACT_INDEX_DB", str(index_path))
    monkeypatch.setenv("FACT_WORKSPACE_ROOT", str(tmp_path / "before"))
    return index_path


def create(slug):
    result = json.loads(v3.create({"action": "create", "slug": slug, "purpose": "fixture",
                                  "kind": "light", "request_id": "create-" + slug}))
    assert result["ok"], result
    return result["work_id"], Path(result["db_path"])


def move(path, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    path.parent.rename(destination)
    return destination / "fact.db"


def registered_path(index, work_id):
    with closing(sqlite3.connect(index)) as connection:
        return connection.execute("SELECT db_path FROM work_registry WHERE work_id=?", (work_id,)).fetchone()[0]


def cli(*args):
    command = Path(__file__).resolve().parents[2] / "scripts" / "fact_maintenance.py"
    process = subprocess.run([sys.executable, str(command), *map(str, args)],
                             capture_output=True, text=True, timeout=10, check=True)
    return json.loads(process.stdout)


def test_cli_relocates_nested_work_preserves_alias_and_replays(index, tmp_path):
    work_id, old = create("fixture")
    with closing(sqlite3.connect(index)) as connection, connection:
        connection.execute("INSERT INTO work_aliases VALUES (?,?)", ("legacy-fixture", work_id))
    folder = tmp_path / "新项目 #1"
    new = move(old, folder / "nested" / "work")
    work_digest = hashlib.sha256(new.read_bytes()).hexdigest()
    before = index.read_bytes()

    plan = cli("relocate-preview", "--index", index, "--workspace", folder, "--work", work_id)
    assert index.read_bytes() == before
    assert [entry["action"] for entry in plan["entries"]] == ["relocate"]
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(json.dumps(plan))

    result = cli("relocate-apply", "--index", index, "--plan", plan_file)
    assert result["applied"] == [work_id]
    assert registered_path(Path(result["backup"]), work_id) == str(old)
    assert registered_path(index, work_id) == str(new)
    assert hashlib.sha256(new.read_bytes()).hexdigest() == work_digest
    catalog = json.loads(Path(result["catalog"]).read_text())
    assert catalog["works"][0]["db_path"] == str(new)
    assert catalog["aliases"] == [{"alias": "legacy-fixture", "work_id": work_id}]
    for selector in (work_id, "fixture", "legacy-fixture"):
        response = json.loads(v3.read({"action": "work", "work": selector}))
        assert response["data"]["work"]["id"] == work_id

    replay = cli("relocate-apply", "--index", index, "--plan", plan_file)
    assert replay["applied"] == []
    assert replay["already_applied"] == [work_id]
    assert replay["backup"] is None


def test_write_after_move_reports_refresh_failure_in_logs(index, tmp_path, caplog):
    work_id, old = create("moved")
    new = move(old, tmp_path / "new")
    request = {"action": "append", "work": str(new), "request_id": "after-move",
               "records": [{"kind": "note", "title": "Fixture", "body": "Recorded"}]}
    response = json.loads(v3.record(request))
    assert response["ok"]
    assert json.loads(v3.record(request)) == response
    assert "Fact catalog refresh failed" in caplog.text
    assert "IDENTITY_CONFLICT" in caplog.text
    assert registered_path(index, work_id) == str(old)


def test_duplicate_and_version_and_status_conflicts_are_reported(index, tmp_path):
    duplicate_id, duplicate_old = create("duplicate")
    changed_id, changed_old = create("changed")
    folder = tmp_path / "after"
    duplicate = move(duplicate_old, folder / "nested" / "first")
    copied = folder / "second" / "fact.db"
    copied.parent.mkdir()
    shutil.copyfile(duplicate, copied)
    changed = move(changed_old, folder / "third")
    with closing(sqlite3.connect(changed)) as connection, connection:
        connection.execute("UPDATE work SET revision=revision+1,status='archived'")

    plan = preview_relocations(index, [folder])
    by_id = {entry["registered"]["work_id"]: entry for entry in plan["entries"]}
    assert by_id[duplicate_id]["issues"] == ["duplicate_work_id"]
    assert by_id[changed_id]["issues"] == ["revision_changed", "status_changed"]
    assert apply_relocations(index, plan)["applied"] == []
    assert registered_path(index, duplicate_id) == str(duplicate_old)
    assert registered_path(index, changed_id) == str(changed_old)


def test_changed_plan_rolls_back_entire_batch(index, tmp_path):
    alpha_id, alpha_old = create("alpha")
    beta_id, beta_old = create("beta")
    folder = tmp_path / "after"
    move(alpha_old, folder / "alpha")
    beta = move(beta_old, folder / "beta")
    plan = preview_relocations(index, [folder])

    with closing(sqlite3.connect(beta)) as connection, connection:
        connection.execute("UPDATE work SET revision=revision+1")
    with pytest.raises(ValueError, match="plan is stale"):
        apply_relocations(index, plan)

    assert registered_path(index, alpha_id) == str(alpha_old)
    assert registered_path(index, beta_id) == str(beta_old)
    assert list(index.parent.glob("*.pre-relocate-*.bak")) == []


def test_scan_error_prevents_a_previously_ready_relocation(index, tmp_path):
    work_id, old = create("fixture")
    folder = tmp_path / "after"
    move(old, folder / "fixture")
    missing_root = tmp_path / "offline-workspace"
    plan = preview_relocations(index, [folder, missing_root])
    assert plan["scan_errors"][0]["path"] == str(missing_root)
    with pytest.raises(ValueError, match="scan errors"):
        apply_relocations(index, plan)
    assert registered_path(index, work_id) == str(old)


def test_catalog_error_reports_committed_paths(index, tmp_path, monkeypatch):
    work_id, old = create("catalog")
    folder = tmp_path / "after"
    new = move(old, folder / "catalog")
    plan = preview_relocations(index, [folder])

    def fail(_index):
        raise OSError("fixture export error")

    monkeypatch.setattr("scripts.work_relocation.rebuild_catalog", fail)
    result = apply_relocations(index, plan)
    assert result["applied"] == [work_id]
    assert result["catalog_error"] == "fixture export error"
    assert registered_path(index, work_id) == str(new)


def test_project_uses_multiple_folders_and_rechecks_registry(index, tmp_path):
    work_id, old = create("work")
    primary = tmp_path / "primary"
    secondary = tmp_path / "secondary"
    primary.mkdir()
    new = move(old, secondary / "nested")
    project_db = tmp_path / "projects.db"
    with closing(sqlite3.connect(project_db)) as projects, projects:
        projects.executescript("""
            CREATE TABLE projects(id TEXT PRIMARY KEY,slug TEXT UNIQUE,primary_path TEXT);
            CREATE TABLE project_folders(project_id TEXT,path TEXT);
        """)
        projects.execute("INSERT INTO projects VALUES (?,?,?)", ("project-id", "project-slug", str(primary)))
        projects.execute("INSERT INTO project_folders VALUES (?,?)", ("project-id", str(secondary)))
    plan = preview_relocations(index, project_db=project_db, project="project-slug")
    assert plan["project"]["id"] == "project-id"
    assert plan["entries"][0]["candidates"][0]["path"] == str(new)
    assert plan["entries"][0]["action"] == "relocate"
    with closing(sqlite3.connect(project_db)) as projects, projects:
        projects.execute("DELETE FROM project_folders")
    with pytest.raises(ValueError, match="Project folders changed"):
        apply_relocations(index, plan)
    assert registered_path(index, work_id) == str(old)
