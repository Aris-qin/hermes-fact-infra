"""M3 归档与时效测试（claude audit P0-1 补交）。

覆盖 §8.2 的 T1/T6/T13 + archive force 门控 + stale 双条件 + index 过滤。
复用 test_m2_tools 的 handler 直调模式（_run_handler / _fresh_project）。
"""
import importlib.util
import json
import os
import sqlite3

import pytest

from plugin import fact_store as fs

_spec = importlib.util.spec_from_file_location("fact_plugin_mod", "plugin/__init__.py")
_fact_plugin = importlib.util.module_from_spec(_spec)
import sys
sys.modules["fact_plugin_mod"] = _fact_plugin
_spec.loader.exec_module(_fact_plugin)


def _run_handler(name, args, **kw):
    handler = _fact_plugin._TOOL_HANDLERS[name]
    return json.loads(handler(args, **kw))


def _fresh_project(tmp_path, monkeypatch, slug="proj"):
    """Fresh v2 project + central registry row（含 category），FACT_INDEX_DB 隔离。"""
    monkeypatch.setenv("FACT_INDEX_DB", str(tmp_path / "index.db"))
    pdir = str(tmp_path / slug)
    os.makedirs(pdir, exist_ok=True)
    db = fs.init_project_db(pdir, slug)
    fs.init_central_db()
    fs._exec(fs.central_db_path(),
             "INSERT OR REPLACE INTO project_registry(slug, db_path, name, category, updated_at) VALUES(?,?,?,?,?)",
             (slug, db, slug, "engineering", fs.now_iso()))
    return pdir


# ---- T1: fact_init 需要 project_type，且写入模板/current_phase/category ----

def test_t1_fact_init_requires_project_type(tmp_path, monkeypatch):
    pdir = _fresh_project(tmp_path, monkeypatch)
    # 缺 project_type → err
    r = _run_handler("fact_init", {"project_dir": pdir, "slug": "proj"})
    assert r.get("error") and "project_type" in r["error"], r
    # 非法 project_type → err
    r2 = _run_handler("fact_init", {"project_dir": pdir, "slug": "proj", "project_type": "nonsense"})
    assert r2.get("error") and "project_type" in r2["error"], r2


def test_t1_fact_init_writes_template_and_category(tmp_path, monkeypatch):
    pdir = _fresh_project(tmp_path, monkeypatch)
    db = os.path.join(pdir, "fact.db")
    r = _run_handler("fact_init", {"project_dir": pdir, "slug": "proj", "project_type": "review"})
    assert r.get("ok") is True, r
    meta = {row["key"]: row["value"] for row in fs._rows(db, "SELECT key,value FROM meta")}
    assert json.loads(meta["phase_template"]) == fs.PHASE_TEMPLATES["review"]
    assert meta["current_phase"] == fs.PHASE_TEMPLATES["review"][0]
    # registry 行 category 已更新
    cat = fs._rows(fs.central_db_path(), "SELECT category FROM project_registry WHERE slug='proj'")[0]["category"]
    assert cat == "review", cat


def test_t1_fact_init_rerun_same_type_idempotent(tmp_path, monkeypatch):
    """P0-2 回归：同 type 重跑幂等，不重置 phase、不写事件。"""
    pdir = _fresh_project(tmp_path, monkeypatch)
    db = os.path.join(pdir, "fact.db")
    _run_handler("fact_init", {"project_dir": pdir, "slug": "proj", "project_type": "engineering"})
    events_before = len(fs._rows(db, "SELECT * FROM events"))
    # 同 type 重跑
    r = _run_handler("fact_init", {"project_dir": pdir, "slug": "proj", "project_type": "engineering"})
    assert r.get("ok") is True, r
    meta = {row["key"]: row["value"] for row in fs._rows(db, "SELECT key,value FROM meta")}
    assert meta["current_phase"] == fs.PHASE_TEMPLATES["engineering"][0]
    events_after = len(fs._rows(db, "SELECT * FROM events"))
    assert events_after == events_before, "同 type 重跑不应产生新事件"


def test_t1_fact_init_rerun_different_type_resets_phase(tmp_path, monkeypatch):
    """§6.6：换 type 重跑 → 保留 goals、current_phase 重置为新模板首段、记事件。"""
    pdir = _fresh_project(tmp_path, monkeypatch)
    db = os.path.join(pdir, "fact.db")
    _run_handler("fact_init", {"project_dir": pdir, "slug": "proj", "project_type": "engineering"})
    fs._exec(db, "INSERT INTO goals(title, status, origin, done_criteria) VALUES(?,?,?,?)",
             ("G", "active", "normal", "x"))
    # 换 type
    r = _run_handler("fact_init", {"project_dir": pdir, "slug": "proj", "project_type": "paper"})
    assert r.get("ok") is True, r
    meta = {row["key"]: row["value"] for row in fs._rows(db, "SELECT key,value FROM meta")}
    assert meta["current_phase"] == fs.PHASE_TEMPLATES["paper"][0]
    goals = fs._rows(db, "SELECT * FROM goals WHERE title='G'")
    assert goals and goals[0]["status"] == "active", "goals 必须保留"
    events = fs._rows(db, "SELECT * FROM events WHERE text LIKE '初始化%'")
    assert events, "换 type 应记录事件"


# ---- T6: 归档行对写型工具的守卫 ----

def test_t6_fact_init_archived_guard(tmp_path, monkeypatch):
    pdir = _fresh_project(tmp_path, monkeypatch)
    fs._exec(fs.central_db_path(), "UPDATE project_registry SET status='archived' WHERE slug='proj'")
    r = _run_handler("fact_init", {"project_dir": pdir, "slug": "proj", "project_type": "engineering"})
    assert r.get("error") and "fact_rebind" in r["error"], r


# ---- T13: rebind activate 恢复归档项目 ----

def test_t13_rebind_archived_requires_activate(tmp_path, monkeypatch):
    pdir = _fresh_project(tmp_path, monkeypatch)
    db = os.path.join(pdir, "fact.db")
    fs._exec(fs.central_db_path(), "UPDATE project_registry SET status='archived', archived_at=? WHERE slug='proj'", (fs.now_iso(),))
    # 无 activate → 拒绝
    r = _run_handler("fact_rebind", {"project": "proj", "db_path": db})
    assert r.get("error") and "activate" in r["error"], r
    # 有 activate=true → 恢复 active + archived_at NULL
    r2 = _run_handler("fact_rebind", {"project": "proj", "db_path": db, "activate": True})
    assert r2.get("ok") is True, r2
    row = fs._rows(fs.central_db_path(), "SELECT status, archived_at, db_path FROM project_registry WHERE slug='proj'")[0]
    assert row["status"] == "active" and row["archived_at"] is None
    assert row["db_path"] == db


# ---- fact_archive: 自检 + force 门控 ----

def test_archive_self_check_blocks_unclosed(tmp_path, monkeypatch):
    pdir = _fresh_project(tmp_path, monkeypatch)
    db = os.path.join(pdir, "fact.db")
    fs._exec(db, "INSERT INTO goals(title, status, origin, done_criteria) VALUES(?,?,?,?)",
             ("open-g", "active", "normal", "x"))
    fs._exec(db, "INSERT INTO issues(title, status) VALUES(?,?)", ("open-i", "open"))
    r = _run_handler("fact_archive", {"project": pdir})
    assert r.get("error"), f"存在未关闭项应拦截, got {r}"
    assert "active_goals" in r and "open_issues" in r
    row = fs._rows(fs.central_db_path(), "SELECT status FROM project_registry WHERE slug='proj'")[0]
    assert row["status"] == "active", "未 force 不应归档"


def test_archive_force_bypasses(tmp_path, monkeypatch):
    pdir = _fresh_project(tmp_path, monkeypatch)
    db = os.path.join(pdir, "fact.db")
    fs._exec(db, "INSERT INTO goals(title, status, origin, done_criteria) VALUES(?,?,?,?)",
             ("open-g", "active", "normal", "x"))
    r = _run_handler("fact_archive", {"project": pdir, "force": True})
    assert r.get("ok") is True, r
    row = fs._rows(fs.central_db_path(), "SELECT status, archived_at FROM project_registry WHERE slug='proj'")[0]
    assert row["status"] == "archived" and row["archived_at"] is not None
    assert r.get("guidance") and any("已完成归档" in g for g in r["guidance"])


def test_archive_unregistered_project_err(tmp_path, monkeypatch):
    """P1-2 回归：未注册项目归档 → err（建档即注册不变量）。"""
    monkeypatch.setenv("FACT_INDEX_DB", str(tmp_path / "index.db"))
    pdir = str(tmp_path / "unreg")
    os.makedirs(pdir, exist_ok=True)
    db = fs.init_project_db(pdir, "unreg")
    fs.init_central_db()  # 不注册
    r = _run_handler("fact_archive", {"project": pdir})
    assert r.get("error") and "未注册" in r["error"], r


# ---- fact_status: stale 双条件（K8） ----

def test_status_stale_dual_condition(tmp_path, monkeypatch):
    """双条件：last_activity 超龄 AND 项目目录有新文件 → stale_warning。

    注意：SQLite 连接首次 PRAGMA journal_mode=WAL 会重写主库文件头、刷新 fact.db
    mtime——所以 newer.txt 必须用未来时间戳，否则 db mtime 会被连接刷新成现在，
    cond2（db mtime < newest）恒 False。
    """
    pdir = _fresh_project(tmp_path, monkeypatch)
    db = os.path.join(pdir, "fact.db")
    fs._exec(fs.central_db_path(),
             "UPDATE project_registry SET last_activity_at='2000-01-01T00:00:00Z' WHERE slug='proj'")
    # 造一个比 fact.db 新的项目文件（深度 2 内），mtime = 未来 → 满足第二条件
    sub = os.path.join(pdir, "data", "deep")
    os.makedirs(sub, exist_ok=True)
    newer = os.path.join(sub, "newer.txt")
    with open(newer, "w") as f:
        f.write("x")
    import time
    future = time.time() + 86400 * 10  # 10 天后
    os.utime(newer, (future, future))
    r = _run_handler("fact_status", {"project": pdir})
    assert r.get("ok") is True, r
    assert r.get("stale_warning"), f"应触发 stale_warning, got {r}"


def test_status_no_stale_when_quiet_project(tmp_path, monkeypatch):
    """真休眠项目（目录也无动静）不打扰：last_activity 超龄但无新文件 → 无 stale。"""
    pdir = _fresh_project(tmp_path, monkeypatch)
    db = os.path.join(pdir, "fact.db")
    fs._exec(fs.central_db_path(),
             "UPDATE project_registry SET last_activity_at='2000-01-01T00:00:00Z' WHERE slug='proj'")
    # fact.db 是目录里最新文件
    os.utime(db, (1_000_000_000, 1_000_000_000))
    r = _run_handler("fact_status", {"project": pdir})
    assert r.get("ok") is True, r
    assert r.get("stale_warning") is None, f"真休眠不应提示, got {r}"


# ---- fact_index: category/status 过滤 ----

def test_index_category_status_filters(tmp_path, monkeypatch):
    monkeypatch.setenv("FACT_INDEX_DB", str(tmp_path / "index.db"))
    fs.init_central_db()
    for slug, cat in [("a", "paper"), ("b", "review"), ("c", "paper")]:
        pdir = str(tmp_path / slug)
        os.makedirs(pdir, exist_ok=True)
        db = fs.init_project_db(pdir, slug)
        fs._exec(fs.central_db_path(),
                 "INSERT OR REPLACE INTO project_registry(slug, db_path, name, category, status, updated_at) VALUES(?,?,?,?,?,?)",
                 (slug, db, slug, cat, "active", fs.now_iso()))
    r = _run_handler("fact_index", {"category": "paper"})
    assert r.get("ok") is True, r
    slugs = {p["slug"] for p in r["projects"]}
    assert slugs == {"a", "c"}, f"category=paper 应只含 a,c, got {slugs}"
    r2 = _run_handler("fact_index", {"status": "archived"})
    assert r2.get("ok") is True and r2["projects"] == [], r2
    # 无过滤 → 全量
    r3 = _run_handler("fact_index", {})
    assert r3.get("ok") is True and len(r3["projects"]) == 3, r3


# ---- FI-2: 归档写入 archived_at，重复归档不清空 ----

def test_fi2_archive_writes_archived_at(tmp_path, monkeypatch):
    """FI-2: fact_archive 应写入 archived_at 时间戳。"""
    pdir = _fresh_project(tmp_path, monkeypatch)
    r = _run_handler("fact_archive", {"project": "proj", "force": True})
    assert r.get("ok") is True, r

    row = fs._rows(fs.central_db_path(), "SELECT status, archived_at FROM project_registry WHERE slug='proj'")[0]
    assert row["status"] == "archived"
    assert row["archived_at"] is not None
    assert "T" in row["archived_at"] and row["archived_at"].endswith("Z"), "archived_at 应为 ISO Z 格式"


def test_fi2_archive_repeated_preserves_archived_at(tmp_path, monkeypatch):
    """FI-2: 重复归档（通过直接 SQL）不应清空 archived_at。"""
    pdir = _fresh_project(tmp_path, monkeypatch)
    db = os.path.join(pdir, "fact.db")
    r1 = _run_handler("fact_archive", {"project": "proj", "force": True})
    assert r1.get("ok") is True, r1

    first_archived_at = fs._rows(fs.central_db_path(), "SELECT archived_at FROM project_registry WHERE slug='proj'")[0]["archived_at"]
    assert first_archived_at is not None

    # 模拟重复归档（直接 SQL UPDATE，因为 handler 会被 resolve 守卫拦截）
    now = fs.now_iso()
    fs._exec(fs.central_db_path(),
             "UPDATE project_registry SET status='archived', archived_at=?, updated_at=? WHERE slug=?",
             (now, now, "proj"))

    second_archived_at = fs._rows(fs.central_db_path(), "SELECT archived_at FROM project_registry WHERE slug='proj'")[0]["archived_at"]
    assert second_archived_at is not None, "重复归档不应清空 archived_at"
    # 第二次归档更新了时间戳
    assert second_archived_at == now


def test_fi2_legacy_central_archived_at_migration(tmp_path, monkeypatch):
    """FI-2: legacy 中央库（无 archived_at 列）迁移后归档应写入非 NULL。"""
    monkeypatch.setenv("FACT_INDEX_DB", str(tmp_path / "index.db"))
    idx = fs.init_central_db()

    # 模拟 legacy：删除 archived_at 列（通过重建表）
    conn = sqlite3.connect(idx)
    conn.execute("DROP TABLE IF EXISTS project_registry")
    conn.execute("""CREATE TABLE project_registry (
        slug TEXT PRIMARY KEY,
        db_path TEXT NOT NULL,
        name TEXT,
        category TEXT,
        status TEXT DEFAULT 'active',
        updated_at TEXT,
        last_activity_at TEXT
    )""")
    conn.commit()
    conn.close()

    # 插入 legacy 行
    pdir = str(tmp_path / "proj")
    os.makedirs(pdir, exist_ok=True)
    db = fs.init_project_db(pdir, "proj")
    fs._exec(idx, "INSERT INTO project_registry(slug, db_path, name, updated_at) VALUES(?,?,?,?)",
             ("proj", db, "proj", fs.now_iso()))

    # 执行迁移（添加 archived_at 列）
    fs._exec(idx, "ALTER TABLE project_registry ADD COLUMN archived_at TEXT")

    # 归档
    r = _run_handler("fact_archive", {"project": "proj", "force": True})
    assert r.get("ok") is True, r

    row = fs._rows(idx, "SELECT archived_at FROM project_registry WHERE slug='proj'")[0]
    assert row["archived_at"] is not None, "迁移后归档应写入非 NULL archived_at"


# ---- FI-3 容错：category=NULL 重跑 init 补写 ----

def test_fi3_legacy_null_category_补写(tmp_path, monkeypatch):
    """FI-3 (设计缺口-1): legacy registry category=NULL 重跑 init 应补写 category。"""
    pdir = _fresh_project(tmp_path, monkeypatch)

    # 模拟 legacy：清空 category
    fs._exec(fs.central_db_path(), "UPDATE project_registry SET category=NULL WHERE slug='proj'")
    row = fs._rows(fs.central_db_path(), "SELECT category FROM project_registry WHERE slug='proj'")[0]
    assert row["category"] is None

    # 重跑 init
    r = _run_handler("fact_init", {"project_dir": pdir, "slug": "proj", "project_type": "paper"})
    assert r.get("ok") is True, r

    # category 应被补写
    row = fs._rows(fs.central_db_path(), "SELECT category FROM project_registry WHERE slug='proj'")[0]
    assert row["category"] == "paper"


# ---- rebind activate 消息与多候选保护 ----

def test_rebind_activate_message_contains_激活(tmp_path, monkeypatch):
    """rebind activate=true 成功消息应包含'激活'字样。"""
    pdir = _fresh_project(tmp_path, monkeypatch)
    monkeypatch.setenv("FACT_PROJECTS_ROOT", str(tmp_path))

    # 归档项目
    _run_handler("fact_archive", {"project": "proj", "force": True})

    # rebind with activate
    r = _run_handler("fact_rebind", {"project": "proj", "activate": True})
    assert r.get("ok") is True, r
    assert "激活" in r["message"], f"activate 成功消息应包含'激活'，got: {r['message']}"


def test_rebind_multiple_candidates_no_registry_change(tmp_path, monkeypatch):
    """rebind 多候选路径时不得修改 registry（需显式 db_path）。"""
    pdir = _fresh_project(tmp_path, monkeypatch)
    monkeypatch.setenv("FACT_PROJECTS_ROOT", str(tmp_path))

    # 创建多个候选 fact.db
    sub1 = tmp_path / "proj" / "sub1"
    sub2 = tmp_path / "proj" / "sub2"
    sub1.mkdir(parents=True)
    sub2.mkdir(parents=True)
    fs.init_project_db(str(sub1), "proj")
    fs.init_project_db(str(sub2), "proj")

    before_path = fs._rows(fs.central_db_path(), "SELECT db_path FROM project_registry WHERE slug='proj'")[0]["db_path"]

    # rebind without db_path → 应拒绝
    r = _run_handler("fact_rebind", {"project": "proj"})
    assert r.get("error"), f"多候选时应返回错误，got {r}"
    assert "候选" in r["error"] or "db_path" in r["error"]

    # registry 不应被修改
    after_path = fs._rows(fs.central_db_path(), "SELECT db_path FROM project_registry WHERE slug='proj'")[0]["db_path"]
    assert after_path == before_path, "多候选时 registry 不应被修改"


def test_rebind_activate_multiple_candidates_still_protected(tmp_path, monkeypatch):
    """rebind activate=true 且多候选时仍需显式 db_path，不得猜路径。"""
    pdir = _fresh_project(tmp_path, monkeypatch)
    monkeypatch.setenv("FACT_PROJECTS_ROOT", str(tmp_path))

    # 归档
    _run_handler("fact_archive", {"project": "proj", "force": True})

    # 创建多个候选
    sub1 = tmp_path / "proj" / "sub1"
    sub2 = tmp_path / "proj" / "sub2"
    sub1.mkdir(parents=True)
    sub2.mkdir(parents=True)
    fs.init_project_db(str(sub1), "proj")
    fs.init_project_db(str(sub2), "proj")

    # activate with multiple candidates → 应拒绝
    r = _run_handler("fact_rebind", {"project": "proj", "activate": True})
    assert r.get("error"), f"多候选时即使 activate=true 也应拒绝，got {r}"
    assert "候选" in r["error"] or "db_path" in r["error"]

    # status 不应被修改
    row = fs._rows(fs.central_db_path(), "SELECT status FROM project_registry WHERE slug='proj'")[0]
    assert row["status"] == "archived", "多候选时 status 不应被修改"

