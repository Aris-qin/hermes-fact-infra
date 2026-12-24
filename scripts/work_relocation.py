"""Reconcile moved, already registered v3 work databases with the central index."""
from __future__ import annotations

import os
import sqlite3
import stat
import tempfile
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from plugin.v3 import SCHEMA_VERSION, rebuild_catalog


def _open_read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)


def _registered_path_state(path: Path) -> str:
    try:
        metadata = path.stat()
    except FileNotFoundError:
        return "unavailable" if path.is_symlink() else "missing"
    except OSError:
        return "unavailable"
    return "present" if stat.S_ISREG(metadata.st_mode) else "unavailable"


def _read_candidate(path: Path) -> dict:
    before = path.stat()
    with closing(_open_read_only(path)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("BEGIN")
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version != SCHEMA_VERSION:
            raise ValueError(f"expected Fact schema {SCHEMA_VERSION}, found {version}")
        rows = connection.execute("SELECT id AS work_id,slug,status,revision FROM work").fetchmany(2)
        if len(rows) != 1:
            raise ValueError("expected one Work row")
    after = path.stat()
    if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
        raise ValueError("database was replaced while being checked")
    return {"path": str(path), "file_identity": [after.st_dev, after.st_ino], **dict(rows[0])}


def _discover(roots: list[str]) -> tuple[dict, dict, list]:
    by_id = defaultdict(list)
    by_slug = defaultdict(list)
    scan_errors = []
    seen = set()
    root_paths = tuple(Path(root) for root in roots)

    def walk_error(error):
        scan_errors.append({"path": str(error.filename), "message": str(error)})

    for root in root_paths:
        if not root.is_dir():
            scan_errors.append({"path": str(root), "message": "workspace directory unavailable"})
            continue
        for directory, subdirs, files in os.walk(root, onerror=walk_error):
            subdirs[:] = [name for name in subdirs if name != ".git"]
            if "fact.db" not in files:
                continue
            entry = Path(directory) / "fact.db"
            try:
                path = entry.resolve(strict=True)
                if path in seen:
                    continue
                if not any(root in path.parents for root in root_paths):
                    raise ValueError("database resolves outside the supplied workspaces")
                if path.name != "fact.db":
                    raise ValueError("database link does not point to a fact.db")
                candidate = _read_candidate(path)
            except (OSError, RuntimeError, sqlite3.Error, ValueError) as error:
                scan_errors.append({"path": str(entry), "message": str(error)})
                continue
            seen.add(path)
            by_id[candidate["work_id"]].append(candidate)
            by_slug[candidate["slug"]].append(candidate)

    for candidates in by_id.values():
        candidates.sort(key=lambda candidate: candidate["path"])
    return by_id, by_slug, sorted(scan_errors, key=lambda error: (error["path"], error["message"]))


def _assess(row: dict, candidates: list[dict], same_slug: list[dict]) -> dict:
    path = Path(row["db_path"])
    path_state = _registered_path_state(path)
    issues = []
    if path_state == "unavailable":
        issues.append("registered_path_unavailable")
    if len(candidates) > 1:
        issues.append("duplicate_work_id")
    if any(candidate["work_id"] != row["work_id"] for candidate in same_slug):
        issues.append("slug_conflict")
    if path_state == "present" and not any(item["path"] == str(path.resolve()) for item in candidates):
        try:
            registered = _read_candidate(path.resolve(strict=True))
        except (OSError, RuntimeError, sqlite3.Error, ValueError):
            issues.append("registered_database_unreadable")
        else:
            if registered["work_id"] != row["work_id"]:
                issues.append("registered_work_id_mismatch")
    candidate = candidates[0] if len(candidates) == 1 else None
    if candidate:
        if candidate["slug"] != row["slug"]:
            issues.append("slug_changed")
        if candidate["revision"] != row["observed_revision"]:
            issues.append("revision_changed")
        if candidate["status"] != row["status"]:
            issues.append("status_changed")
        if path_state == "present" and path.resolve() != Path(candidate["path"]):
            issues.append("registered_path_still_present")

    if issues:
        action = "review"
    elif path_state == "present":
        action = "unchanged" if candidate else "outside_scan"
    elif candidate:
        action = "relocate"
    else:
        action = "missing"
    conflicts = [candidate for candidate in same_slug if candidate["work_id"] != row["work_id"]]
    return {
        "registered": row,
        "path_state": path_state,
        "action": action,
        "issues": issues,
        "candidates": candidates,
        "slug_conflicts": sorted(conflicts, key=lambda candidate: candidate["path"]),
    }


def _plan(connection: sqlite3.Connection, index: Path, roots: list[str], works: list[str]) -> dict:
    connection.row_factory = sqlite3.Row
    registry = [dict(row) for row in connection.execute(
        "SELECT work_id,slug,root_path,db_path,observed_revision,status "
        "FROM work_registry ORDER BY slug,work_id"
    )]
    if works:
        unknown = set(works) - {row[key] for row in registry for key in ("work_id", "slug")}
        if unknown:
            raise ValueError(f"unregistered Work selectors: {', '.join(sorted(unknown))}")
        registry = [row for row in registry if row["work_id"] in works or row["slug"] in works]

    by_id, by_slug, errors = _discover(roots)
    entries = [_assess(row, by_id[row["work_id"]], by_slug[row["slug"]]) for row in registry]
    return {
        "version": 1,
        "index": str(index),
        "workspaces": roots,
        "works": works,
        "scan_errors": errors,
        "entries": entries,
    }


def _project_workspaces(project_db, selector: str) -> tuple[dict, list[str]]:
    path = Path(project_db).expanduser().resolve(strict=True)
    with closing(_open_read_only(path)) as connection:
        connection.execute("BEGIN")
        project = connection.execute("SELECT id,primary_path FROM projects WHERE id=?", (selector,)).fetchone()
        if project is None:
            project = connection.execute("SELECT id,primary_path FROM projects WHERE slug=?", (selector,)).fetchone()
        if project is None:
            raise ValueError(f"Hermes Project not found: {selector}")
        project_id, primary = project
        roots = [row[0] for row in connection.execute(
            "SELECT path FROM project_folders WHERE project_id=?", (project_id,)
        )]
    if primary:
        roots.append(primary)
    return {"database": str(path), "id": project_id}, roots


def _workspace_roots(workspaces) -> list[str]:
    return sorted({str(Path(root).expanduser().resolve()) for root in workspaces})


def preview_relocations(index, workspaces=(), works=(), *, project_db=None, project=None) -> dict:
    index = Path(index).expanduser().resolve(strict=True)
    project_ref = None
    if project is not None or project_db is not None:
        if not project or not project_db or workspaces:
            raise ValueError("provide --workspace, or --project and --projects-db together")
        project_ref, workspaces = _project_workspaces(project_db, project)
    roots = _workspace_roots(workspaces)
    if not roots:
        raise ValueError("provide at least one workspace directory")
    with closing(_open_read_only(index)) as connection:
        plan = _plan(connection, index, roots, sorted(set(works)))
    if project_ref:
        plan["project"] = project_ref
    return plan


def _backup_index(index: Path) -> Path:
    descriptor, filename = tempfile.mkstemp(prefix=index.name + ".pre-relocate-", suffix=".bak", dir=index.parent)
    os.close(descriptor)
    backup = Path(filename)
    try:
        with closing(_open_read_only(index)) as source, closing(sqlite3.connect(backup)) as destination:
            source.backup(destination)
    except BaseException:
        backup.unlink(missing_ok=True)
        raise
    return backup


def apply_relocations(index, approved: dict) -> dict:
    index = Path(index).expanduser().resolve(strict=True)
    if approved["version"] != 1 or approved["index"] != str(index):
        raise ValueError("relocation plan does not match this index")
    if approved["scan_errors"]:
        raise ValueError("resolve workspace scan errors and generate a new plan")

    proposed = [entry for entry in approved["entries"] if entry["action"] == "relocate"]
    if not proposed:
        return {"applied": [], "already_applied": [], "backup": None, "catalog": None}
    pending, already_applied = [], []
    with closing(sqlite3.connect(index.as_uri() + "?mode=rw", uri=True)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        if project := approved.get("project"):
            project_ref, roots = _project_workspaces(project["database"], project["id"])
            if project_ref != project or _workspace_roots(roots) != approved["workspaces"]:
                raise ValueError("Hermes Project folders changed; generate a new plan")
        fresh = _plan(connection, index, approved["workspaces"], approved["works"])
        if fresh["scan_errors"]:
            raise ValueError("workspace now has scan errors; generate a new plan")
        current = {entry["registered"]["work_id"]: entry for entry in fresh["entries"]}
        for entry in proposed:
            work_id = entry["registered"]["work_id"]
            actual = current.get(work_id)
            if actual == entry:
                pending.append(entry)
            elif (actual and actual["action"] == "unchanged" and actual["candidates"] == entry["candidates"]
                  and actual["registered"]["db_path"] == entry["candidates"][0]["path"]):
                already_applied.append(work_id)
            else:
                raise ValueError(f"relocation plan is stale for {work_id}; generate a new plan")

        if not pending:
            return {"applied": [], "already_applied": already_applied, "backup": None, "catalog": None}

        backup = _backup_index(index)
        for entry in pending:
            target = Path(entry["candidates"][0]["path"])
            if (_registered_path_state(Path(entry["registered"]["db_path"])) != "missing"
                    or _read_candidate(target) != entry["candidates"][0]):
                raise ValueError(f"relocation changed while applying: {entry['registered']['work_id']}")
            connection.execute("UPDATE work_registry SET root_path=?,db_path=? WHERE work_id=?",
                               (str(target.parent), str(target), entry["registered"]["work_id"]))
        connection.commit()

    result = {"applied": [entry["registered"]["work_id"] for entry in pending],
              "already_applied": already_applied, "backup": str(backup), "catalog": None}
    try:
        result["catalog"] = rebuild_catalog(index)
    except (OSError, sqlite3.Error) as error:
        result["catalog_error"] = str(error)
    return result
