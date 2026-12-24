"""Authenticated Fact board routes scoped to the current Hermes profile."""
from contextlib import closing
import importlib
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sqlite3
import sys

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from hermes_cli import projects_db
from hermes_cli.plugin_host_http_auth import admitted_for_sensitive_route
from hermes_constants import get_hermes_home


def _service():
    # Hermes imports the dashboard file as a top-level module. Give its sibling
    # service files a package rooted in this exact plugin copy.
    if __package__:
        return (importlib.import_module("..board_read", __package__),
                importlib.import_module("..board_write", __package__))
    name = f"{__name__}_package"
    root = Path(__file__).resolve().parents[1]
    spec = spec_from_file_location(name, root / "__init__.py", submodule_search_locations=[str(root)])
    package = module_from_spec(spec)
    sys.modules[name] = package
    try:
        spec.loader.exec_module(package)
        return (importlib.import_module(f"{name}.board_read"),
                importlib.import_module(f"{name}.board_write"))
    finally:
        # Route handlers keep their own module objects. A later Hermes remount
        # loads the new sources without reusing a sibling from the old router.
        for module in list(sys.modules):
            if module == name or module.startswith(name + "."):
                sys.modules.pop(module, None)


board, writer = _service()
v3 = board.v3


def _admit(request: Request):
    hosted = getattr(request.state, "hosted_http_authenticated", None)
    if hosted is False or (hosted is None and not admitted_for_sensitive_route(request)):
        raise HTTPException(401, "Authentication is required")


router = APIRouter(prefix="/board", dependencies=[Depends(_admit)])


def _response(result):
    if result["ok"]:
        return result
    code = result["error"]["code"]
    status = {
        "WORK_NOT_FOUND": 404, "NOT_FOUND": 404, "PROJECT_NOT_FOUND": 404,
        "VALIDATION_ERROR": 422, "CURSOR_SCOPE": 422,
        "DB_UNAVAILABLE": 503, "DB_BUSY": 503,
    }.get(code, 409)
    return JSONResponse(result, status_code=status)


def _route_error(exc):
    if isinstance(exc, board.ReadError):
        return _response(v3.err(exc.code, str(exc), exc.details))
    if isinstance(exc, ValueError):
        return _response(v3.err("VALIDATION_ERROR", str(exc)))
    return _response(board.storage_error(exc))


def _context():
    profile = projects_db.current_profile()
    # This identifier fences stale clients. The Hermes grant and current Project
    # membership are still checked independently on every request.
    return board._scope([str(get_hermes_home().resolve()), profile])


def _visible_projects(project_id=None):
    path = projects_db.projects_db_path()
    if not path.is_file():
        return []
    with closing(board.read_only(path)) as con:
        con.execute("BEGIN")
        profile = projects_db.current_profile()
        if project_id is None:
            return projects_db.list_projects(con, profile=profile)
        project = projects_db.get_project(con, project_id, profile=profile)
        return [project] if project and project.id == project_id and not project.archived else []


def _roots(project_id):
    projects = _visible_projects(project_id)
    if not projects:
        raise board.ReadError("PROJECT_NOT_FOUND", "Project is unavailable in this Hermes profile.")
    project = projects[0]
    paths = [folder.path for folder in project.folders]
    if project.primary_path:
        paths.append(project.primary_path)
    return {Path(path).resolve() for path in paths}


def _catalog(roots, work_id=None):
    index = v3._index_path()
    if not roots or not index.is_file():
        return []
    where, params = ("WHERE work_id=?", (work_id,)) if work_id is not None else ("", ())
    with closing(board.read_only(index)) as con:
        if not board._catalog_exists(con):
            return []
        bindings = []
        for row in con.execute(
            f"SELECT {board.CATALOG_FIELDS},db_path FROM work_registry {where} ORDER BY slug,work_id", params
        ):
            item = dict(row)
            registered = item.pop("db_path")
            if not registered or not Path(registered).is_absolute():
                continue
            raw_path = Path(registered)
            path = raw_path.resolve()
            inside = any(root in path.parents for root in roots)
            if not inside and not any(root in raw_path.parents for root in roots):
                continue
            available = inside and path.is_file()
            item["availability"] = "registered" if available else "broken_binding"
            bindings.append((item, path if available else None))
        return bindings


def _checked_context(body):
    context = body.get("context")
    if not isinstance(context, str):
        raise ValueError("The board context is required.")
    if context != _context():
        raise board.ReadError("STALE_CONTEXT", "The Hermes profile changed. Reload the Fact board.")
    return {key: value for key, value in body.items() if key != "context"}


def _binding(project_id, work_id):
    roots = _roots(project_id)
    rows = _catalog(roots, work_id)
    if not rows:
        raise board.ReadError("WORK_NOT_FOUND", "Fact Work is not registered to this Project.")
    item, path = rows[0]
    if path is None:
        raise board.ReadError("BROKEN_BINDING", "The registered Work is unavailable. Check the binding.")
    return path, item["work_id"]


@router.get("/projects")
def list_projects():
    try:
        return v3.ok({"context": _context(), "projects": [
            {"id": project.id, "name": project.name} for project in _visible_projects()
        ]})
    except (OSError, ValueError, sqlite3.Error) as exc:
        return _route_error(exc)


@router.get("/projects/{project_id}/works")
def list_works(project_id: str):
    try:
        works = _catalog(_roots(project_id))
        return v3.ok({"context": _context(), "works": [item for item, _ in works]})
    except (board.ReadError, OSError, ValueError, sqlite3.Error) as exc:
        return _route_error(exc)


@router.post("/projects/{project_id}/read")
def read(project_id: str, body: dict):
    try:
        args = _checked_context(body)
        v3._validate_public("fact_read", args)
        if args["action"] == "overview":
            raise ValueError("Use the board directory to list visible projects and Works.")
        return _response(board.read(args, _binding(project_id, args["work"])))
    except (board.ReadError, OSError, ValueError, sqlite3.Error) as exc:
        return _route_error(exc)


@router.post("/projects/{project_id}/move")
def move(project_id: str, body: dict):
    try:
        args = _checked_context(body)
        writer._validate(args)
        return _response(writer.move(args, _binding(project_id, args["work"])))
    except (board.ReadError, OSError, ValueError, sqlite3.Error) as exc:
        return _route_error(exc)
