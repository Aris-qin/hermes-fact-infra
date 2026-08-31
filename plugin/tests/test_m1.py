import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from plugin import _h_fact_index, _h_fact_rebind, _h_fact_status
from plugin import fact_store as fs


def test_t4_directory_without_db_returns_none_without_creating_file(tmp_path, fact_index_db):
    project = tmp_path / "empty"
    project.mkdir()
    assert fs.resolve_project_db(str(project)) is None
    assert not (project / "fact.db").exists()
    payload = json.loads(_h_fact_status({"project": str(project)}))
    assert "目录存在但无 fact.db" in payload["error"]
    # P8 治本核心断言：handler 报错后也不得静默建库
    assert not (project / "fact.db").exists(), "fact_status 不应创建 fact.db"


def test_t8_concurrent_write_waits_for_lock(tmp_path, fact_index_db):
    """双连接写冲突：B 在 timeout=30 的 busy_timeout 保护下等待 A 释放后成功（R3 修正案）。"""
    import threading
    import time

    project = tmp_path / "concurrent"
    project.mkdir()
    db = project / "fact.db"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.commit()
    conn.close()

    conn_a = sqlite3.connect(str(db), timeout=3)
    conn_a.execute("BEGIN IMMEDIATE")  # A 持写锁
    result = {}

    def writer_b():
        b = sqlite3.connect(str(db), timeout=3)
        t0 = time.time()
        try:
            b.execute("INSERT INTO meta(key, value) VALUES('b', '1')")
            b.commit()
            result["b"] = f"ok after {time.time() - t0:.2f}s"
        except sqlite3.OperationalError as exc:
            result["b"] = f"error: {exc}"
        finally:
            b.close()

    t = threading.Thread(target=writer_b)
    t.start()
    time.sleep(0.5)  # 确保 B 已进入锁等待
    conn_a.commit()  # A 释放锁
    t.join(timeout=5)
    conn_a.close()
    assert result["b"].startswith("ok"), f"B 应等待 A 释放后写入成功，实际: {result['b']}"


def test_t5_zero_byte_db_is_rejected(tmp_path, fact_index_db):
    db = tmp_path / "fact.db"
    db.touch()
    try:
        fs._get_conn(str(db))
    except ValueError as exc:
        assert "0 字节" in str(exc)
    else:
        raise AssertionError("zero-byte DB was accepted")


def test_t12_index_marks_missing_path(tmp_path, fact_index_db):
    fs.init_central_db()
    fs._exec(str(fact_index_db),
             "INSERT INTO project_registry(slug, db_path, status) VALUES(?,?,?)",
             ("lost", str(tmp_path / "missing" / "fact.db"), "active"))
    payload = json.loads(_h_fact_index({}))
    row = next(r for r in payload["projects"] if r["slug"] == "lost")
    assert row["path_ok"] is False
    assert "fact_rebind" in row["提示"]


def test_t13_rebind_repairs_dead_path(tmp_path, fact_index_db):
    fs.init_central_db()
    root = tmp_path / "project"
    root.mkdir()
    actual = root / "nested" / "fact.db"
    actual.parent.mkdir()
    conn = sqlite3.connect(actual)
    conn.execute("CREATE TABLE marker (id INTEGER)")
    conn.commit()
    conn.close()
    fs._exec(str(fact_index_db),
             "INSERT INTO project_registry(slug, db_path, status) VALUES(?,?,?)",
             ("project", str(root / "old" / "fact.db"), "active"))
    payload = json.loads(_h_fact_rebind({"project": "project"}))
    assert payload["ok"] is True
    assert payload["after"] == str(actual)
    assert fs.resolve_project_db("project") == str(actual)
