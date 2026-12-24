from pathlib import Path


def test_public_release_excludes_the_legacy_manual_e2e():
    root = Path(__file__).resolve().parents[2]
    assert not (root / "scripts" / "e2e_m1m3_test.py").exists()
