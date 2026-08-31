import os
import sqlite3
from pathlib import Path

import pytest


@pytest.fixture
def fact_index_db(monkeypatch, tmp_path):
    path = tmp_path / "index" / "fact-index.db"
    monkeypatch.setenv("FACT_INDEX_DB", str(path))
    monkeypatch.setenv("FACT_PROJECTS_ROOT", str(tmp_path))
    return path


@pytest.fixture
def project_factory(tmp_path):
    def make(slug="test-project", *, with_db=True):
        project_dir = tmp_path / slug
        project_dir.mkdir()
        if with_db:
            db_path = project_dir / "fact.db"
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE marker (id INTEGER)")
            conn.commit()
            conn.close()
        return project_dir
    return make
