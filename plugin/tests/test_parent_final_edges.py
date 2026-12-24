import sys,sqlite3,json,hashlib
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from plugin import v3

def test_create_receipt_never_changes_after_publication(tmp_path,monkeypatch):
 monkeypatch.setenv('FACT_WORKSPACE_ROOT',str(tmp_path/'workspace'));monkeypatch.setenv('FACT_INDEX_DB',str(tmp_path/'index.db'))
 args={'action':'create','kind':'light','slug':'edge','purpose':'test','request_id':'edge'};observed=[]
 def catalog(path):
  con=sqlite3.connect(path);observed.append(json.loads(con.execute('select response_json from request_receipts where request_id=?',('edge',)).fetchone()[0]));con.close();return 'injected index failure'
 monkeypatch.setattr(v3,'_update_catalog',catalog)
 response=json.loads(v3.HANDLERS['fact_create'](args));assert response['ok'];con=sqlite3.connect(response['db_path']);receipt=json.loads(con.execute('select response_json from request_receipts').fetchone()[0]);con.close()
 assert receipt==observed[0], 'receipt changed after atomic publication'

def test_verify_checks_normalized_payload_from_source_not_self_manifest(tmp_path):
 source=tmp_path/'legacy'/'fact.db';source.parent.mkdir();con=sqlite3.connect(source);con.executescript("CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);CREATE TABLE issues(id INTEGER PRIMARY KEY,issue_key TEXT,title TEXT,status TEXT,severity TEXT,hypothesis TEXT,created_at TEXT);INSERT INTO issues VALUES(1,'I-1','I','open','high','original','old');");con.commit();con.close();out=Path(v3.migrate_candidate(source,tmp_path/'candidate'));con=sqlite3.connect(out);con.execute("update records set payload_json='{}'");con.commit();manifest_path=out.parent/'manifest.json';m=json.loads(manifest_path.read_text());m['logical']=v3._logical_manifest(con);con.close();raw=(json.dumps(m,sort_keys=True,indent=2)+'\n').encode();manifest_path.write_bytes(raw);(out.parent/'manifest.sha256').write_text(hashlib.sha256(raw).hexdigest()+'\n')
 assert not v3.verify_candidate(out)['ok'],'normalized payload omitted but self manifest matches'
