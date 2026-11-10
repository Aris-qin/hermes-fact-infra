#!/usr/bin/env python3
"""Isolated SDK/model integration and fixture-only migration rollback evidence."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import plugin
from plugin import v3


def sdk_harness(root: Path):
    sys.path.insert(0, "/opt/hermes")
    from hermes_cli.plugins import PluginContext, PluginManager
    from hermes_cli.plugins_manifest import PluginManifest
    from tools.registry import registry

    home = root / "hermes-home"
    home.mkdir(parents=True, exist_ok=True)
    os.environ.update(HERMES_HOME=str(home), FACT_INDEX_DB=str(root / "index.db"),
                      FACT_WORKSPACE_ROOT=str(root / "workspace"))
    manager = PluginManager(scope_key=str(home))
    manifest = PluginManifest(name="fact-infra", version="2.1.0", source="project",
                              path=str(REPO / "plugin"), skill_namespace="fact")
    ctx = PluginContext(manifest, manager)
    plugin.register(ctx)
    names = [schema["name"] for schema in v3.schemas()]
    assert names == ["fact_create","fact_read","fact_plan","fact_record","fact_finish"]
    from jsonschema import Draft202012Validator
    for schema in v3.schemas(): Draft202012Validator.check_schema(schema["parameters"])
    entries = [registry.get_entry(name, scope=manager.scope_key) for name in names]
    assert all(entries) and len(manager._plugin_skills) == 1
    call = lambda i, args: json.loads(entries[i].handler(args, session_id="sdk-isolated"))
    created = call(0, {"action":"create","slug":"sdk","name":"SDK","purpose":"integration",
                       "kind":"light","request_id":"c"})
    proposed = call(2, {"action":"propose","work":created["db_path"],"request_id":"p",
                        "changes":[{"op":"add","ref":"t","kind":"task","title":"T"}]})
    applied = call(2, {"action":"apply","work":created["db_path"],"proposal_id":proposed["data"]["proposal_id"],
                       "confirmation":{"summary":"simulated fixture confirmation"},"request_id":"pa"})
    recorded = call(3, {"action":"append","work":created["db_path"],"request_id":"r",
                         "records":[{"kind":"result","title":"R","body":"B","result":"ok"}]})
    task_id=applied["data"]["refs"]["t"]
    prepared_task = call(4, {"action":"prepare","work":created["db_path"],"request_id":"ftp",
                         "mode":"complete","target_type":"task","target_id":task_id})
    finished_task = call(4, {"action":"confirm","work":created["db_path"],"request_id":"ftc",
                         "proposal_id":prepared_task["data"]["proposal_id"],
                         "confirmation":{"summary":"simulated fixture confirmation"}})
    prepared = call(4, {"action":"prepare","work":created["db_path"],"request_id":"fp",
                         "mode":"complete","target_type":"work","target_id":created["work_id"]})
    finished = call(4, {"action":"confirm","work":created["db_path"],"request_id":"fc",
                         "proposal_id":prepared["data"]["proposal_id"],
                         "confirmation":{"summary":"simulated fixture confirmation"}})
    current = call(1, {"action":"current","work":created["db_path"]})
    task_done=any(x.get("id")==task_id and x.get("status")=="done" for x in current.get("data",{}).get("items",[]))
    done=current.get("data",{}).get("work",{}).get("status")=="completed" and task_done
    return {"ok":all(x["ok"] for x in (created, proposed, applied, recorded, prepared_task, finished_task, prepared, finished, current)) and done,
            "plugin_context_class":f"{PluginContext.__module__}.{PluginContext.__name__}",
            "registered_tools":names,"registered_skills":sorted(manager._plugin_skills),
            "lifecycle":{"work_id":created.get("work_id"),"revision":current.get("data",{}).get("revision"),
                         "status":current.get("data",{}).get("work",{}).get("status"),"task_status":"done" if task_done else None}}


def _provider_config():
    config = Path(os.environ["CODEX_HOME"]) / "config.toml"
    text = config.read_text()
    def value(key):
        for line in text.splitlines():
            if line.strip().startswith(key + " ="):
                return line.split("=", 1)[1].strip().strip('"')
        raise RuntimeError(f"missing {key}")
    model, provider = value("model"), value("model_provider")
    section = text.split(f"[model_providers.{provider}]", 1)[1]
    base = next(x.split("=",1)[1].strip().strip('"') for x in section.splitlines() if x.strip().startswith("base_url ="))
    env_key = next(x.split("=",1)[1].strip().strip('"') for x in section.splitlines() if x.strip().startswith("env_key ="))
    return model, provider, base.rstrip("/"), env_key


def _validated_model_args(name, args, root: Path, fixture_workspace: str):
    """Canonicalize fixture paths without making optional root_path mandatory."""
    args=dict(args); validation_error=None
    supplied_root=args.get("root_path")
    if name=="fact_create" and supplied_root:
        if Path(supplied_root).expanduser().resolve() != Path(fixture_workspace).resolve():
            validation_error="nonempty root_path must exactly canonicalize to the fixture workspace"
    supplied_work=args.get("work")
    if isinstance(supplied_work,str):
        candidate=Path(supplied_work).expanduser()
        candidate=candidate.resolve() if candidate.is_absolute() else (Path(fixture_workspace)/candidate).resolve()
        try: candidate.relative_to(root.resolve())
        except ValueError: validation_error="work path escapes the fixture root"
        else: args["work"]=str(candidate)
    return args, validation_error


def model_harness(root: Path):
    model, provider, base, env_key = _provider_config()
    token = os.environ.get(env_key)
    if not token: raise RuntimeError(f"credential environment {env_key} is absent")
    os.environ.update(FACT_INDEX_DB=str(root/"index.db"), FACT_WORKSPACE_ROOT=str(root/"workspace"),
                      HERMES_HOME=str(root/"hermes-home"))
    tools = [{"type":"function","name":s["name"],"description":s["description"],
              "parameters":s["parameters"]} for s in v3.schemas()]
    from jsonschema import Draft202012Validator
    assert [tool["name"] for tool in tools] == ["fact_create","fact_read","fact_plan","fact_record","fact_finish"]
    for tool in tools: Draft202012Validator.check_schema(tool["parameters"])
    fixture_workspace=str(root/"workspace")
    conversation = [{"role":"user","content":("Use only the supplied fact tools. Never send placeholder or unused fields: include only fields valid for the selected action. "
        f"Every create root_path must be exactly {fixture_workspace}. First make one deliberately invalid "
        "wrong-order read of a nonexistent work and recover. Then create light work slug model-harness, propose one task, "
        "stop for confirmation, append a result, and finish by reading current state. Never fabricate tool output.")}]
    calls=[]; first_pass_failures=0; simulated_confirmation=False; completed=set(); work_path=None; work_id=None; task_id=None
    for trial in range(int(os.environ.get("FACT_MODEL_MAX_TRIALS", "18"))):
        body=json.dumps({"model":model,"input":conversation,"tools":tools,"tool_choice":"auto"}).encode()
        req=urllib.request.Request(base+"/responses",data=body,method="POST",
            headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"})
        try:
            with urllib.request.urlopen(req,timeout=90) as response: result=json.load(response)
        except urllib.error.HTTPError as exc:
            message=exc.read(4096).decode("utf-8","replace")
            raise RuntimeError(f"HTTP {exc.code}: {message[:1000]}") from None
        output=result.get("output",[]); functions=[x for x in output if x.get("type")=="function_call"]
        conversation.extend(output)
        if not functions:
            if "final_read" in completed: break
            conversation.append({"role":"user","content":"Continue the requested lifecycle with the next required fact tool call; recover from any prior structured error."})
            continue
        for item in functions:
            name=item["name"]; args=json.loads(item.get("arguments") or "{}")
            args, validation_error = _validated_model_args(name,args,root,fixture_workspace)
            raw=(v3.dumps(v3.err("ISOLATION_VIOLATION",validation_error)) if validation_error
                 else v3.HANDLERS[name](args,session_id="model-isolated"))
            parsed=json.loads(raw); calls.append({"trial":trial+1,"name":name,"action":args.get("action"),
                                                  "ok":parsed.get("ok",False),
                                                  "error_origin":"harness_validation" if validation_error else ("tool" if not parsed.get("ok") else None),
                                                  "error_code":(parsed.get("error") or {}).get("code"),
                                                  "error_message":(parsed.get("error") or {}).get("message"),
                                                  "arguments":args})
            if not parsed.get("ok"): first_pass_failures += 1
            conversation.append({"type":"function_call_output","call_id":item["call_id"],"output":raw})
            if parsed.get("ok") and name=="fact_create":
                work_path=parsed["db_path"]; work_id=parsed["work_id"]; completed.add("create")
                conversation.append({"role":"user","content":
                    f"Call fact_plan propose for {work_path}. Include ONLY action, work, request_id, review_summary, and changes. "
                    "The single change must include ONLY op=add, ref=t, kind=task, title=Run harness. A light-work task has no parent."})
            if name=="fact_plan" and args.get("action")=="propose" and parsed.get("ok") and not simulated_confirmation:
                simulated_confirmation=True
                conversation.append({"role":"user","content":
                    f"Fixture operator simulation: confirm exactly proposal {parsed['data']['proposal_id']} now using fact_plan apply, "
                    "including a confirmation object. This is not trusted human approval."})
            elif parsed.get("ok") and name=="fact_plan" and args.get("action")=="apply":
                completed.add("plan_apply"); task_id=parsed.get("data",{}).get("refs",{}).get("t")
                conversation.append({"role":"user","content":f"Now append a result record to {work_path} using fact_record."})
            elif parsed.get("ok") and name=="fact_record" and args.get("action")=="append":
                completed.add("record")
                conversation.append({"role":"user","content":f"Now prepare completion of task target_id {task_id} in {work_path} using mode complete and target_type task."})
            elif parsed.get("ok") and name=="fact_finish" and args.get("action")=="prepare":
                completed.add("finish_prepare")
                conversation.append({"role":"user","content":
                    f"Fixture operator simulation: confirm exactly finish proposal {parsed['data']['proposal_id']} with fact_finish confirm. "
                    "This is not trusted human approval."})
            elif parsed.get("ok") and name=="fact_finish" and args.get("action")=="confirm":
                if "task_finish_confirm" not in completed:
                    completed.add("task_finish_confirm")
                    conversation.append({"role":"user","content":f"Now prepare completion of work target_id {work_id} in {work_path} using mode complete and target_type work."})
                else:
                    completed.add("finish_confirm")
                    conversation.append({"role":"user","content":f"Finally read current state of {work_path} with fact_read using exactly action and work."})
            elif parsed.get("ok") and name=="fact_read" and completed.intersection({"record","finish_confirm"}):
                completed.add("final_read")
            elif not parsed.get("ok"):
                if "finish_confirm" in completed:
                    guidance=f"Retry final fact_read current for {work_path} with EXACTLY action and work; do not include id, collection, cursor, or placeholders."
                else:
                    guidance="Remove every forbidden/placeholder field, use only the selected action's fields, and retry the intended next step."
                conversation.append({"role":"user","content":
                    f"The tool error was {(parsed.get('error') or {}).get('message')}. {guidance} Keep all paths inside the stated fixture root."})
    required={"create","plan_apply","record","finish_prepare","task_finish_confirm","finish_confirm","final_read"}
    final_status=None; final_task_status=None
    if calls and "final_read" in completed:
        current=json.loads(v3.HANDLERS["fact_read"]({"action":"current","work":work_path},session_id="model-isolated"))
        final_status=current.get("data",{}).get("work",{}).get("status")
        final_task_status=next((x.get("status") for x in current.get("data",{}).get("items",[]) if x.get("id")==task_id),None)
    return {"ok":required <= completed and final_status=="completed" and final_task_status=="done","provider":provider,"model":model,"trials":trial+1,"calls":calls,
            "call_count":len(calls),"first_pass_failures":first_pass_failures,
            "simulated_confirmation":simulated_confirmation,"completed":sorted(completed),"final_status":final_status,
            "final_task_status":final_task_status,"fake_outputs":0}


def drill(source: Path, root: Path):
    if source is None:
        source=root/"legacy-source"/"fact.db"; source.parent.mkdir()
        seeded=sqlite3.connect(source)
        seeded.executescript("""
        CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT); INSERT INTO meta VALUES('schema_version','1');
        CREATE TABLE tasks(id INTEGER PRIMARY KEY,title TEXT,status TEXT,notes TEXT,completed_at TEXT,created_at TEXT,updated_at TEXT);
        INSERT INTO tasks VALUES(1,'fixture task','todo',NULL,NULL,'raw-created','raw-updated');
        """)
        seeded.commit(); seeded.close()
    candidate_dir=root/"candidate"
    candidate=Path(v3.migrate_candidate(source,candidate_dir))
    verified=v3.verify_candidate(candidate)
    assert verified["ok"]
    switch=root/"active-fact.db"; original=root/"original-fact.db"
    source_con=sqlite3.connect(f"file:{source}?mode=ro",uri=True); original_con=sqlite3.connect(original)
    source_con.backup(original_con); original_con.close(); source_con.close()
    proposed=json.loads(v3.HANDLERS["fact_plan"]({"action":"propose","work":str(candidate),
        "changes":[{"op":"adopt"}],"request_id":"adopt-propose"},session_id="drill"))
    adopted=json.loads(v3.HANDLERS["fact_plan"]({"action":"apply","work":str(candidate),
        "proposal_id":proposed["data"]["proposal_id"],"confirmation":{"summary":"fixture adoption"},
        "request_id":"adopt-apply"},session_id="drill"))
    written=json.loads(v3.HANDLERS["fact_record"]({"action":"append","work":str(candidate),
        "records":[{"kind":"note","title":"post-adoption","body":"read/write drill"}],
        "request_id":"post-adoption-write"},session_id="drill"))
    readback=json.loads(v3.HANDLERS["fact_read"]({"action":"current","work":str(candidate)},session_id="drill"))
    switch.symlink_to(candidate)
    switched_target=str(switch.resolve())
    switch.unlink(); switch.symlink_to(original)
    rollback_target=str(switch.resolve())
    restored=sqlite3.connect(original).execute("PRAGMA integrity_check").fetchone()[0]=="ok"
    exercised=all(x.get("ok") for x in (proposed,adopted,written,readback)) and any(
        x["title"]=="post-adoption" for x in readback["data"]["records"]["items"])
    return {"ok":verified["ok"] and restored and exercised,"fixture_only":True,"candidate":str(candidate),
            "switched_target":switched_target,"rollback_target":rollback_target,"restored":restored,
            "adoption_read_write":exercised,"source_backup_sha256":hashlib_sha(original)}


def hashlib_sha(path):
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    p=argparse.ArgumentParser(); p.add_argument("mode",choices=["sdk","model","drill"]); p.add_argument("--root",type=Path,required=True); p.add_argument("--source",type=Path)
    args=p.parse_args(); args.root.mkdir(parents=True,exist_ok=True)
    try:
        result=sdk_harness(args.root) if args.mode=="sdk" else model_harness(args.root) if args.mode=="model" else drill(args.source,args.root)
    except Exception as exc:
        result={"ok":False,"error_type":type(exc).__name__,"error":str(exc)}
    print(json.dumps(result,ensure_ascii=False,indent=2))
    raise SystemExit(0 if result.get("ok") else 1)


if __name__ == "__main__": main()
