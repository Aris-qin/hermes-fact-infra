"""Tests for fact_store.py - SQLite storage layer."""

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from fact_store import (
    central_db_path,
    project_db_path,
    init_project_db,
    init_central_db,
    ensure_project,
    resolve_project_db,
    status_of,
    touch_activity,
    validate_project_dir,
    upsert_journal,
    query_journals,
    _rows,
    _exec,
    _exec_change,
    parse_timestamp_utc,
    now_iso,
)


class TestFactStore(unittest.TestCase):
    """Test the fact_store SQLite layer."""

    def setUp(self):
        """Create temp directories for testing."""
        self.temp_dir = tempfile.mkdtemp(prefix="fact_test_")
        self.project_dir = Path(self.temp_dir) / "test_project"
        self.project_dir.mkdir()
        # 隔离中央库：测试专用路径，绝不碰真实 ~/.hermes/fact-index.db
        self._old_fact_index = os.environ.get("FACT_INDEX_DB")
        self._test_index_db = str(Path(self.temp_dir) / "index" / "fact-index.db")
        os.environ["FACT_INDEX_DB"] = self._test_index_db

    def tearDown(self):
        """Clean up temp files."""
        import shutil
        if self._old_fact_index is None:
            os.environ.pop("FACT_INDEX_DB", None)
        else:
            os.environ["FACT_INDEX_DB"] = self._old_fact_index
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)

    def test_project_db_path(self):
        """Test project_db_path returns correct path."""
        result = project_db_path(str(self.project_dir))
        expected = str(self.project_dir / "fact.db")
        self.assertEqual(result, expected)

    def test_init_project_db(self):
        """Test initializing project database."""
        slug = "test-project"
        db_path = init_project_db(str(self.project_dir), slug)

        # Check file was created
        self.assertTrue(Path(db_path).exists())

        # Check tables exist
        conn = sqlite3.connect(db_path)
        cursor = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        tables = [row[0] for row in cursor.fetchall()]
        conn.close()

        # v2 schema: 4 base tables + goals + events (M2 §3)
        expected_tables = ["decisions", "events", "experiments", "goals", "issues", "meta", "tasks"]
        # sqlite 自动生成的 sqlite_sequence 表不属于业务表，忽略
        self.assertEqual(
            sorted(t for t in tables if t != "sqlite_sequence"),
            expected_tables,
        )

    def test_init_central_db(self):
        """Test initializing central database."""
        db_path = init_central_db()
        self.assertTrue(Path(db_path).exists())

        # Check tables exist
        conn = sqlite3.connect(db_path)
        cursor = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        tables = [row[0] for row in cursor.fetchall()]
        conn.close()

        self.assertIn("journals", tables)
        self.assertIn("project_registry", tables)

    def test_ensure_project(self):
        """Test ensure_project creates and registers project."""
        slug = "test-proj"
        name = "Test Project"
        db_path = ensure_project(str(self.project_dir), slug, name)

        # Check project db exists
        self.assertTrue(Path(db_path).exists())

        # Check registration in central index
        idx = central_db_path()
        rows = _rows(idx, "SELECT * FROM project_registry WHERE slug=?", (slug,))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], name)
        self.assertEqual(rows[0]["db_path"], db_path)

    def test_resolve_project_db_by_path(self):
        """Test resolving project by directory path."""
        slug = "resolve-test"
        db_path = ensure_project(str(self.project_dir), slug)

        # Resolve by path
        resolved = resolve_project_db(str(self.project_dir))
        self.assertEqual(resolved, db_path)

    def test_resolve_project_db_by_slug(self):
        """Test resolving project by slug."""
        slug = "slug-test"
        db_path = ensure_project(str(self.project_dir), slug)

        # Resolve by slug
        resolved = resolve_project_db(slug)
        self.assertEqual(resolved, db_path)

    def test_resolve_project_db_not_found(self):
        """Test resolving non-existent project returns None."""
        result = resolve_project_db("nonexistent-slug-xyz")
        self.assertIsNone(result)

    def test_status_of(self):
        """Test status_of returns correct structure."""
        db_path = init_project_db(str(self.project_dir), "status-test")

        # Insert some test data
        _exec(db_path, "INSERT INTO tasks(title, status) VALUES(?,?)", ("Test task", "todo"))
        _exec(db_path, "INSERT INTO decisions(title) VALUES(?)", ("Test decision",))

        status = status_of(db_path)

        # Check structure
        self.assertIn("tasks", status)
        self.assertIn("decisions", status)
        self.assertIn("issues", status)
        self.assertIn("experiments", status)
        self.assertIn("recent_tasks", status)

        # Check counts
        self.assertEqual(status["tasks"], 1)
        self.assertEqual(status["decisions"], 1)
        self.assertEqual(status["issues"], 0)

    def test_validate_project_dir(self):
        """Test validate_project_dir checks directory existence."""
        # Valid directory
        db_path, err = validate_project_dir(str(self.project_dir))
        self.assertIsNone(err)
        self.assertEqual(db_path, str(self.project_dir / "fact.db"))

        # Non-existent directory
        db_path, err = validate_project_dir("/nonexistent/dir/xyz")
        self.assertIsNotNone(err)
        self.assertIsNone(db_path)
        self.assertIn("不存在", err)

    def test_upsert_journal(self):
        """Test upserting journal records."""
        init_central_db()

        # 幂等：清掉前序运行残留，避免真实中央库累积
        idx = central_db_path()
        _exec(idx, "DELETE FROM journals WHERE name='Test Journal'")

        data = {
            "name": "Test Journal",
            "publisher": "Test Publisher",
            "abbrev": "TJ",
            "issn": "1234-5678",
            "if_value": "5.5",
            "jcr_quartile": "Q1",
        }

        jid = upsert_journal(data)
        self.assertIsNotNone(jid)
        self.assertNotEqual(jid, "?")

        # Query back
        idx = central_db_path()
        rows = _rows(idx, "SELECT * FROM journals WHERE name=?", ("Test Journal",))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["publisher"], "Test Publisher")
        self.assertEqual(rows[0]["if_value"], "5.5")

    def test_query_journals(self):
        """Test querying journals with filters."""
        init_central_db()

        # Insert test data
        upsert_journal({"name": "Journal A", "jcr_quartile": "Q1"})
        upsert_journal({"name": "Journal B", "jcr_quartile": "Q2"})
        upsert_journal({"name": "Another One", "jcr_quartile": "Q1"})

        # Query by quartile
        results = query_journals({"jcr_quartile": "Q1"}, limit=10)
        self.assertEqual(len(results), 2)

        # Query by name
        results = query_journals({"name": "Journal"}, limit=10)
        self.assertEqual(len(results), 2)

    def test_touch_activity(self):
        """Test touch_activity updates last_activity_at."""
        slug = "activity-test"
        db_path = ensure_project(str(self.project_dir), slug)

        # Touch activity
        touch_activity(db_path)

        # Check timestamp was updated
        idx = central_db_path()
        rows = _rows(idx, "SELECT last_activity_at FROM project_registry WHERE slug=?", (slug,))
        self.assertEqual(len(rows), 1)
        self.assertIsNotNone(rows[0]["last_activity_at"])

    def test_now_iso(self):
        """Test now_iso returns valid ISO timestamp."""
        result = now_iso()
        self.assertIsInstance(result, str)
        self.assertIn("T", result)
        self.assertTrue(result.endswith("Z"))

    def test_experiments_has_updated_at(self):
        """Test that experiments table has updated_at column."""
        db_path = init_project_db(str(self.project_dir), "exp-test")

        # Check column exists
        conn = sqlite3.connect(db_path)
        cursor = conn.execute("PRAGMA table_info(experiments)")
        columns = [row[1] for row in cursor.fetchall()]
        conn.close()

        self.assertIn("updated_at", columns)

    def test_exec_change_rowcount(self):
        """FI-1: Test _exec_change returns rowcount correctly."""
        db_path = init_project_db(str(self.project_dir), "rowcount-test")

        # Insert a task
        _exec(db_path, "INSERT INTO tasks(title, status) VALUES(?,?)", ("Task 1", "todo"))

        # Update existing task - should return rowcount=1
        rowcount = _exec_change(db_path, "UPDATE tasks SET status=? WHERE title=?", ("done", "Task 1"))
        self.assertEqual(rowcount, 1)

        # Update non-existent task - should return rowcount=0
        rowcount = _exec_change(db_path, "UPDATE tasks SET status=? WHERE title=?", ("done", "Non-existent"))
        self.assertEqual(rowcount, 0)

    def test_parse_timestamp_utc_formats(self):
        """FI-3: Test parse_timestamp_utc handles mixed formats."""
        from datetime import datetime, timezone

        # ISO 8601 with Z
        dt1 = parse_timestamp_utc("2026-09-01T12:34:56Z")
        self.assertIsNotNone(dt1)
        self.assertEqual(dt1.tzinfo, timezone.utc)
        self.assertEqual(dt1.year, 2026)
        self.assertEqual(dt1.month, 9)

        # ISO 8601 with offset
        dt2 = parse_timestamp_utc("2026-09-01T12:34:56+00:00")
        self.assertIsNotNone(dt2)
        self.assertEqual(dt2.tzinfo, timezone.utc)

        # SQLite naive format (interpreted as UTC)
        dt3 = parse_timestamp_utc("2026-09-01 12:34:56")
        self.assertIsNotNone(dt3)
        self.assertEqual(dt3.tzinfo, timezone.utc)
        self.assertEqual(dt3.year, 2026)

        # Invalid format should return None
        dt4 = parse_timestamp_utc("invalid timestamp")
        self.assertIsNone(dt4)

        # Empty/None should return None
        self.assertIsNone(parse_timestamp_utc(""))
        self.assertIsNone(parse_timestamp_utc(None))

    def test_parse_timestamp_utc_sorting(self):
        """FI-3: Test timestamps can be correctly sorted after parsing."""
        timestamps = [
            "2026-09-01 10:00:00",  # SQLite naive
            "2026-09-01T12:00:00Z",  # ISO Z
            "2026-09-01T08:00:00+00:00",  # ISO with offset
        ]

        parsed = [parse_timestamp_utc(ts) for ts in timestamps]
        self.assertTrue(all(dt is not None for dt in parsed))

        # Should be sortable
        sorted_dts = sorted(parsed)
        self.assertEqual(sorted_dts[0].hour, 8)
        self.assertEqual(sorted_dts[1].hour, 10)
        self.assertEqual(sorted_dts[2].hour, 12)



if __name__ == "__main__":
    unittest.main()
