"""Apply a board operation to the original Fact Task."""
import sqlite3

from . import board_read as board, v3


TRANSITIONS = {
    "start": ({"planned"}, "active"),
    "return": ({"active"}, "planned"),
    "complete": ({"planned", "active", "awaiting_confirmation"}, "done"),
    "cancel": ({"planned", "active"}, "cancelled"),
    "reopen": ({"done"}, "planned"),
    "restore": ({"cancelled"}, "planned"),
}


def _validate(args):
    props = {
        name: {"type": "string", "minLength": 1, "maxLength": v3.MAX_ID}
        for name in ("work", "task_id", "request_id")
    }
    props.update(goal_id={"type": ["string", "null"], "minLength": 1, "maxLength": v3.MAX_ID},
                 operation={"enum": list(TRANSITIONS)},
                 expected_version={"type": "integer", "minimum": 1},
                 confirmed={"type": "boolean"},
                 reason={"type": "string", "maxLength": 2000})
    v3._validate_schema_value(args, {
        "type": "object", "additionalProperties": False, "properties": props,
        "required": ["work", "task_id", "goal_id", "operation", "expected_version", "request_id"],
    }, "board_move")
    if args["operation"] == "cancel":
        if args.get("confirmed") is not True:
            raise board.ReadError("CONFIRMATION_REQUIRED", "Confirm the cancellation first.")
    elif "confirmed" in args or "reason" in args:
        raise ValueError("Only cancellation accepts confirmation or a reason.")


def move(args, binding):
    try:
        _validate(args)
        path, work_id = binding
        payload = {"board_move": args}
        with v3._write(path, expected_work=work_id) as con:
            prior = v3._receipt(con, args["request_id"], payload)
            if prior:
                return prior
            v3._guard_work(con)
            if con.execute("SELECT status FROM work").fetchone()[0] != "active":
                raise board.ReadError("INVALID_TRANSITION", "Only an active Work can edit tasks on the board.")
            row = board._task(con, args["task_id"])
            if row["parent_id"] != args["goal_id"]:
                raise board.ReadError("GROUP_CONFLICT", "Task belongs to a different Goal. Reload it.")
            board.goal_title(con, row["parent_id"])
            if row["version"] != args["expected_version"]:
                raise board.ReadError("VERSION_CONFLICT", "Task version changed. Reload it.")
            response = _apply(con, args, row, payload)
        v3._update_catalog(str(path))
        return response
    except board.ReadError as exc:
        return v3.err(exc.code, str(exc), exc.details)
    except (sqlite3.Error, OSError) as exc:
        return board.storage_error(exc)
    except ValueError as exc:
        return v3.err("VALIDATION_ERROR", str(exc))
    except RuntimeError as exc:
        code = str(exc)
        if code == "REQUEST_CONFLICT":
            return v3.err("CONFLICT", "This request ID already belongs to another operation.")
        return v3.err(code, {
            "WORK_ARCHIVED": "This Work is archived.",
            "WORK_COMPLETED": "This Work is completed.",
            "ADOPTION_REQUIRED": "Review and adopt this Work before editing tasks.",
            "STALE_PROPOSAL": "The completion proposal cannot be verified. Review it in Fact.",
        }.get(code, code))


def _apply(con, args, task, payload):
    operation = args["operation"]
    allowed, status = TRANSITIONS[operation]
    if task["status"] not in allowed:
        raise board.ReadError("INVALID_TRANSITION", f"{operation} is unavailable for status {task['status']}.")
    task_id = task["id"]
    pending = con.execute("""
        SELECT id FROM proposals WHERE kind='completion' AND status='pending' AND json_valid(payload_json)
        AND json_extract(payload_json,'$.target_type')='task'
        AND json_extract(payload_json,'$.target_id')=? LIMIT 2
    """, (task_id,)).fetchall()
    before = {"task": dict(task)}
    proposal_id = None
    if task["status"] == "awaiting_confirmation":
        if len(pending) != 1:
            raise RuntimeError("STALE_PROPOSAL")
        proposal_id = pending[0]["id"]
        proposal_sql = """SELECT id,status,confirmation_json,applied_at FROM proposals WHERE id=?"""
        before["proposal"] = dict(con.execute(proposal_sql, (proposal_id,)).fetchone())
        v3._confirm(con, {
            "action": "confirm", "work": args["work"], "request_id": args["request_id"],
            "proposal_id": proposal_id, "confirmation": {"summary": "Confirmed on the Fact board"},
        }, None)
    else:
        if pending:
            raise RuntimeError("STALE_PROPOSAL")
        if operation in {"start", "complete"}:
            v3._require_item_dependencies(con, task)
        v3._set_item_status(con, task_id, status, clear_completion=operation == "reopen")
    fresh = board._task(con, task_id)
    after = {"task": dict(fresh)}
    if proposal_id:
        after["proposal"] = dict(con.execute(proposal_sql, (proposal_id,)).fetchone())
    if operation == "cancel" and args.get("reason", "").strip():
        after["reason"] = args["reason"].strip()
    data = {key: fresh[key] for key in ("id", "title", "status", "version", "updated_at", "completed_at")}
    affected = {lane for lane, statuses in board.LANES.items()
                if status in statuses or task["status"] in statuses}
    counts = {lane: board._counts(con, fresh["parent_id"], lane).get(lane, 0) for lane in sorted(affected)}
    data.update(goal_id=fresh["parent_id"], proposal_id=proposal_id, counts=counts)
    return v3._commit(con, args["request_id"], payload, v3.ok(data), f"board_{operation}",
                      "task", task_id, proposal_id, before=before, after=after)
