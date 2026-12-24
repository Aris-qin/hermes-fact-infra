from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest


REPO = Path(__file__).resolve().parents[2]


def test_sdk_probe_registers_and_completes_the_original_task(tmp_path):
    source = os.environ.get("FI_HERMES_SOURCE")
    if not source and not os.environ.get("FI_HERMES_SDK_DEPS"):
        pytest.skip("real Hermes registration requires the checkout and isolated SDK dependencies")
    assert source and os.environ.get("FI_HERMES_SDK_DEPS")

    result = subprocess.run(
        [sys.executable, "scripts/completion_harness.py", "sdk", "--root", str(tmp_path)],
        cwd=REPO, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    probe = json.loads(result.stdout)
    assert probe["ok"]
    assert probe["plugin_context_class"] == "hermes_cli.plugins_context.PluginContext"
    assert Path(probe["plugin_context_source"]).is_relative_to(Path(source).resolve())
    from ruamel.yaml import YAML

    manifest = YAML(typ="safe").load(REPO / "plugin" / "plugin.yaml")
    assert probe["plugin_version"] == manifest["version"]
    assert probe["registered_tools"] == ["fact_create", "fact_read", "fact_plan", "fact_record", "fact_finish"]
    assert probe["registered_skills"] == ["fact-infra:fact-workflow"]
    assert probe["direct_reads"] == dict.fromkeys(("overview", "work", "goal", "task", "record", "evidence"), True)
    assert probe["retired_current"] == "VALIDATION_ERROR"
    lifecycle = probe["lifecycle"]
    assert lifecycle["status"] == "completed" and lifecycle["task_status"] == "done"
    (work_db,) = (tmp_path / "workspace").glob("**/fact.db")
    with closing(sqlite3.connect(work_db.as_uri() + "?mode=ro", uri=True)) as con:
        [(task_id, status, completed_at)] = con.execute(
            "SELECT id,status,completed_at FROM items WHERE kind='task'"
        ).fetchall()
    assert (task_id, status, completed_at) == (lifecycle["task_id"], "done", lifecycle["task_completed_at"])
    assert completed_at
