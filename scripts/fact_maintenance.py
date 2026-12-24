#!/usr/bin/env python3
"""Offline v3 inventory, migration and central-index maintenance."""
import argparse, json, sqlite3, sys
from pathlib import Path
from contextlib import closing
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugin.v3 import _connect, migrate_candidate, verify_candidate, rebuild_catalog
from plugin.board_read import rotate_epoch, work_identity
from scripts.central_handoff import prepare_handoff, register_handoff, verify_handoff
from scripts.work_relocation import apply_relocations, preview_relocations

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
    x=sub.add_parser("board-reset-cursors", help="rotate the pagination epoch of an offline restored Work")
    x.add_argument("--work", type=Path, required=True)
    x=sub.add_parser("reindex"); x.add_argument("--index",required=True)
    relocation=sub.add_parser("relocate-preview", help="preview moves of registered Work databases")
    relocation.add_argument("--index", required=True)
    source=relocation.add_mutually_exclusive_group(required=True)
    source.add_argument("--workspace", action="append", default=[], help="current Project folder; repeat for multiple folders")
    source.add_argument("--project", help="Hermes Project ID or slug")
    relocation.add_argument("--projects-db", help="projects.db for that Hermes profile")
    relocation.add_argument("--work", action="append", default=[], help="select registered Work by ID or slug; repeat as needed")
    relocation=sub.add_parser("relocate-apply", help="apply verified path changes from a reviewed plan")
    relocation.add_argument("--index", required=True)
    relocation.add_argument("--plan", type=Path, required=True)
    x=sub.add_parser("handoff-prepare"); x.add_argument("--old-index",required=True); x.add_argument("--output",required=True); x.add_argument("--destinations",required=True)
    x=sub.add_parser("handoff-verify"); x.add_argument("--handoff",required=True); x.add_argument("--final",action="store_true")
    x=sub.add_parser("handoff-register"); x.add_argument("--handoff",required=True); x.add_argument("--index",required=True); x.add_argument("--request-id",required=True)
    a=p.parse_args()
    try:
        if a.command=="inventory": out={"ok":True,"works":inventory(a.workspace)}
        elif a.command=="migrate": out={"ok":True,"candidate":migrate_candidate(a.source,a.candidate),"switched":False}
        elif a.command=="verify": out=verify_candidate(a.work)
        elif a.command=="board-reset-cursors":
            with closing(_connect(a.work)) as con, con:
                con.execute("BEGIN IMMEDIATE")
                work = work_identity(con)
                rotate_epoch(con)
            out={"ok":True,"work_id":work["id"],"cursors_reset":True}
        elif a.command=="reindex": out={"ok":True,"catalog":rebuild_catalog(a.index)}
        elif a.command=="relocate-preview":
            out={"ok":True,**preview_relocations(a.index,a.workspace,a.work,project_db=a.projects_db,project=a.project)}
        elif a.command=="relocate-apply": out={"ok":True,**apply_relocations(a.index,json.loads(a.plan.read_text()))}
        elif a.command=="handoff-prepare": out=prepare_handoff(a.old_index,a.output,json.loads(Path(a.destinations).read_text()))
        elif a.command=="handoff-verify": out=verify_handoff(a.handoff,a.final)
        else: out=register_handoff(a.handoff,a.index,a.request_id)
    except Exception as exc:
        out={"ok":False,"error":{"code":"MAINTENANCE_FAILED","message":str(exc)}}
    print(json.dumps(out,ensure_ascii=False,indent=2))
    if not out.get("ok",False): raise SystemExit(1)
if __name__=="__main__": main()
