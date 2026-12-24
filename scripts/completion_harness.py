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
    root = root.resolve()
    home = root / "hermes-home"
    home.mkdir(parents=True, exist_ok=True)
    os.environ.update(HERMES_HOME=str(home), FACT_INDEX_DB=str(root / "index.db"),
                      FACT_WORKSPACE_ROOT=str(root / "workspace"))

    from inspect import getfile

    from hermes_cli.plugins import PluginContext, PluginManager
    from hermes_cli.plugins_manifest import parse_manifest_file
    from jsonschema import Draft202012Validator
    from tools.registry import registry

    plugin_dir = REPO / "plugin"
    manifest = parse_manifest_file(plugin_dir / "plugin.yaml", plugin_dir, source="project", prefix="")
    if manifest is None or not manifest.version:
        raise ValueError("Could not read the candidate plugin manifest and version")
    manager = PluginManager(scope_key=str(home))
    ctx = PluginContext(manifest, manager)
    plugin.register(ctx)
    names = [registration.key for registration in manager._registration_order if registration.kind == "tool"]
    expected = ["fact_create", "fact_read", "fact_plan", "fact_record", "fact_finish"]
    skills = sorted(manager._plugin_skills)
    if names != expected or skills != [f"{manifest.name}:fact-workflow"]:
        raise RuntimeError(f"Unexpected Hermes registrations: tools={names}, skills={skills}")
    entries = {name: registry.snapshot_registration(name, scope=manager.scope_key) for name in names}
    for name, entry in entries.items():
        if entry is None:
            raise RuntimeError(f"Missing scoped registration for {name}")
        Draft202012Validator.check_schema(entry.schema["parameters"])

    def call(tool, **args):
        response = json.loads(entries[tool].handler(args, session_id="sdk-isolated"))
        if not response["ok"]:
            raise RuntimeError(f"{tool} {args['action']} failed: {response['error']}")
        return response

    confirmation = {"summary": "simulated fixture confirmation"}
    created = call("fact_create", action="create", slug="sdk", name="SDK", purpose="integration",
                   kind="project", request_id="c")
    work_id = created["work_id"]
    proposed = call("fact_plan", action="propose", work=work_id, request_id="p", changes=[
        {"op": "add", "ref": "g", "kind": "goal", "title": "G"},
        {"op": "add", "ref": "t", "kind": "task", "title": "T", "parent_ref": "g"},
    ])
    applied = call("fact_plan", action="apply", work=work_id, request_id="pa",
                   proposal_id=proposed["data"]["proposal_id"], confirmation=confirmation)
    task_id, goal_id = applied["data"]["refs"]["t"], applied["data"]["refs"]["g"]
    recorded = call("fact_record", action="append", work=work_id, request_id="r", records=[
        {"ref": "r", "kind": "result", "title": "R", "body": "B", "result": "ok",
         "links": [{"item_id": task_id, "relation": "evidence"}]},
    ])
    record_id = recorded["data"]["refs"]["r"]

    for target_type, target_id in (("task", task_id), ("goal", goal_id), ("work", work_id)):
        prepared = call("fact_finish", action="prepare", work=work_id, request_id=f"prepare-{target_type}",
                        mode="complete", target_type=target_type, target_id=target_id)
        call("fact_finish", action="confirm", work=work_id, request_id=f"confirm-{target_type}",
             proposal_id=prepared["data"]["proposal_id"], confirmation=confirmation)

    directory = call("fact_read", action="overview")["data"]["works"]
    summary = call("fact_read", action="work", work=work_id)["data"]
    goal = call("fact_read", action="goal", work=work_id, goal_id=goal_id)["data"]
    detail = call("fact_read", action="task", work=work_id, task_id=task_id)["data"]
    record = call("fact_read", action="record", work=work_id, record_id=record_id)["data"]
    evidence = call("fact_read", action="evidence", work=work_id, section="records", task_id=task_id)["data"]
    retired = json.loads(entries["fact_read"].handler({"action": "current", "work": work_id},
                                                      session_id="sdk-isolated"))
    retired_code = retired.get("error", {}).get("code")
    direct_reads = {
        "overview": [work["work_id"] for work in directory] == [work_id],
        "work": summary["work"]["id"] == work_id and any(group["goal_id"] == goal_id for group in summary["groups"]),
        "goal": goal["goal_id"] == goal_id and goal["lanes"]["done"]["count"] == 1,
        "task": detail["id"] == task_id and detail["parent_id"] == goal_id,
        "record": record["id"] == record_id and record["body"] == "B",
        "evidence": [item["id"] for item in evidence["items"]] == [record_id],
    }
    done = summary["work"]["status"] == "completed" and detail["status"] == "done" and bool(detail["completed_at"])
    return {
        "ok": all(direct_reads.values()) and done and not retired["ok"] and retired_code == "VALIDATION_ERROR",
        "plugin_context_class": f"{PluginContext.__module__}.{PluginContext.__name__}",
        "plugin_context_source": str(Path(getfile(PluginContext)).resolve()),
        "plugin_version": manifest.version,
        "registered_tools": names,
        "registered_skills": skills,
        "direct_reads": direct_reads,
        "retired_current": retired_code,
        "lifecycle": {"work_id": work_id, "revision": summary["work"]["revision"],
                      "status": summary["work"]["status"], "task_id": task_id,
                      "task_status": detail["status"], "task_completed_at": detail["completed_at"]},
    }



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
                    conversation.append({"role":"user","content":f"Finally call fact_read with action=work and work={work_path}."})
            elif parsed.get("ok") and name=="fact_read" and completed.intersection({"record","finish_confirm"}):
                completed.add("final_read")
            elif not parsed.get("ok"):
                if "finish_confirm" in completed:
                    guidance=f"Retry fact_read with action=work and work={work_path}. Include only these two fields."
                else:
                    guidance="Remove every forbidden/placeholder field, use only the selected action's fields, and retry the intended next step."
                conversation.append({"role":"user","content":
                    f"The tool error was {(parsed.get('error') or {}).get('message')}. {guidance} Keep all paths inside the stated fixture root."})
    required={"create","plan_apply","record","finish_prepare","task_finish_confirm","finish_confirm","final_read"}
    final_status=None; final_task_status=None
    if calls and "final_read" in completed:
        current=json.loads(v3.HANDLERS["fact_read"]({"action":"work","work":work_path},session_id="model-isolated"))
        final_status=current.get("data",{}).get("work",{}).get("status")
        if task_id:
            detail=json.loads(v3.HANDLERS["fact_read"]({"action":"task","work":work_path,"task_id":task_id},session_id="model-isolated"))
            final_task_status=detail.get("data",{}).get("status")
    return {"ok":required <= completed and final_status=="completed" and final_task_status=="done","provider":provider,"model":model,"trials":trial+1,"calls":calls,
            "call_count":len(calls),"first_pass_failures":first_pass_failures,
            "simulated_confirmation":simulated_confirmation,"completed":sorted(completed),"final_status":final_status,
            "final_task_status":final_task_status,"fake_outputs":0}


def drill(source: Path, root: Path):
    root = root.resolve()
    os.environ["FACT_INDEX_DB"] = str(root / "index.db")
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
    readback=json.loads(v3.HANDLERS["fact_read"]({"action":"evidence","section":"records","work":str(candidate)},session_id="drill"))
    switch.symlink_to(candidate)
    switched_target=str(switch.resolve(strict=True))
    switch.unlink(); switch.symlink_to(original)
    rollback_target=str(switch.resolve(strict=True))
    with sqlite3.connect(switch.resolve(strict=True).as_uri() + "?mode=ro", uri=True) as restored_db:
        restored=restored_db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
    exercised=all(x.get("ok") for x in (proposed,adopted,written,readback)) and any(
        x["title"]=="post-adoption" for x in readback["data"]["items"])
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
