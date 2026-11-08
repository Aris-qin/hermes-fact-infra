#!/usr/bin/env python3
"""Offline v3 inventory/candidate migration/verification; never switches live paths."""
import argparse, json, sqlite3, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugin.v3 import migrate_candidate, verify_candidate, rebuild_catalog

def inventory(root):
    result=[]
    for path in sorted(Path(root).rglob("fact.db")):
        row={"path":str(path),"size":path.stat().st_size,"schema":None,"integrity":"unavailable","wal":Path(str(path)+"-wal").exists()}
        if row["size"]:
            try:
                con=sqlite3.connect(f"file:{path}?mode=ro",uri=True); row["schema"]=con.execute("PRAGMA user_version").fetchone()[0]; row["integrity"]=con.execute("PRAGMA integrity_check").fetchone()[0]; con.close()
            except Exception as exc: row["error"]=str(exc)
        else: row["error"]="zero-byte database"
        result.append(row)
    return result

def main():
    p=argparse.ArgumentParser(); sub=p.add_subparsers(dest="command",required=True)
    x=sub.add_parser("inventory"); x.add_argument("--workspace",required=True)
    x=sub.add_parser("migrate"); x.add_argument("--source",required=True); x.add_argument("--candidate",required=True)
    x=sub.add_parser("verify"); x.add_argument("--work",required=True)
    x=sub.add_parser("reindex"); x.add_argument("--index",required=True); a=p.parse_args()
    if a.command=="inventory": out={"ok":True,"works":inventory(a.workspace)}
    elif a.command=="migrate": out={"ok":True,"candidate":migrate_candidate(a.source,a.candidate),"switched":False}
    elif a.command=="verify": out=verify_candidate(a.work)
    else: out={"ok":True,"catalog":rebuild_catalog(a.index)}
    print(json.dumps(out,ensure_ascii=False,indent=2))
if __name__=="__main__": main()
