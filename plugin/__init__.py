"""fact-infra plugin — 科研项目管理的事实真相源（Fact Layer).

架构（见 DESIGN.md）：
- 每个项目一个 fact.db（/workspace/projects/<slug>/fact.db），记录
  tasks / decisions / issues / experiments 业务事实
- 中央 fact-index.db（~/.hermes/fact-index.db）存 journals（期刊画像，
  跨项目共享）与 project_registry（项目注册/状态快照）
- 与 kanban 不同层级：kanban 管任务队列（执行），fact 管事实记录（真相源）
- 不做 markdown 双写：fact.db 是唯一真源

工具集（toolset="fact"）：
  fact_init / fact_status / fact_query / fact_index / fact_archive
  fact_task_add / fact_task_update
  fact_decision_add / fact_decision_resolve
  fact_issue_open / fact_issue_resolve
  fact_exp_log
  fact_journal_query / fact_journal_upsert
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import fact_store as fs

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------


def _ok(**payload: Any) -> str:
    return json.dumps({"ok": True, **payload}, ensure_ascii=False, indent=1)


def _err(message: str, **extra: Any) -> str:
    return json.dumps({"error": message, **extra}, ensure_ascii=False, indent=1)


def _need(args: Dict[str, Any], key: str) -> Tuple[Any, Optional[str]]:
    """Fetch a required arg, returning (value, None) or (None, error)."""
    val = args.get(key)
    if val is None or (isinstance(val, str) and not val.strip()):
        return None, f"缺少必填参数: {key}"
    return val, None


def _resolve(args: Dict[str, Any], kw: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """Resolve the `project` argument to a fact.db path."""
    project = (args.get("project") or "").strip()
    cwd = kw.get("cwd") or ""
    db_path = fs.resolve_project_db(project, cwd=cwd)
    if db_path is None:
        from pathlib import Path
        candidate = Path(project).expanduser()
        if candidate.is_dir():
            return None, f"目录存在但无 fact.db，先 fact_init: {candidate}"
        return None, (
            f"无法定位项目 fact.db（project={project!r}）。"
            "先用 fact_init 初始化，或传项目目录/slug。"
        )
    if isinstance(db_path, fs.ArchivedProjectPath):
        return None, f"项目已归档，路径 {str(db_path)}（用 fact_rebind activate=true 恢复）"
    return db_path, None


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------


def _h_fact_init(args: Dict[str, Any], **kw: Any) -> str:
    project_dir, err = _need(args, "project_dir")
    if err:
        return _err(err)
    slug, err2 = _need(args, "slug")
    if err2:
        return _err(err2)
    name = (args.get("name") or slug).strip()
    db_path, err3 = fs.validate_project_dir(project_dir)
    if err3:
        return _err(err3)
    try:
        fs.ensure_project(project_dir, slug, name=name)
    except Exception as exc:  # pragma: no cover - defensive
        return _err(f"初始化失败: {exc}")
    return _ok(message="项目 fact.db 已初始化", db_path=db_path, slug=slug)


def _h_fact_status(args: Dict[str, Any], **kw: Any) -> str:
    db_path, err = _resolve(args, kw)
    if err:
        return _err(err)
    try:
        status = fs.status_of(db_path)
    except Exception as exc:
        return _err(f"读取状态失败: {exc}")
    return _ok(db_path=db_path, summary=status)


def _h_fact_query(args: Dict[str, Any], **kw: Any) -> str:
    db_path, err = _resolve(args, kw)
    if err:
        return _err(err)
    table, err2 = _need(args, "table")
    if err2:
        return _err(err2)
    if table not in ("tasks", "decisions", "issues", "experiments", "meta"):
        return _err(f"未知表: {table}（可用 tasks/decisions/issues/experiments/meta）")
    limit = int(args.get("limit") or 50)
    limit = max(1, min(limit, 200))
    try:
        rows = fs._rows(db_path, f"SELECT * FROM {table} LIMIT ?", (limit,))
    except Exception as exc:
        return _err(f"查询失败: {exc}")
    return _ok(db_path=db_path, table=table, count=len(rows), rows=rows)


def _h_fact_index(args: Dict[str, Any], **kw: Any) -> str:
    idx = fs.central_db_path()
    try:
        fs.init_central_db()
        rows = fs._rows(idx, "SELECT * FROM project_registry ORDER BY slug")
        for row in rows:
            row["path_ok"] = bool(os.path.exists(row.get("db_path", "")))
            if not row["path_ok"]:
                row["提示"] = "路径失联，请用 fact_rebind 修复"
        journals = fs._rows(idx, "SELECT id, name, abbrev, if_value, jcr_quartile FROM journals ORDER BY name")
    except Exception as exc:
        return _err(f"读取中央索引失败: {exc}")
    return _ok(projects=rows, journals=journals, index_db=idx)


def _h_fact_rebind(args: Dict[str, Any], **kw: Any) -> str:
    project, err = _need(args, "project")
    if err:
        return _err(err)
    idx = fs.init_central_db()
    try:
        rows = fs._rows(idx, "SELECT * FROM project_registry WHERE slug=?", (project.strip(),))
        if not rows:
            return _err(f"未找到项目注册记录: {project}")
        row = rows[0]
        before = row["db_path"]
        requested = (args.get("db_path") or "").strip()
        candidates = []
        if requested:
            candidates = [requested]
        else:
            from pathlib import Path
            # 探测根可被测试覆盖（FACT_PROJECTS_ROOT），生产缺省 /workspace/projects
            projects_root = Path(os.environ.get("FACT_PROJECTS_ROOT") or "/workspace/projects")
            root = projects_root / project.strip()
            if root.is_dir():
                candidates.append(str(root / "fact.db"))
                candidates.extend(str(p / "fact.db") for p in root.iterdir() if p.is_dir())
        valid = [p for p in candidates if os.path.isfile(p) and os.path.getsize(p) > 0]
        if len(valid) > 1:
            # 多候选时不猜（tech-plan §6.5）：列出候选让调用方用 db_path 参数显式指定
            return _err(
                f"探测到 {len(valid)} 个候选 fact.db，请显式提供 db_path 参数，候选: "
                + " | ".join(valid)
            )
        if not valid:
            return _err("未探测到可用 fact.db，请显式提供 db_path（不猜路径）")
        after = valid[0]
        fs._exec(idx, "UPDATE project_registry SET db_path=?, updated_at=? WHERE slug=?",
                 (after, fs.now_iso(), project.strip()))
    except Exception as exc:
        return _err(f"fact_rebind 失败: {exc}")
    return _ok(message="registry 路径已修复", project=project.strip(), before=before, after=after)


def _h_fact_archive(args: Dict[str, Any], **kw: Any) -> str:
    db_path, err = _resolve(args, kw)
    if err:
        return _err(err)
    idx = fs.central_db_path()
    try:
        fs.init_central_db()
        rows = fs._rows(idx, "SELECT slug FROM project_registry WHERE db_path=?", (db_path,))
        if rows:
            fs._exec(idx, "UPDATE project_registry SET status='archived', updated_at=? WHERE slug=?",
                     (fs.now_iso(), rows[0]["slug"]))
            slug = rows[0]["slug"]
        else:
            slug = str(db_path)
    except Exception as exc:
        return _err(f"归档失败: {exc}")
    return _ok(message=f"项目已标记 archived: {slug}")


def _h_fact_task_add(args: Dict[str, Any], **kw: Any) -> str:
    db_path, err = _resolve(args, kw)
    if err:
        return _err(err)
    title, err2 = _need(args, "title")
    if err2:
        return _err(err2)
    ttype = (args.get("type") or "task").strip()
    priority = (args.get("priority") or "medium").strip()
    notes = (args.get("notes") or "").strip()
    try:
        fs._exec(
            db_path,
            "INSERT INTO tasks(title, type, status, priority, notes) VALUES(?,?,?,?,?)",
            (title, ttype, "todo", priority, notes),
        )
        fs.touch_activity(db_path)
    except Exception as exc:
        return _err(f"写入失败: {exc}")
    return _ok(message="task 已记录", title=title)


def _h_fact_task_update(args: Dict[str, Any], **kw: Any) -> str:
    db_path, err = _resolve(args, kw)
    if err:
        return _err(err)
    task_id = args.get("task_id")
    status = (args.get("status") or "").strip()
    title = (args.get("title") or "").strip()
    if not task_id:
        return _err("缺少必填参数: task_id")
    sets, params = [], []
    if status:
        if status not in ("todo", "doing", "done", "blocked", "cancelled"):
            return _err(f"非法 status: {status}")
        sets.append("status=?")
        params.append(status)
        if status == "done":
            sets.append("completed_at=?")
            params.append(fs.now_iso())
    if title:
        sets.append("title=?")
        params.append(title)
    if not sets:
        return _err("没有可更新的字段（status/title 至少要给一个）")
    sets.append("updated_at=?")
    params.append(fs.now_iso())
    params.append(task_id)
    try:
        fs._exec(db_path, f"UPDATE tasks SET {', '.join(sets)} WHERE id=?", tuple(params))
        fs.touch_activity(db_path)
    except Exception as exc:
        return _err(f"更新失败: {exc}")
    return _ok(message=f"task {task_id} 已更新", status=status or None)


def _h_fact_decision_add(args: Dict[str, Any], **kw: Any) -> str:
    db_path, err = _resolve(args, kw)
    if err:
        return _err(err)
    title, err2 = _need(args, "title")
    if err2:
        return _err(err2)
    decision_key = (args.get("decision_key") or "").strip()
    summary = (args.get("summary") or "").strip()
    rationale = (args.get("rationale") or "").strip()
    source_file = (args.get("source_file") or "").strip()
    try:
        fs._exec(
            db_path,
            """INSERT INTO decisions(decision_key, title, status, summary, rationale, source_file)
               VALUES(?,?,?,?,?,?)""",
            (decision_key or None, title, "active", summary, rationale, source_file),
        )
        fs.touch_activity(db_path)
    except Exception as exc:
        return _err(f"写入失败: {exc}")
    return _ok(message="decision 已记录", title=title)


def _h_fact_decision_resolve(args: Dict[str, Any], **kw: Any) -> str:
    db_path, err = _resolve(args, kw)
    if err:
        return _err(err)
    decision_key, err2 = _need(args, "decision_key")
    if err2:
        return _err(err2)
    status = (args.get("status") or "resolved").strip()
    try:
        fs._exec(
            db_path,
            "UPDATE decisions SET status=?, updated_at=? WHERE decision_key=?",
            (status, fs.now_iso(), decision_key),
        )
        fs.touch_activity(db_path)
    except Exception as exc:
        return _err(f"更新失败: {exc}")
    return _ok(message=f"decision {decision_key} 状态 → {status}")


def _h_fact_issue_open(args: Dict[str, Any], **kw: Any) -> str:
    db_path, err = _resolve(args, kw)
    if err:
        return _err(err)
    title, err2 = _need(args, "title")
    if err2:
        return _err(err2)
    issue_key = (args.get("issue_key") or "").strip()
    severity = (args.get("severity") or "medium").strip()
    hypothesis = (args.get("hypothesis") or "").strip()
    workaround = (args.get("workaround") or "").strip()
    if severity not in ("high", "medium", "low"):
        severity = "medium"
    try:
        fs._exec(
            db_path,
            """INSERT INTO issues(issue_key, title, status, severity, hypothesis, workaround)
               VALUES(?,?,?,?,?,?)""",
            (issue_key or None, title, "open", severity, hypothesis, workaround),
        )
        fs.touch_activity(db_path)
    except Exception as exc:
        return _err(f"写入失败: {exc}")
    return _ok(message="issue 已记录", title=title, issue_key=issue_key or None)


def _h_fact_issue_resolve(args: Dict[str, Any], **kw: Any) -> str:
    db_path, err = _resolve(args, kw)
    if err:
        return _err(err)
    issue_key, err2 = _need(args, "issue_key")
    if err2:
        return _err(err2)
    try:
        fs._exec(
            db_path,
            "UPDATE issues SET status='resolved', resolved_at=?, updated_at=? WHERE issue_key=?",
            (fs.now_iso(), fs.now_iso(), issue_key),
        )
        fs.touch_activity(db_path)
    except Exception as exc:
        return _err(f"更新失败: {exc}")
    return _ok(message=f"issue {issue_key} 已解决")


def _h_fact_exp_log(args: Dict[str, Any], **kw: Any) -> str:
    db_path, err = _resolve(args, kw)
    if err:
        return _err(err)
    name, err2 = _need(args, "name")
    if err2:
        return _err(err2)
    issue_key = (args.get("issue_key") or "").strip()
    input_config = (args.get("input_config") or "").strip()
    expected_result = (args.get("expected_result") or "").strip()
    actual_result = (args.get("actual_result") or "").strip()
    verdict = (args.get("verdict") or "pending").strip()
    run_at = (args.get("run_at") or "").strip()
    notes = (args.get("notes") or "").strip()
    if verdict not in ("conclude", "partial", "fail", "pending"):
        verdict = "pending"
    try:
        fs._exec(
            db_path,
            """INSERT INTO experiments(issue_key, name, input_config, expected_result,
                                       actual_result, verdict, run_at, notes)
               VALUES(?,?,?,?,?,?,?,?)""",
            (issue_key or None, name, input_config, expected_result, actual_result,
             verdict, run_at or None, notes),
        )
        fs.touch_activity(db_path)
    except Exception as exc:
        return _err(f"写入失败: {exc}")
    return _ok(message="experiment 已记录", name=name, verdict=verdict)


def _h_fact_journal_query(args: Dict[str, Any], **kw: Any) -> str:
    filters = {k: (args.get(k) or "").strip() for k in
               ("name", "abbrev", "publisher", "issn", "jcr_quartile") if args.get(k)}
    limit = int(args.get("limit") or 20)
    limit = max(1, min(limit, 100))
    try:
        rows = fs.query_journals(filters, limit=limit)
    except Exception as exc:
        return _err(f"查询失败: {exc}")
    return _ok(count=len(rows), journals=rows)


def _h_fact_journal_upsert(args: Dict[str, Any], **kw: Any) -> str:
    name, err = _need(args, "name")
    if err:
        return _err(err)
    allowed = set(fs._JOURNAL_COLS)
    data = {k: v for k, v in args.items() if k in allowed and v is not None}
    data["name"] = name
    try:
        jid = fs.upsert_journal(data)
    except Exception as exc:
        return _err(f"写入失败: {exc}")
    return _ok(message="journal 已写入/更新", journal_id=jid, name=name)


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

_P_STR = {"type": "string"}
_P_PROJECT = {**_P_STR, "description": "项目 slug（中央索引注册的）或项目目录绝对路径"}


def _schema(name: str, description: str, properties: Dict[str, Any],
            required: List[str]) -> Dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": required,
        },
    }


def _schemas() -> List[Dict[str, Any]]:
    return [
        _schema(
            "fact_init", "初始化一个项目的 fact.db 并注册到中央索引（唯一真源）",
            {
                "project_dir": {**_P_STR, "description": "项目目录绝对路径（如 /workspace/projects/lipo-degradation）"},
                "slug": {**_P_STR, "description": "项目唯一标识（如 lipo-degradation）"},
                "name": {**_P_STR, "description": "项目显示名（可选，默认=slug）"},
            },
            ["project_dir", "slug"],
        ),
        _schema(
            "fact_status", "查看单项目事实总览（tasks/decisions/issues/experiments 计数 + 最近动态）",
            {"project": _P_PROJECT}, ["project"],
        ),
        _schema(
            "fact_query", "通用查询项目 fact.db 的表内容",
            {"project": _P_PROJECT,
             "table": {**_P_STR, "description": "tasks/decisions/issues/experiments/meta"},
             "limit": {"type": "integer", "description": "最多返回行数(1-200)"}},
            ["project", "table"],
        ),
        _schema(
            "fact_index", "中央索引总览：所有注册项目 + journals 列表",
            {}, [],
        ),
        _schema(
            "fact_rebind", "修复项目注册表中失联的 fact.db 路径",
            {"project": _P_PROJECT,
             "db_path": {**_P_STR, "description": "可选：显式指定新的 fact.db 路径"},
             "activate": {"type": "boolean", "description": "预留：归档项目再激活"}},
            ["project"],
        ),
        _schema(
            "fact_archive", "将项目标记为 archived（移出活跃视图）",
            {"project": _P_PROJECT}, ["project"],
        ),
        _schema(
            "fact_task_add", "记录一条项目任务事实（todo）",
            {"project": _P_PROJECT, "title": {**_P_STR, "description": "任务标题"},
             "type": {**_P_STR, "description": "类型：task/writing/experiment/review(默认 task)"},
             "priority": {**_P_STR, "description": "high/medium/low(默认 medium)"},
             "notes": _P_STR},
            ["project", "title"],
        ),
        _schema(
            "fact_task_update", "更新任务进度事实（status/title）",
            {"project": _P_PROJECT, "task_id": {"type": "integer"},
             "status": {**_P_STR, "description": "todo/doing/done/blocked/cancelled"},
             "title": _P_STR},
            ["project", "task_id"],
        ),
        _schema(
            "fact_decision_add", "记录一条决策+理由（科研关键事实）",
            {"project": _P_PROJECT, "decision_key": {**_P_STR, "description": "唯一键（如 AZTC-01）"},
             "title": _P_STR, "summary": _P_STR,
             "rationale": {**_P_STR, "description": "为什么这么定（核心）"},
             "source_file": _P_STR},
            ["project", "title"],
        ),
        _schema(
            "fact_decision_resolve", "更新决策状态",
            {"project": _P_PROJECT, "decision_key": _P_STR,
             "status": {**_P_STR, "description": "active/superseded/resolved(默认 resolved)"}},
            ["project", "decision_key"],
        ),
        _schema(
            "fact_issue_open", "记录一个问题（审稿意见/隐患等）",
            {"project": _P_PROJECT, "issue_key": {**_P_STR, "description": "如 R4-2(1)"},
             "title": _P_STR, "severity": {**_P_STR, "description": "high/medium/low"},
             "hypothesis": {**_P_STR, "description": "对应实验假设"},
             "workaround": _P_STR},
            ["project", "title"],
        ),
        _schema(
            "fact_issue_resolve", "将问题标记为已解决",
            {"project": _P_PROJECT, "issue_key": _P_STR},
            ["project", "issue_key"],
        ),
        _schema(
            "fact_exp_log", "记录一次实验（input→expected→actual→verdict 闭环）",
            {"project": _P_PROJECT, "name": {**_P_STR, "description": "实验名（如 频率扫描补测）"},
             "issue_key": {**_P_STR, "description": "关联的问题键（可选）"},
             "input_config": {**_P_STR, "description": "参数/条件"},
             "expected_result": {**_P_STR, "description": "预期（对应审稿人要求）"},
             "actual_result": {**_P_STR, "description": "实际结果"},
             "verdict": {**_P_STR, "description": "conclude/partial/fail/pending(默认 pending)"},
             "run_at": _P_STR, "notes": _P_STR},
            ["project", "name"],
        ),
        _schema(
            "fact_journal_query", "按名称/缩写/期刊社/ISSN/分区 查期刊画像（中央共享库）",
            {"name": _P_STR, "abbrev": _P_STR, "publisher": _P_STR,
             "issn": _P_STR, "jcr_quartile": _P_STR,
             "limit": {"type": "integer"}},
            [],
        ),
        _schema(
            "fact_journal_upsert", "写入/更新期刊画像（中央共享库，按 name 匹配）",
            {"name": {**_P_STR, "description": "期刊全名（匹配键）"},
             "publisher": _P_STR, "abbrev": _P_STR, "issn": _P_STR,
             "if_year": _P_STR, "if_value": _P_STR, "jcr_quartile": _P_STR,
             "abstract_format": _P_STR, "abstract_max_words": {"type": "integer"},
             "imrd_required": {"type": "integer"},
             "prisma_abstract_recommended": {"type": "integer"},
             "word_limit_main": {"type": "integer"},
             "submission_url": _P_STR, "notes": _P_STR},
            ["name"],
        ),
    ]


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

_TOOL_HANDLERS: Dict[str, Callable[[Dict[str, Any]], str]] = {
    "fact_init": _h_fact_init,
    "fact_status": _h_fact_status,
    "fact_query": _h_fact_query,
    "fact_index": _h_fact_index,
    "fact_rebind": _h_fact_rebind,
    "fact_archive": _h_fact_archive,
    "fact_task_add": _h_fact_task_add,
    "fact_task_update": _h_fact_task_update,
    "fact_decision_add": _h_fact_decision_add,
    "fact_decision_resolve": _h_fact_decision_resolve,
    "fact_issue_open": _h_fact_issue_open,
    "fact_issue_resolve": _h_fact_issue_resolve,
    "fact_exp_log": _h_fact_exp_log,
    "fact_journal_query": _h_fact_journal_query,
    "fact_journal_upsert": _h_fact_journal_upsert,
}


def register(ctx) -> None:
    """Called once by the Hermes plugin loader when the plugin is enabled."""
    for schema in _schemas():
        name = schema["name"]
        handler = _TOOL_HANDLERS.get(name)
        if handler is None:
            logger.warning("fact-infra: missing handler for %s", name)
            continue
        ctx.register_tool(
            name=name,
            toolset="fact",
            schema=schema,
            handler=handler,
            description=schema.get("description", ""),
        )
    logger.info("fact-infra: registered %d tools", len(_schemas()))
