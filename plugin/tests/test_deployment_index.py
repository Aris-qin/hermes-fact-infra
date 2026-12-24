"""Central navigation remains shared across Hermes profiles on upgrade."""
from pathlib import Path
from plugin import v3


def test_secondary_profile_uses_shared_index(monkeypatch, tmp_path):
    monkeypatch.delenv('FACT_INDEX_DB', raising=False)
    home = tmp_path / '.hermes' / 'profiles' / 'qa-named'
    monkeypatch.setenv('HERMES_HOME', str(home))
    assert v3._index_path() == tmp_path / '.hermes' / 'fact-index.db'


def test_explicit_index_override_wins(monkeypatch, tmp_path):
    monkeypatch.setenv('FACT_INDEX_DB', str(tmp_path / 'explicit.db'))
    monkeypatch.setenv('HERMES_HOME', str(tmp_path / '.hermes/profiles/qa-named'))
    assert v3._index_path() == tmp_path / 'explicit.db'


def test_standalone_isolated_home_stays_isolated(monkeypatch, tmp_path):
    monkeypatch.delenv('FACT_INDEX_DB', raising=False)
    monkeypatch.setenv('HERMES_HOME', str(tmp_path / 'isolated-home'))
    assert v3._index_path() == tmp_path / 'isolated-home/fact-index.db'
