import sqlite3
import threading
import time

import pytest

from plugin import fact_store as fs


def _tables(db_path):
    with sqlite3.connect(db_path) as conn:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_t1_fresh_init_has_v2_tables(make_project):
    project = make_project("fresh", "empty")
    db = fs.init_project_db(str(project), "fresh")
    with sqlite3.connect(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
    assert {"goals", "events"}.issubset(_tables(db))


def test_t2_v1_auto_migrates_and_preserves_counts(make_project):
    project = make_project("v1", "v1")
    db = project / "fact.db"
    fs.init_project_db(str(project), "v1")
    with sqlite3.connect(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        for table in ("tasks", "decisions", "issues", "experiments"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 2
    assert (project / "fact.db.pre-v2.bak").exists()


def test_t3_legacy_experiment_migration_adds_updated_at(make_project):
    project = make_project("legacy-exp", "legacy-exp")
    fs.init_project_db(str(project), "legacy-exp")
    with sqlite3.connect(project / "fact.db") as conn:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(experiments)")}
    assert "updated_at" in columns


def test_t7_goals_status_check(make_project):
    project = make_project("checks", "v2")
    db = fs.init_project_db(str(project), "checks")
    with sqlite3.connect(db) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO goals(title, status) VALUES('bad', 'xxx')")


def test_t8_concurrent_writes_wait_then_succeed(make_project):
    project = make_project("concurrent", "v2")
    db = fs.init_project_db(str(project), "concurrent")
    a = sqlite3.connect(db, timeout=3, check_same_thread=False)
    b_result = {}
    a.execute("BEGIN IMMEDIATE")

    def writer():
        b = sqlite3.connect(db, timeout=3)
        try:
            b.execute("INSERT INTO tasks(title) VALUES('from-b')")
            b.commit()
            b_result["ok"] = True
        except Exception as exc:  # pragma: no cover - assertion reports details
            b_result["error"] = exc
        finally:
            b.close()

    thread = threading.Thread(target=writer)
    thread.start()
    time.sleep(0.25)
    a.commit()
    thread.join(timeout=5)
    a.close()
    assert not thread.is_alive()
    assert b_result.get("ok"), b_result.get("error")


def test_t11_failed_migration_rolls_back_and_keeps_backup(make_project, monkeypatch):
    project = make_project("broken", "v1")
    db = project / "fact.db"

    def fail(_conn):
        raise fs.MigrationError("forced failure")

    monkeypatch.setattr(fs, "_step_1_1_to_2", fail)
    with pytest.raises(fs.MigrationError):
        fs.init_project_db(str(project), "broken")
    with sqlite3.connect(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
    assert (project / "fact.db.pre-v2.bak").exists()


def test_t15_v2_is_usable_by_v1_style_code(make_project):
    project = make_project("compat", "v2")
    db = fs.init_project_db(str(project), "compat")
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO tasks(title) VALUES('legacy task')")
        conn.execute("INSERT INTO decisions(title) VALUES('legacy decision')")
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 3


def test_t16_central_legacy_migration_preserves_registry(make_project):
    make_project("central", "legacy-central")
    db = fs.init_central_db()
    with sqlite3.connect(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM project_registry").fetchone()[0] == 5
        indexes = {r[1] for r in conn.execute("PRAGMA index_list(journals)")}
        assert "idx_journals_name" in indexes
        assert conn.execute("SELECT COUNT(*) FROM journals").fetchone()[0] == 1
