import os
import subprocess
import sys
from pathlib import Path


def test_bare_collection_has_no_legacy_e2e_side_effects(tmp_path):
    marker = tmp_path / "workspace"
    env = dict(os.environ, FACT_E2E_ISOLATED_ROOT=str(marker), TMPDIR=str(tmp_path))
    result = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "scripts/e2e_m1m3_test.py"],
        cwd=Path(__file__).resolve().parents[2], env=env, capture_output=True, text=True)
    assert result.returncode in {0, 5}
    assert not marker.exists()
