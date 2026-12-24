"""Bounded Fact reads and the additive SQLite schema for board paging."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from . import v3


LANES = {
    "planned": ("planned", "blocked"),
    "active": ("active", "awaiting_confirmation"),
    "done": ("done",),
    "cancelled": ("cancelled",),
}
CARD_FIELDS = "id,title,status,updated_at,version"
VISIBLE = "kind='task' AND removed_at IS NULL"
PAGE_SIZE = 10
ACTIVE_PREVIEW_SIZE = 5
PAGING_FORMAT = 2


class ReadError(RuntimeError):
    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code = code
        self.details = details


def _lane(prefix=""):
    return "CASE " + " ".join(
        f"WHEN {prefix}status IN ({','.join(repr(s) for s in statuses)}) THEN '{lane}'"
        for lane, statuses in LANES.items()
    ) + " END"


LANE = _lane()
# Split seconds and fractional digits so SQLite's date parser never rounds the
# fraction. The offset (if present) applies to the whole-second component.
OFFSET = "substr(updated_at,-6,1) IN ('+','-')"
SECONDS = (
    "COALESCE(CAST(strftime('%s',substr(updated_at,1,19)||"
    f"CASE WHEN {OFFSET} THEN substr(updated_at,-6) ELSE '' END) AS INTEGER),"
    "-9223372036854775808)"
)
FRACTION = (
    "CASE WHEN substr(updated_at,20,1)='.' THEN "
    f"rtrim(rtrim(substr(updated_at,21,CASE WHEN {OFFSET} THEN length(updated_at)-26 "
    "ELSE length(updated_at)-20 END),'Zz'),'0') ELSE '' END"
)
_INDEXES = (
    f"CREATE INDEX fact_board_plan ON items(parent_id,({LANE}),position,id) WHERE {VISIBLE}",
    f"CREATE INDEX fact_board_recent ON items(parent_id,({LANE}),({SECONDS}),({FRACTION}),id) WHERE {VISIBLE}",
    "CREATE INDEX fact_board_goals ON items(position,id) WHERE kind='goal' AND removed_at IS NULL",
    "CREATE INDEX fact_board_records ON record_links(item_id,record_id)",
    "CREATE INDEX fact_board_files_item ON file_refs(item_id,id)",
    "CREATE INDEX fact_board_files_record ON file_refs(record_id,id)",
    "CREATE INDEX fact_board_history ON history(target_id,seq)",
    "CREATE INDEX fact_board_reverse_dependencies ON dependencies(requires_id,item_id)",
    "CREATE INDEX fact_board_pending_task ON proposals(json_extract(payload_json,'$.target_id')) "
    "WHERE kind='completion' AND status='pending' AND json_valid(payload_json) "
    "AND json_extract(payload_json,'$.target_type')='task'",
)


def _trigger(event):
    entries = []
    for row in ("OLD", "NEW"):
        if (event, row) in {("INSERT", "OLD"), ("DELETE", "NEW")}:
            continue
        lane = _lane(row + ".")
        entries.append(f"""SELECT json_array({row}.parent_id) AS group_key,{lane} AS lane
                            WHERE {row}.kind='task' AND {row}.removed_at IS NULL AND ({lane}) IS NOT NULL""")
    when = ""
    if event == "UPDATE":
        when = " WHEN " + " OR ".join(
            f"OLD.{field} IS NOT NEW.{field}"
            for field in ("kind", "removed_at", "parent_id", "title", "id", "version", "updated_at", "status")
        )
        when += f" OR (({_lane('OLD.')})='planned' AND OLD.position IS NOT NEW.position)"
    union = " UNION ".join(entries)
    return f"""CREATE TRIGGER fact_board_{event.lower()} AFTER {event} ON items{when}
               BEGIN
                 INSERT INTO fact_board_lanes(group_key,lane,revision,change_token)
                 SELECT group_key,lane,1,lower(hex(randomblob(16)))
                 FROM ({union}) AS affected WHERE 1
                 ON CONFLICT(group_key,lane) DO UPDATE
                 SET revision=revision+1,change_token=excluded.change_token;
               END"""


def _has_schema(con):
    return con.execute(
        "SELECT 1 FROM sqlite_schema WHERE name='fact_board_epoch' AND type='table'"
    ).fetchone() is not None


def ensure_schema(con):
    """Run inside an existing write transaction, including the initial upgrade."""
    if _has_schema(con):
        return
    con.execute("CREATE TABLE fact_board_epoch(epoch TEXT NOT NULL)")
    con.execute("INSERT INTO fact_board_epoch VALUES(lower(hex(randomblob(16))))")
    con.execute("""CREATE TABLE fact_board_lanes(
        group_key TEXT NOT NULL,lane TEXT NOT NULL,revision INTEGER NOT NULL,change_token TEXT NOT NULL,
        PRIMARY KEY(group_key,lane)) WITHOUT ROWID""")
    for statement in _INDEXES:
        con.execute(statement)
    for event in ("INSERT", "UPDATE", "DELETE"):
        con.execute(_trigger(event))


def rotate_epoch(con):
    """Invalidate cursors after an offline in-place restore, before serving reads."""
    ensure_schema(con)
    con.execute("UPDATE fact_board_epoch SET epoch=lower(hex(randomblob(16)))")


def read_only(path):
    con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
    con.row_factory = sqlite3.Row
    return con


def _catalog_exists(con):
    return con.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='work_registry'"
    ).fetchone() is not None


CATALOG_FIELDS = "work_id,slug,name,kind,purpose_excerpt,status,last_activity_at,observed_revision,indexed_at"


def overview(args):
    path = v3._index_path()
    if not path.is_file():
        return v3.ok({"works": [], "catalog_freshness": "unavailable", "cursor": None})
    limit = args.get("limit", 50)
    last = _cursor(args.get("cursor"), ["overview"], str)
    with closing(read_only(path)) as con:
        if not _catalog_exists(con):
            return v3.ok({"works": [], "catalog_freshness": "unavailable", "cursor": None})
        rows = con.execute(
            f"SELECT {CATALOG_FIELDS} FROM work_registry WHERE work_id>? ORDER BY work_id LIMIT ?",
            (last or "", limit + 1)
        ).fetchall()
    return v3.ok({"works": [dict(row) for row in rows[:limit]], "catalog_freshness": "index_only",
                  "cursor": _token(["overview"], rows[limit-1]["work_id"]) if len(rows) > limit else None})


def resolve(selector):
    path = Path(selector).expanduser()
    if path.is_dir():
        path = path / "fact.db"
    if path.is_file():
        return path.resolve(), None

    index = v3._index_path()
    if index.is_file():
        with closing(read_only(index)) as con:
            if _catalog_exists(con):
                rows = con.execute(
                    "SELECT work_id,db_path FROM work_registry WHERE work_id=? OR slug=? LIMIT 2",
                    (selector, selector)
                ).fetchall()
                if not rows and "work_aliases" in v3._legacy_tables(con):
                    rows = con.execute(
                        "SELECT r.work_id,r.db_path FROM work_aliases a JOIN work_registry r USING(work_id) "
                        "WHERE a.alias=?", (selector,)
                    ).fetchall()
                if len(rows) > 1:
                    raise ReadError("AMBIGUOUS_WORK", "Specify the Work ID.",
                                    {"candidates": [row["work_id"] for row in rows]})
                if rows:
                    return bound_path(rows[0]["db_path"]), rows[0]["work_id"]
    raise ReadError("WORK_NOT_FOUND", "Work is not registered. Supply a known Work ID, slug or local path.")


def bound_path(path):
    if not path or not Path(path).is_file():
        raise ReadError("BROKEN_BINDING", "The registered Work database is missing. Check the binding.")
    return Path(path).resolve()


def work_identity(con, expected=None):
    version = con.execute("PRAGMA user_version").fetchone()[0]
    if version != v3.SCHEMA_VERSION:
        code = "MIGRATION_REQUIRED" if version < v3.SCHEMA_VERSION else "UNSUPPORTED_SCHEMA"
        raise ReadError(code, "This Work database schema cannot be opened by the candidate.")
    rows = con.execute("SELECT id,slug,name,kind,status,revision,updated_at FROM work LIMIT 2").fetchall()
    if len(rows) != 1 or (expected is not None and rows[0]["id"] != expected):
        raise ReadError("BROKEN_BINDING", "The database does not contain the expected Work identity.")
    return dict(rows[0])


def read(args, binding=None):
    try:
        v3._validate_public("fact_read", args)
        action = args["action"]
        if action == "overview":
            return overview(args)
        path, expected = binding if binding else resolve(args["work"])
        info = path.stat()
        file_id = [info.st_dev, info.st_ino, getattr(info, "st_birthtime_ns", None)]
        # Normal reads use a read-only SQLite connection. Older schema-3 databases
        # need one additive upgrade, followed by a fresh snapshot.
        with closing(read_only(path)) as con:
            con.execute("BEGIN")
            work = work_identity(con, expected)
            if _has_schema(con):
                return _dispatch(con, args, work, file_id)
        with closing(v3._connect(path)) as con, con:
            con.execute("BEGIN IMMEDIATE")
            work_identity(con, expected)
            ensure_schema(con)
        with closing(read_only(path)) as con:
            con.execute("BEGIN")
            return _dispatch(con, args, work_identity(con, expected), file_id)
    except ReadError as exc:
        return v3.err(exc.code, str(exc), exc.details)
    except ValueError as exc:
        return v3.err("VALIDATION_ERROR", str(exc))
    except (OSError, sqlite3.Error) as exc:
        return storage_error(exc)


def storage_error(exc):
    if isinstance(exc, sqlite3.OperationalError) and getattr(exc, "sqlite_errorname", "") in {
        "SQLITE_BUSY", "SQLITE_LOCKED", "SQLITE_BUSY_SNAPSHOT"
    }:
        return v3.err("DB_BUSY", "Work database is busy. Retry the same request.", retryable=True)
    v3.logger.warning("Fact storage error: %s", exc)
    return v3.err("DB_UNAVAILABLE", "The Fact database cannot be opened or upgraded.")


def _dispatch(con, args, work, file_id):
    action = args["action"]
    if action == "work":
        return _work(con, work)
    if action == "goal":
        return _goal(con, args, work, file_id)
    if action == "task":
        row = _task(con, args["task_id"])
        data = dict(row)
        if data["status"] == "blocked":
            event = con.execute("""SELECT json_extract(after_json,'$.reason') FROM history
                    WHERE target_id=? AND operation='record_block'
                    ORDER BY seq DESC LIMIT 1""", (data["id"],)).fetchone()
            if event and event[0]:
                data["block_reason"] = event[0]
        return v3.ok(data, revision=work["revision"])
    if action == "record":
        row = con.execute("""SELECT id,kind,title,body,payload_json,status,issue_key,decision_key,
                             supersedes_id,version,created_at,updated_at FROM records WHERE id=?""",
                          (args["record_id"],)).fetchone()
        if not row:
            raise ReadError("NOT_FOUND", "Record not found in this Work.")
        data = dict(row)
        data["payload"] = json.loads(data.pop("payload_json"))
        return v3.ok(data, revision=work["revision"])
    return _evidence(con, args, work, file_id)


def _task(con, task_id, include_removed=False):
    row = con.execute(
        """SELECT id,kind,parent_id,title,description,status,position,version,completed_at,
                  removed_at,updated_at,created_at FROM items WHERE kind='task' AND id=?"""
        + ("" if include_removed else " AND removed_at IS NULL"), (task_id,)
    ).fetchone()
    if row is None:
        raise ReadError("NOT_FOUND", "Task not found in this Work.")
    return row


def _counts(con, group, lane=None):
    where = f"{VISIBLE} AND parent_id IS ?"
    params = [group]
    if lane:
        where += f" AND ({LANE})=?"
        params.append(lane)
    rows = con.execute(f"SELECT {LANE},count(*) FROM items WHERE {where} GROUP BY {LANE}", params)
    return {key: count for key, count in rows if key is not None}


def _work(con, work):
    work["purpose"] = con.execute("SELECT purpose FROM work WHERE id=?", (work["id"],)).fetchone()[0]
    groups = {row["id"]: {"goal_id": row["id"], "parent_id": row["parent_id"],
                          "title": row["title"], "counts": dict.fromkeys(LANES, 0)}
              for row in con.execute("""SELECT id,parent_id,title FROM items
                    WHERE kind='goal' AND removed_at IS NULL ORDER BY position,id""")}
    groups[None] = {"goal_id": None, "parent_id": None, "title": "未归属", "counts": dict.fromkeys(LANES, 0)}
    for group, lane, count in con.execute(
        f"SELECT parent_id,{LANE},count(*) FROM items WHERE {VISIBLE} GROUP BY parent_id,{LANE}"
    ):
        if group in groups and lane is not None:
            groups[group]["counts"][lane] = count
    return v3.ok({"work": work, "groups": list(groups.values())})


def goal_title(con, group):
    if group is None:
        return "未归属"
    row = con.execute(
        "SELECT title FROM items WHERE id=? AND kind='goal' AND removed_at IS NULL", (group,)
    ).fetchone()
    if not row:
        raise ReadError("NOT_FOUND", "Goal is unavailable in this Work.")
    return row["title"]


def _goal(con, args, work, file_id):
    group = args["goal_id"]
    title = goal_title(con, group)
    selected = args.get("lane")
    counts = _counts(con, group, selected)
    if selected:
        limit = PAGE_SIZE
        if args.get("preview"):
            limit = {"active": ACTIVE_PREVIEW_SIZE, "done": 0, "cancelled": 0}.get(selected)
            if limit is None:
                limit = PAGE_SIZE - min(ACTIVE_PREVIEW_SIZE, _counts(con, group, "active").get("active", 0))
        lanes = {selected: _lane_page(con, work, file_id, group, selected, counts.get(selected, 0),
                                      limit, args.get("cursor"))}
    else:
        active = min(ACTIVE_PREVIEW_SIZE, counts.get("active", 0))
        lanes = {lane: _lane_page(con, work, file_id, group, lane, counts.get(lane, 0), limit)
                 for lane, limit in zip(LANES, (PAGE_SIZE - active, active, 0, 0))}
    return v3.ok({"goal_id": group, "title": title, "lanes": lanes}, revision=work["revision"])


def _scope(parts):
    return v3._hash(parts)[:24]


def _token(scope, value):
    return v3._encode_cursor([_scope(scope), value])


def _cursor(cursor, scope, value_type):
    if cursor is None:
        return None
    data = v3._decode_cursor(cursor)
    if not isinstance(data, list) or len(data) != 2 or type(data[1]) is not value_type:
        raise ValueError("Invalid cursor format.")
    if data[0] != _scope(scope):
        raise ReadError("CURSOR_SCOPE", "Cursor belongs to a different Work, group or view.")
    return data[1]


def _lane_cursor(prior, lane):
    if (len(prior) not in (3, 4) or not isinstance(prior[0], str)
            or not isinstance(prior[1], str) or type(prior[2]) is not int or prior[2] < 1):
        raise ValueError("Invalid partition cursor.")
    snapshot, last_id, seen = prior[:3]
    # A cursor is issued only for a full page with more results. Format 1
    # counted the first page plus whole continuation batches in seen.
    first_limit = prior[3] if len(prior) == 4 else (seen - 1) % PAGE_SIZE + 1
    allowed_limits = {
        "planned": range(PAGE_SIZE - ACTIVE_PREVIEW_SIZE, PAGE_SIZE + 1),
        "active": (ACTIVE_PREVIEW_SIZE, PAGE_SIZE),
        "done": (PAGE_SIZE,),
        "cancelled": (PAGE_SIZE,),
    }
    if (type(first_limit) is not int or first_limit not in allowed_limits[lane]
            or first_limit > seen or (seen - first_limit) % PAGE_SIZE):
        raise ValueError("Invalid partition cursor capacity.")
    return snapshot, last_id, seen, first_limit


def _lane_page(con, work, file_id, group, lane, count, limit, cursor=None):
    if not limit:
        return {"cards": [], "count": count, "remaining": count, "cursor": None, "reset": False}
    scope = ["lane", work["id"], group, lane]
    prior = _cursor(cursor, scope, list)
    revision = con.execute(
        "SELECT revision,change_token FROM fact_board_lanes WHERE group_key=json_array(?) AND lane=?",
        (group, lane)
    ).fetchone()
    epoch = con.execute("SELECT epoch FROM fact_board_epoch").fetchone()[0]
    snapshot = _scope([PAGING_FORMAT, file_id, epoch, list(revision) if revision else None])
    first_limit = limit
    reset = False
    if prior is not None:
        prior_snapshot, last_id, prior_seen, first_limit = _lane_cursor(prior, lane)
        reset = prior_snapshot != snapshot
        limit = first_limit if reset else PAGE_SIZE
    where = f"{VISIBLE} AND parent_id IS ? AND ({LANE})=?"
    keys, direction, compare = (("position", "id"), "ASC", ">") if lane == "planned" else (
        (SECONDS, FRACTION, "id"), "DESC", "<"
    )
    key_expr = ",".join(keys)
    params = [group, lane]
    seen = 0
    if prior is not None and not reset:
        boundary = con.execute(f"SELECT {key_expr} FROM items WHERE id=? AND {where}",
                               (last_id, group, lane)).fetchone()
        if boundary is None or prior_seen >= count:
            raise ValueError("Cursor boundary not found.")
        where += f" AND ({key_expr}) {compare} ({','.join('?' for _ in keys)})"
        params.extend(boundary)
        seen = prior_seen
    order = ",".join(f"{key} {direction}" for key in keys)
    cards = [dict(row) for row in con.execute(
        f"SELECT {CARD_FIELDS} FROM items WHERE {where} ORDER BY {order} LIMIT ?", (*params, limit)
    )]
    remaining = max(0, count - seen - len(cards))
    next_cursor = (_token(scope, [snapshot, cards[-1]["id"], seen + len(cards), first_limit])
                   if cards and remaining else None)
    return {"cards": cards, "count": count, "remaining": remaining, "cursor": next_cursor, "reset": reset}


def _evidence(con, args, work, file_id):
    section = args["section"]
    goal_id, task_id, record_id = args.get("goal_id"), args.get("task_id"), args.get("record_id")
    item_id = task_id or goal_id
    if task_id:
        _task(con, task_id, include_removed=True)
    if goal_id and not con.execute("SELECT 1 FROM items WHERE id=? AND kind='goal'", (goal_id,)).fetchone():
        raise ReadError("NOT_FOUND", "Goal not found in this Work.")
    if record_id and not con.execute("SELECT 1 FROM records WHERE id=?", (record_id,)).fetchone():
        raise ReadError("NOT_FOUND", "Record not found in this Work.")
    if section == "migration_review":
        row = con.execute("SELECT value FROM legacy_meta WHERE key='migration_review_report'").fetchone()
        return v3.ok({"migration_review": json.loads(row[0]) if row else None})
    limit = args.get("limit", 20)
    scope = ["evidence", work["id"], section, goal_id, task_id, record_id]
    if section == "history":
        target_type = "task" if task_id else "goal" if goal_id else "record"
        return _history(con, args, scope, file_id, item_id or record_id, target_type, limit)
    state = _cursor(args.get("cursor"), scope, list)
    snapshot = _scope([file_id, work["revision"]])
    if state is not None:
        if len(state) != 2 or not isinstance(state[1], str):
            raise ValueError("Invalid evidence cursor.")
        if state[0] != snapshot:
            raise ReadError("CURSOR_STALE", "Work changed. Start this evidence query again.")
    last = state[1] if state else ""
    if section == "links":
        rows = con.execute(
            """WITH refs AS (
                SELECT json_array('item',item_id,relation) AS id,'item' AS target_type,item_id AS target_id,relation
                  FROM record_links WHERE record_id=?
                UNION ALL
                SELECT json_array('record',target_id,relation),'record',target_id,relation
                  FROM record_relations WHERE source_id=?
            ) SELECT id,target_type,target_id,relation FROM refs WHERE id>? ORDER BY id LIMIT ?""",
            (record_id, record_id, last, limit + 1)
        ).fetchall()
    elif section == "records":
        where, params = ("id>?", [last]) if item_id is None else (
            "id IN (SELECT record_id FROM record_links WHERE item_id=? AND record_id>?)", [item_id, last]
        )
        rows = con.execute(f"""SELECT id,kind,title,status,version,updated_at FROM records
                             WHERE {where} ORDER BY id LIMIT ?""", (*params, limit+1)).fetchall()
    else:
        where, params = "id>?", [last]
        if record_id:
            where += " AND record_id=?"
            params.append(record_id)
        elif item_id:
            where = """id IN (SELECT id FROM file_refs WHERE item_id=? AND id>?
                            UNION SELECT f.id FROM record_links l JOIN file_refs f USING(record_id)
                            WHERE l.item_id=? AND f.id>?)"""
            params = [item_id, last, item_id, last]
        rows = [dict(row) for row in con.execute(
            f"""SELECT id,record_id,item_id,locator,storage,role,purpose,handoff_status,corpus_id,created_at
                FROM file_refs WHERE {where} ORDER BY id LIMIT ?""", (*params, limit+1)
        )]
        root = Path(con.execute("PRAGMA database_list").fetchone()[2]).parent
        for row in rows[:limit]:
            if row["storage"] == "local":
                locator = Path(row["locator"])
                file = (root / locator).resolve()
                row["broken_reference"] = locator.is_absolute() or root not in file.parents or not file.exists()
    return _evidence_page(rows, limit, scope, [snapshot, rows[limit-1]["id"]] if len(rows) > limit else None)


def _history(con, args, scope, file_id, entity, target_type, limit):
    epoch = con.execute("SELECT epoch FROM fact_board_epoch").fetchone()[0]
    snapshot = _scope([file_id, epoch])
    last, anchor = 0, con.execute("SELECT COALESCE(max(seq),0) FROM history").fetchone()[0]
    state = _cursor(args.get("cursor"), scope, list)
    if state is not None:
        if len(state) != 3 or not all(type(i) is int for i in state[1:]) or not 0 <= state[1] <= state[2]:
            raise ValueError("Invalid history cursor.")
        if state[0] != snapshot or state[2] > anchor:
            raise ReadError("CURSOR_STALE", "History snapshot changed. Start the query again.")
        last, anchor = state[1:]
    where = "seq>? AND seq<=?"
    params = [last, anchor]
    table = "records" if target_type == "record" else "items"
    legacy = "target_type IN ('work','proposal') AND (operation GLOB 'plan_*' OR operation GLOB 'record_*')"
    if entity:
        where += f""" AND ((target_id=? AND target_type=?) OR (({legacy}) AND (
                         EXISTS (SELECT 1 FROM json_each(before_json,'$.{table}') WHERE key=?)
                         OR EXISTS (SELECT 1 FROM json_each(after_json,'$.{table}') WHERE key=?)
                       ))"""
        params.extend((entity, target_type, entity, entity))
        if table == "items":
            where += """ OR (operation IN ('finish_confirm','finish_continue') AND EXISTS (
                SELECT 1 FROM proposals p WHERE p.id=history.proposal_id AND json_valid(p.payload_json)
                AND json_extract(p.payload_json,'$.target_type')=?
                AND json_extract(p.payload_json,'$.target_id')=?
            ))"""
            params.extend((target_type, entity))
        where += ")"
    rows = [dict(row) for row in con.execute(
        f"""SELECT seq,operation,target_type,target_id,before_json,after_json,
                   request_id,proposal_id,source_session,occurred_at
            FROM history WHERE {where} ORDER BY seq LIMIT ?""", (*params, limit+1)
    )]
    if entity:
        for row in rows[:limit]:
            if row["target_type"] in {"work", "proposal"} and row["operation"].startswith(("plan_", "record_")):
                for field in ("before_json", "after_json"):
                    payload = json.loads(row[field]) if row[field] is not None else {}
                    matching = payload.get(table, {})
                    row[field] = v3._json({table: {entity: matching[entity]}}) if entity in matching else None
            if row["operation"] == "finish_prepare" and row["after_json"]:
                payload = json.loads(row["after_json"])
                if "summary" in payload:
                    payload["summary"].pop("open_items", None)
                    payload["summary"].pop("open_issues", None)
                    row["after_json"] = v3._json(payload)
    return _evidence_page(rows, limit, scope, [snapshot, rows[limit-1]["seq"], anchor] if len(rows) > limit else None)


def _evidence_page(rows, limit, scope, next_state):
    return v3.ok({"items": [dict(row) for row in rows[:limit]],
                  "cursor": _token(scope, next_state) if next_state else None})
