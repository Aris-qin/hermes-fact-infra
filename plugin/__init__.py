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
from . import v3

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
    project_type = (args.get("project_type") or "").strip()
    if project_type not in fs.PHASE_TEMPLATES:
        return _err("project_type 必须是有效类型: " + ", ".join(fs.PHASE_TEMPLATES))
    db_path, err3 = fs.validate_project_dir(project_dir)
    if err3:
        return _err(err3)
    try:
        idx = fs.init_central_db()
        existing = fs._rows(idx, "SELECT status, category FROM project_registry WHERE slug=?", (slug,))
        if existing and existing[0].get("status") == "archived":
            return _err("项目已归档，请用 fact_rebind activate=true 恢复后再初始化")
        db = fs.ensure_project(project_dir, slug, name=name, category=project_type)
        old = {r["key"]: r["value"] for r in fs._rows(db, "SELECT key,value FROM meta")}
        old_type = old.get("phase_template")
        template = fs.PHASE_TEMPLATES[project_type]
        encoded = json.dumps(template, ensure_ascii=False)
        # claude audit P0-2: 比较解析后的 list（JSON 字符串格式差异不算变化），
        # 避免同 type 重跑被格式噪音误触发副作用
        old_parsed = None
        if old_type:
            try:
                old_parsed = json.loads(old_type)
            except Exception:
                old_parsed = None
        if old_parsed != template:
            fs._exec(db, "INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", ("phase_template", encoded))
            fs._exec(db, "INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", ("current_phase", template[0]))
            fs._exec(db, "INSERT INTO events(text, created_at) VALUES(?,?)", (f"初始化项目类型: {project_type}", fs.now_iso()))
    except Exception as exc:  # pragma: no cover - defensive
        return _err(f"初始化失败: {exc}")
    return _ok(message="项目 fact.db 已初始化", db_path=db_path, slug=slug)


def _h_fact_status(args: Dict[str, Any], **kw: Any) -> str:
    db_path, err = _resolve(args, kw)
    if err:
        return _err(err)
    try:
        status = fs.status_of(db_path)
        # §6.7: 当前位置段
        meta_rows = fs._rows(db_path, "SELECT key, value FROM meta")
        meta = {r["key"]: r["value"] for r in meta_rows}
        current_phase = meta.get("current_phase")
        phase_template = None
        if meta.get("phase_template"):
            import json as _json
            try:
                phase_template = _json.loads(meta["phase_template"])
            except Exception:
                phase_template = None
        recent_events = fs._rows(
            db_path, "SELECT * FROM events ORDER BY created_at DESC, id DESC LIMIT 3"
        )
        # §6.7: goals 段（全部 active + 各 phase done 计数）
        active_goals = fs._rows(
            db_path, "SELECT id, title, phase, done_criteria, position FROM goals "
            "WHERE status='active' ORDER BY COALESCE(position, 999), id"
        )
        done_by_phase = fs._rows(
            db_path, "SELECT phase, COUNT(*) AS n FROM goals WHERE status='done' GROUP BY phase"
        )
        # §6.7: 交叉校验警告（phase 与 goal 状态脱钩）
        warning = None
        if current_phase and active_goals:
            active_phases = {g["phase"] for g in active_goals if g["phase"]}
            # 简单判据：active goals 的 phase 都早于当前 phase 时提示脱钩
            if phase_template and active_phases:
                try:
                    cur_idx = phase_template.index(current_phase)
                    stuck = [p for p in active_phases if p in phase_template and phase_template.index(p) < cur_idx]
                    if stuck:
                        warning = f"存在更早 phase 的 active goals（未推进）: {', '.join(sorted(stuck))}"
                except ValueError:
                    pass
        location = {
            "current_phase": current_phase,
            "phase_template": phase_template,
            "recent_events": recent_events,
        }
        goals_section = {
            "active_goals": active_goals,
            "done_by_phase": done_by_phase,
        }
        stale_days = int(meta.get("stale_days") or 14)
        idx_rows = fs._rows(fs.central_db_path(), "SELECT last_activity_at FROM project_registry WHERE db_path=?", (db_path,))
        stale = False
        if idx_rows and idx_rows[0].get("last_activity_at"):
            try:
                ts = fs.parse_timestamp_utc(idx_rows[0]["last_activity_at"])
                if not ts:
                    raise ValueError("timestamp parse failed")
                age = (fs.datetime.now(fs.timezone.utc) - ts).total_seconds() / 86400
                newest = os.path.getmtime(db_path)
                root = os.path.dirname(db_path)
                for dp, dns, fns in os.walk(root):
                    # claude audit P2-1: 深度 ≤2 应允许 dp 距 root 恰好 2 层（> 而非 >=）
                    if dp[len(root):].count(os.sep) > 2: dns[:] = []
                    for fn in fns:
                        if fn.startswith("fact.db"): continue
                        newest = max(newest, os.path.getmtime(os.path.join(dp, fn)))
                stale = age > stale_days and os.path.getmtime(db_path) < newest
            except Exception: pass
    except Exception as exc:
        return _err(f"读取状态失败: {exc}")
    return _ok(db_path=db_path, summary=status, location=location, goals=goals_section, warning=warning,
               stale_warning=("项目可能已过期，请更新活动记录" if stale else None))


def _h_fact_query(args: Dict[str, Any], **kw: Any) -> str:
    db_path, err = _resolve(args, kw)
    if err:
        return _err(err)
    # §6.8: 白名单 + goals/events (K1)
    if table := (args.get("table") or "").strip():
        if table not in ("tasks", "decisions", "issues", "experiments", "meta", "goals", "events"):
            return _err(f"未知表: {table}（可用 tasks/decisions/issues/experiments/meta/goals/events）")
        limit = int(args.get("limit") or 50)
        limit = max(1, min(limit, 200))
        try:
            rows = fs._rows(db_path, f"SELECT * FROM {table} LIMIT ?", (limit,))
        except Exception as exc:
            return _err(f"查询失败: {exc}")
        return _ok(db_path=db_path, table=table, count=len(rows), rows=rows)
    # §6.8: goal_id 明细分支（K1）
    if goal_id := args.get("goal_id"):
        try:
            goal = fs._rows(db_path, "SELECT * FROM goals WHERE id=?", (goal_id,))
            if not goal:
                return _err(f"goal_id 不存在: {goal_id}")
            tasks = fs._rows(db_path, "SELECT * FROM tasks WHERE goal_id=? ORDER BY id", (goal_id,))
            issues = fs._rows(db_path, "SELECT * FROM issues WHERE goal_id=? ORDER BY id", (goal_id,))
            experiments = fs._rows(db_path, "SELECT * FROM experiments WHERE goal_id=? ORDER BY id", (goal_id,))
            subgoals = fs._rows(db_path, "SELECT * FROM goals WHERE parent_goal_id=? ORDER BY id", (goal_id,))
            events = fs._rows(db_path, "SELECT * FROM events WHERE goal_id=? ORDER BY id", (goal_id,))
        except Exception as exc:
            return _err(f"goal 明细查询失败: {exc}")
        return _ok(db_path=db_path, goal=goal[0], tasks=tasks, issues=issues,
                   experiments=experiments, subgoals=subgoals, events=events)
    return _err("缺少参数: table 或 goal_id")


def _h_fact_index(args: Dict[str, Any], **kw: Any) -> str:
    idx = fs.central_db_path()
    try:
        fs.init_central_db()
        clauses, params = [], []
        if args.get("category"): clauses.append("category=?"); params.append(args["category"])
        if args.get("status"): clauses.append("status=?"); params.append(args["status"])
        rows = fs._rows(idx, "SELECT * FROM project_registry" + (" WHERE " + " AND ".join(clauses) if clauses else "") + " ORDER BY slug", tuple(params))
        for row in rows:
            row["path_ok"] = bool(os.path.exists(row.get("db_path", "")))
            if not row["path_ok"]:
                row["提示"] = "路径失联，请用 fact_rebind 修复"
            try:
                ts = fs.parse_timestamp_utc(row.get("last_activity_at") or "")
                if ts:
                    age = (fs.datetime.now(fs.timezone.utc) - ts).total_seconds() / 86400
                else:
                    age = (fs.datetime.now(fs.timezone.utc).timestamp() - os.path.getmtime(row["db_path"])) / 86400
                if age > 14: row["stale"] = True
            except Exception: pass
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
        if row.get("status") == "archived" and not args.get("activate"):
            return _err("项目已归档，确认后请传 activate=true")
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
        # claude audit P1-1: 两段 UPDATE 合并为单条，避免 activate 分支半激活
        # （status 已改但 db_path 未更新）的原子性风险；单条也避免 updated_at 被覆盖
        activated = False
        if row.get("status") == "archived" and args.get("activate"):
            fs._exec(idx, "UPDATE project_registry SET status='active', archived_at=NULL, db_path=?, updated_at=? WHERE slug=?", (after, fs.now_iso(), project.strip()))
            activated = True
        else:
            fs._exec(idx, "UPDATE project_registry SET db_path=?, updated_at=? WHERE slug=?",
                     (after, fs.now_iso(), project.strip()))
    except Exception as exc:
        return _err(f"fact_rebind 失败: {exc}")
    msg = "registry 路径已修复"
    if activated:
        msg += "，项目已重新激活"
    return _ok(message=msg, project=project.strip(), before=before, after=after)


def _h_fact_archive(args: Dict[str, Any], **kw: Any) -> str:
    db_path, err = _resolve(args, kw)
    if err:
        return _err(err)
    idx = fs.central_db_path()
    try:
        fs.init_central_db()
        rows = fs._rows(idx, "SELECT slug FROM project_registry WHERE db_path=?", (db_path,))
        if rows:
            # claude audit P1-2: 归档自检（active goals + open issues）必须针对已注册
            # 项目；未注册 → 直接 err（建档即注册不变量，防御性保护）
            goals = fs._rows(db_path, "SELECT id,title FROM goals WHERE status='active'")
            issues = fs._rows(db_path, "SELECT id,title FROM issues WHERE status='open'")
            if (goals or issues) and not args.get("force"):
                return _err("存在未关闭项目项", active_goals=goals, open_issues=issues)
            now = fs.now_iso()
            fs._exec(idx, "UPDATE project_registry SET status='archived', archived_at=?, updated_at=? WHERE slug=?", (now, now, rows[0]["slug"]))
            slug = rows[0]["slug"]
        else:
            return _err(f"项目未注册，无法归档: {db_path}")
    except Exception as exc:
        return _err(f"归档失败: {exc}")
    return _ok(message=f"项目已标记 archived: {slug}", guidance=["fact_archive 已完成", f"请人工 mv 项目目录到 已完成归档/{slug}/，若 db_path 失效再运行 fact_rebind"])


def _h_fact_goal_add(args: Dict[str, Any], **kw: Any) -> str:
    db_path, err = _resolve(args, kw)
    if err:
        return _err(err)
    title, err2 = _need(args, "title")
    if err2:
        return _err(err2)
    done_criteria, err3 = _need(args, "done_criteria")
    if err3:
        return _err(err3)
    parent_goal_id = args.get("parent_goal_id")
    position = args.get("position")
    phase = (args.get("phase") or "").strip() or None
    try:
        if parent_goal_id is not None:
            rows = fs._rows(db_path, "SELECT id FROM goals WHERE id=?", (parent_goal_id,))
            if not rows:
                return _err(f"parent_goal_id 不存在: {parent_goal_id}")
        if position is None:
            row = fs._rows(
                db_path,
                "SELECT COALESCE(MAX(position), 0) + 1 AS next_pos FROM goals WHERE parent_goal_id IS ?",
                (parent_goal_id,),
            )
            position = row[0]["next_pos"]
        if phase:
            templates = fs._rows(db_path, "SELECT value FROM meta WHERE key='phase_template'")
            if templates and templates[0]["value"]:
                import json as _json
                try:
                    tmpl = _json.loads(templates[0]["value"])
                except Exception:
                    tmpl = []
                if phase not in tmpl:
                    pass  # 软约束 K3：警告放行（handler 层以下返回 warning 字段）
        fs._exec(
            db_path,
            "INSERT INTO goals(title, done_criteria, status, parent_goal_id, phase, position, origin) "
            "VALUES(?,?,?,?,?,?, 'normal')",
            (title, done_criteria, "active", parent_goal_id, phase, position),
        )
        goal_id = fs._rows(db_path, "SELECT last_insert_rowid() AS id")[0]["id"]
        # 自动记 events（§6.1）
        fs._exec(
            db_path,
            "INSERT INTO events(goal_id, phase, text) VALUES(?,?,?)",
            (goal_id, phase, f"goal 创建: {title}"),
        )
        fs.touch_activity(db_path)
    except Exception as exc:
        return _err(f"goal 创建失败: {exc}")
    return _ok(goal_id=goal_id, title=title, done_criteria=done_criteria, phase=phase,
               position=position, message="goal 已创建")


def _h_fact_goal_update(args: Dict[str, Any], **kw: Any) -> str:
    db_path, err = _resolve(args, kw)
    if err:
        return _err(err)
    goal_id = args.get("goal_id")
    if goal_id is None:
        return _err("缺少必填参数: goal_id")
    status = (args.get("status") or "").strip()
    title = (args.get("title") or "").strip()
    done_criteria = (args.get("done_criteria") or "").strip()
    phase = (args.get("phase") or "").strip()
    confirm = bool(args.get("confirm"))
    try:
        rows = fs._rows(db_path, "SELECT * FROM goals WHERE id=?", (goal_id,))
        if not rows:
            return _err(f"goal_id 不存在: {goal_id}")
        g = rows[0]
        warning = None
        # 闭环检查 C8：status→done/abandoned 时未收尾项拦截
        if status in ("done", "abandoned") and not confirm:
            open_items = []
            for tbl in ("tasks", "issues"):
                cols = {r[1] for r in fs._get_conn(db_path).execute(f"PRAGMA table_info({tbl})")}
                if "goal_id" not in cols:
                    continue
                rws = fs._rows(db_path, f"SELECT id, title, status FROM {tbl} WHERE goal_id=?", (goal_id,))
                for r in rws:
                    if r["status"] in ("open", "todo", "doing", "blocked"):
                        open_items.append(f"{tbl}#{r['id']} {r['title']} ({r['status']})")
            exp = fs._rows(db_path, "SELECT id, name, verdict FROM experiments WHERE goal_id=?", (goal_id,))
            for r in exp:
                if r["verdict"] == "pending":
                    open_items.append(f"experiments#{r['id']} {r['name']} (pending)")
            if open_items:
                return _err(
                    "goal 有未收尾项，需 confirm=true 关闭。未收尾: " + " | ".join(open_items[:10])
                )
        sets, params = [], []
        if status:
            if status not in ("active", "done", "abandoned"):
                return _err(f"非法 status: {status}")
            sets.append("status=?")
            params.append(status)
            if status in ("done", "abandoned"):
                sets.append("completed_at=?")
                params.append(fs.now_iso())
            # 警告不拦截 B6：status→done 且 done_criteria 空
            if status == "done" and not (g.get("done_criteria") or done_criteria):
                if g.get("origin") in (None, "normal"):
                    # K7 强制：normal goal 无判据不能直接 done（claude audit P1 2026-08-31）
                    return _err("done_criteria 必填（K7）：goal 无完成判据不能标记 done")
                warning = "done_criteria 为空（回填豁免 origin=backfilled），已放行"
        if title:
            sets.append("title=?")
            params.append(title)
        if done_criteria:
            sets.append("done_criteria=?")
            params.append(done_criteria)
        if phase:
            sets.append("phase=?")
            params.append(phase)
        if sets:
            params.append(goal_id)
            fs._exec(db_path, f"UPDATE goals SET {', '.join(sets)} WHERE id=?", params)
            fs._exec(db_path, "INSERT INTO events(goal_id, text) VALUES(?,?)",
                     (goal_id, f"goal status 变更: {status or 'update'}"))
            fs.touch_activity(db_path)
    except Exception as exc:
        return _err(f"goal 更新失败: {exc}")
    return _ok(goal_id=goal_id, message="goal 已更新", warning=warning)


def _h_fact_phase_set(args: Dict[str, Any], **kw: Any) -> str:
    db_path, err = _resolve(args, kw)
    if err:
        return _err(err)
    phase, err2 = _need(args, "phase")
    if err2:
        return _err(err2)
    confirm = bool(args.get("confirm"))
    try:
        # 软守卫 K13：存在 active goals 且无 confirm → 拒绝并返回清单
        active = fs._rows(db_path, "SELECT id, title, phase FROM goals WHERE status='active' ORDER BY id")
        if active and not confirm:
            return _err(
                f"存在 {len(active)} 个 active goals，需 confirm=true 才可改 phase。active: "
                + " | ".join(f"#{g['id']} {g['title']}" for g in active[:10])
            )
        old = fs._rows(db_path, "SELECT value FROM meta WHERE key='current_phase'")
        old_phase = old[0]["value"] if old else None
        warning = None
        templates = fs._rows(db_path, "SELECT value FROM meta WHERE key='phase_template'")
        if templates and templates[0]["value"]:
            import json as _json
            try:
                tmpl = _json.loads(templates[0]["value"])
            except Exception:
                tmpl = []
            if phase not in tmpl:
                warning = f"phase 不在模板中: {phase}（模板: {'/'.join(tmpl)}）"
        fs._exec(db_path, "INSERT OR REPLACE INTO meta(key, value) VALUES('current_phase', ?)", (phase,))
        fs._exec(db_path, "INSERT INTO events(phase, text) VALUES(?,?)",
                 (old_phase, f"phase: {old_phase} → {phase}"))
        fs.touch_activity(db_path)
    except Exception as exc:
        return _err(f"phase 设置失败: {exc}")
    return _ok(message="current_phase 已更新", phase=phase, old_phase=old_phase, warning=warning)


def _h_fact_note_add(args: Dict[str, Any], **kw: Any) -> str:
    db_path, err = _resolve(args, kw)
    if err:
        return _err(err)
    text, err2 = _need(args, "text")
    if err2:
        return _err(err2)
    goal_id = args.get("goal_id")
    refs = args.get("refs")
    import json as _json
    if refs is not None:
        try:
            parsed = _json.loads(refs) if isinstance(refs, str) else refs
            if not isinstance(parsed, list):
                return _err("refs 必须是 JSON 数组")
            for item in parsed:
                if not isinstance(item, dict) or item.get("type") not in ("file", "decision_key", "issue_key", "task_id"):
                    return _err(f"refs 项越界: {item}（type 须 file/decision_key/issue_key/task_id）")
            refs_text = _json.dumps(parsed, ensure_ascii=False)
        except Exception as exc:
            return _err(f"refs 非法 JSON: {exc}")
    else:
        refs_text = None
    try:
        phase_row = fs._rows(db_path, "SELECT value FROM meta WHERE key='current_phase'")
        phase = phase_row[0]["value"] if phase_row else None
        fs._exec(db_path, "INSERT INTO events(goal_id, phase, text, refs) VALUES(?,?,?,?)",
                 (goal_id, phase, text, refs_text))
        fs.touch_activity(db_path)
    except Exception as exc:
        return _err(f"note 写入失败: {exc}")
    return _ok(message="note 已记录", text=text, phase=phase)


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
        rowcount = fs._exec_change(db_path, f"UPDATE tasks SET {', '.join(sets)} WHERE id=?", tuple(params))
        if rowcount == 0:
            return _err(f"task_id 不存在: {task_id}")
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
        rowcount = fs._exec_change(
            db_path,
            "UPDATE decisions SET status=?, updated_at=? WHERE decision_key=?",
            (status, fs.now_iso(), decision_key),
        )
        if rowcount == 0:
            return _err(f"decision_key 不存在: {decision_key}")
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
        rowcount = fs._exec_change(
            db_path,
            "UPDATE issues SET status='resolved', resolved_at=?, updated_at=? WHERE issue_key=?",
            (fs.now_iso(), fs.now_iso(), issue_key),
        )
        if rowcount == 0:
            return _err(f"issue_key 不存在: {issue_key}")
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
            "fact_query", "通用查询项目 fact.db 的表内容 / goal 明细",
            {"project": _P_PROJECT,
             "table": {**_P_STR, "description": "tasks/decisions/issues/experiments/meta/goals/events"},
             "goal_id": {"type": "integer", "description": "给定查 goal 明细（挂接任务/子目标/事件）"},
             "limit": {"type": "integer", "description": "最多返回行数(1-200)"}},
            ["project"],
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
            "fact_goal_add", "记录一条目标（goal），两层封顶 goal→subgoal",
            {"project": _P_PROJECT,
             "title": {**_P_STR, "description": "目标标题"},
             "done_criteria": {**_P_STR, "description": "完成判据（必填;回填豁免走 origin=backfilled）"},
             "parent_goal_id": {"type": "integer", "description": "父 goal id（可选）"},
             "phase": {**_P_STR, "description": "归属 phase（可选，须在模板内，否则警告放行）"},
             "position": {"type": "integer", "description": "同 parent 下排序（缺省=max+1）"}},
            ["project", "title", "done_criteria"],
        ),
        _schema(
            "fact_goal_update", "更新目标状态/标题/判据（闭环检查：有未收尾项需 confirm）",
            {"project": _P_PROJECT,
             "goal_id": {"type": "integer"},
             "status": {**_P_STR, "description": "active/done/abandoned"},
             "title": _P_STR, "done_criteria": _P_STR, "phase": _P_STR,
             "confirm": {"type": "boolean", "description": "强制关闭未收尾项"}},
            ["project", "goal_id"],
        ),
        _schema(
            "fact_phase_set", "设置项目当前阶段（meta.current_phase 唯一真源）",
            {"project": _P_PROJECT,
             "phase": {**_P_STR, "description": "阶段名（如 验证/修回）"},
             "confirm": {"type": "boolean", "description": "存在 active goals 时需 confirm"}},
            ["project", "phase"],
        ),
        _schema(
            "fact_note_add", "记录一条进展笔记（events 表，支持 refs 关联）",
            {"project": _P_PROJECT,
             "text": {**_P_STR, "description": "笔记内容"},
             "goal_id": {"type": "integer"},
             "refs": {**_P_STR, "description": "JSON 数组 [{\"type\":\"file|decision_key|issue_key|task_id\",\"value\":...}]"}},
            ["project", "text"],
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
    "fact_goal_add": _h_fact_goal_add,
    "fact_goal_update": _h_fact_goal_update,
    "fact_phase_set": _h_fact_phase_set,
    "fact_note_add": _h_fact_note_add,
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
    """Register only the five approved v3 model tools."""
    for schema in v3.schemas():
        name = schema["name"]
        handler = v3.HANDLERS.get(name)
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
    from pathlib import Path
    ctx.register_skill(
        name="fact-workflow",
        path=Path(__file__).parent / "skills" / "fact-workflow" / "SKILL.md",
        description="Use the five fact tools with proposal confirmation and factual records.",
    )
    logger.info("fact-infra: registered %d tools", len(v3.schemas()))
