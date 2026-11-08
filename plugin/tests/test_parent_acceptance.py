import json, os, sqlite3, sys
from pathlib import Path
import pytest
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from plugin import v3
@pytest.fixture
def env(tmp_path,monkeypatch):
    monkeypatch.setenv('FACT_WORKSPACE_ROOT',str(tmp_path/'ws'));monkeypatch.setenv('FACT_INDEX_DB',str(tmp_path/'index.db'));monkeypatch.setenv('HERMES_HOME',str(tmp_path/'home'));return tmp_path

def call(n,**args): return json.loads(v3.HANDLERS[n](args,session_id='parent-isolated'))
def create(env,slug='parent'):
 r=call('fact_create',action='create',slug=slug,purpose='test',kind='light',request_id='create-'+slug);assert r['ok'],r;return r

def test_existing_project_folder_preserves_files(env):
 folder=env/'ws'/'work'/'parent';folder.mkdir(parents=True);(folder/'temp').mkdir();(folder/'temp'/'keep.txt').write_text('retain')
 r=create(env);assert (folder/'temp'/'keep.txt').read_text()=='retain';assert Path(r['db_path']).exists()

def test_create_retry_repairs_missing_catalog(env):
 r=create(env);index=env/'index.db';con=sqlite3.connect(index);con.execute('delete from work_registry');con.commit();con.close()
 retry=create(env);assert retry==r
 con=sqlite3.connect(index);assert con.execute('select count(*) from work_registry where work_id=?',(r['work_id'],)).fetchone()[0]==1;con.close()

@pytest.mark.parametrize('args',[
 {'action':'overview','unexpected':True},
 {'action':'current','id':'ignored'},
 {'action':'current','collection':'records'},
 {'action':'history','id':'ignored'},
 {'action':'detail','id':'missing','cursor':'ignored'},
])
def test_read_rejects_irrelevant_action_args(env,args):
 w=create(env); args=dict(args)
 if args['action']!='overview':args['work']=w['db_path']
 r=call('fact_read',**args);assert not r['ok'],r;assert r['error']['code']=='VALIDATION_ERROR',r

def legacy(path):
 path.parent.mkdir();con=sqlite3.connect(path);con.executescript("CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);INSERT INTO meta VALUES('schema_version','2');CREATE TABLE tasks(id INTEGER PRIMARY KEY,title TEXT,status TEXT,notes TEXT,created_at TEXT,updated_at TEXT);INSERT INTO tasks VALUES(1,'T','done',NULL,'old-date',NULL);PRAGMA user_version=2;");con.commit();con.close()

def test_verify_rejects_missing_legacy_backup(env):
 source=env/'legacy'/'fact.db';legacy(source);out=Path(v3.migrate_candidate(source,env/'candidate'));(out.parent/'legacy.db').unlink();assert not v3.verify_candidate(out)['ok']

def test_verify_rejects_changed_backup_even_if_no_fk_corrupt(env):
 source=env/'legacy'/'fact.db';legacy(source);out=Path(v3.migrate_candidate(source,env/'candidate'));con=sqlite3.connect(out.parent/'legacy.db');con.execute("insert into tasks values(2,'unmapped','done',NULL,NULL,NULL)");con.commit();con.close();assert not v3.verify_candidate(out)['ok']

@pytest.mark.parametrize('field,value',[('expected_version',True),('request_id',123),('title',False),('body',{'x':1}),('reason',['invalid'])])
def test_record_update_public_types_rejected_without_revision(env,field,value):
 w=create(env);a=call('fact_record',action='append',work=w['db_path'],records=[{'ref':'n','kind':'note','title':'N','body':'B'}],request_id='append');assert a['ok'];rid=a['data']['refs']['n'];args={'action':'update','work':w['db_path'],'record_id':rid,'expected_version':1,'request_id':'update','body':'good'};args[field]=value
 con=sqlite3.connect(w['db_path']);before=con.execute('select revision from work').fetchone()[0];con.close();r=call('fact_record',**args);assert not r['ok'],r;con=sqlite3.connect(w['db_path']);assert con.execute('select revision from work').fetchone()[0]==before;con.close()
