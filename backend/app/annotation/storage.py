"""批注复核子系统的持久层：独立 SQLite，与主工作台数据库互不影响。"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


class AnnotationStore:
    def __init__(self) -> None:
        path = Path(os.environ.get("ANNOTATION_DB", "runtime/annotation.sqlite3"))
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with closing(self.connect()) as db, db:
            self._init(db)

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextmanager
    def tx(self):
        """串行化写事务：BEGIN IMMEDIATE 保证签发/撤回并发时只认一份。"""
        db = self.connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        except Exception:
            db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    def _init(self, db: sqlite3.Connection) -> None:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS annotations (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                source_text TEXT NOT NULL,           -- 客服原文：永远按纯文本保存
                status TEXT NOT NULL DEFAULT 'draft', -- draft/published/withdrawn/conflict
                published_version INTEGER,
                public_version INTEGER,              -- 复联后指定继续公开的版本
                current_revision INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS annotation_versions (
                id INTEGER PRIMARY KEY,
                annotation_id INTEGER NOT NULL,
                version_no INTEGER NOT NULL,
                source_markup TEXT NOT NULL,         -- 批注有限排版源文
                ast TEXT NOT NULL,                   -- 解析后的节点树（JSON）
                plain_text TEXT NOT NULL,
                canonical TEXT NOT NULL,
                rule TEXT NOT NULL,
                origin TEXT NOT NULL,                -- saved（保存的原文/批注）/ preview（预览生成节点）
                preview_key TEXT,                    -- 预览节点的临时键，便于中断后区分
                previewed INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'draft', -- draft/published/withdrawn
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(annotation_id, version_no)
            );
            CREATE TABLE IF NOT EXISTS audit_events (
                id INTEGER PRIMARY KEY,
                annotation_id INTEGER NOT NULL,
                version_no INTEGER,
                actor TEXT NOT NULL,
                role TEXT NOT NULL,
                action TEXT NOT NULL,
                detail TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS stores (
                store_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                approved INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS devices (
                device_id TEXT PRIMARY KEY,
                store_id TEXT NOT NULL,
                name TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS deliveries (
                id INTEGER PRIMARY KEY,
                annotation_id INTEGER NOT NULL,
                version_no INTEGER NOT NULL,
                store_id TEXT NOT NULL,
                device_id TEXT,
                rule TEXT NOT NULL,
                markup TEXT NOT NULL,
                ast TEXT NOT NULL,
                evidence_status TEXT NOT NULL DEFAULT 'shown', -- shown/evidence_received
                offline_shown INTEGER NOT NULL DEFAULT 1,
                delivered_at TEXT NOT NULL,
                evidence_at TEXT
            );
            CREATE TABLE IF NOT EXISTS offline_uses (
                id INTEGER PRIMARY KEY,
                annotation_id INTEGER NOT NULL,
                version_no INTEGER NOT NULL,
                segment_index INTEGER,
                segment_text TEXT,
                consultation_id TEXT NOT NULL,
                seat_id TEXT NOT NULL,
                store_id TEXT,
                closed INTEGER NOT NULL DEFAULT 1,
                used_at TEXT NOT NULL,
                flagged INTEGER NOT NULL DEFAULT 0  -- 复联回查标记
            );
            CREATE TABLE IF NOT EXISTS training_handovers (
                id INTEGER PRIMARY KEY,
                annotation_id INTEGER NOT NULL,
                version_no INTEGER NOT NULL,
                seat_id TEXT NOT NULL,
                handed_at TEXT NOT NULL,
                rule TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS withdrawn_segments (
                id INTEGER PRIMARY KEY,
                annotation_id INTEGER NOT NULL,
                version_no INTEGER NOT NULL,
                segment_text TEXT NOT NULL,
                actor TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        existing = {r[0] for r in db.execute("SELECT store_id FROM stores").fetchall()}
        for sid, name in [("store-a", "甲门店"), ("store-b", "乙门店")]:
            if sid not in existing:
                db.execute(
                    "INSERT INTO stores(store_id, name, approved) VALUES(?,?,1)", (sid, name))
        existing_dev = {r[0] for r in db.execute("SELECT device_id FROM devices").fetchall()}
        for did, sid, name in [
            ("dev-a1", "store-a", "甲门店离线设备 1"),
            ("dev-b1", "store-b", "乙门店离线设备 1"),
            ("seat-t1", "central", "离线培训席设备"),
        ]:
            if did not in existing_dev:
                db.execute(
                    "INSERT INTO devices(device_id, store_id, name) VALUES(?,?,?)",
                    (did, sid, name))

    # ---------------- 通用 JSON 辅助 ----------------
    @staticmethod
    def _row(r: sqlite3.Row | None) -> dict[str, Any] | None:
        if r is None:
            return None
        d = dict(r)
        for key in ("ast",):
            if key in d and isinstance(d[key], str):
                d[key] = json.loads(d[key])
        return d

    def event(
        self, db: sqlite3.Connection, annotation_id: int, actor: str, role: str,
        action: str, detail: dict[str, Any] | str, version_no: int | None = None,
    ) -> None:
        db.execute(
            "INSERT INTO audit_events(annotation_id, version_no, actor, role, action, detail,"
            " created_at) VALUES(?,?,?,?,?,?,?)",
            (annotation_id, version_no, actor, role, action,
             detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False), _now()),
        )

    def list_events(self, annotation_id: int) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT * FROM audit_events WHERE annotation_id=? ORDER BY id", (annotation_id,)
            ).fetchall()
            return [dict(r) for r in rows]

    # ---------------- 批注 ----------------
    def create_annotation(self, title: str, source_text: str, actor: str) -> dict[str, Any]:
        with self.tx() as db:
            cur = db.execute(
                "INSERT INTO annotations(title, source_text, status, current_revision,"
                " created_at, updated_at) VALUES(?,?, 'draft', 0, ?, ?)",
                (title, source_text, _now(), _now()))
            annotation_id = cur.lastrowid
            self.event(db, annotation_id, actor, "reviewer", "create",
                       {"title": title, "source_length": len(source_text)})
            return self._row(db.execute(
                "SELECT * FROM annotations WHERE id=?", (annotation_id,)).fetchone())  # type: ignore[arg-type]

    def get_annotation(self, annotation_id: int) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            return self._row(db.execute(
                "SELECT * FROM annotations WHERE id=?", (annotation_id,)).fetchone())

    def list_annotations(self) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM annotations ORDER BY id DESC").fetchall()]

    def touch(self, db: sqlite3.Connection, annotation_id: int) -> None:
        db.execute("UPDATE annotations SET updated_at=? WHERE id=?", (_now(), annotation_id))

    # ---------------- 版本 ----------------
    def add_version(
        self, db: sqlite3.Connection, annotation_id: int, source_markup: str,
        parsed: dict[str, Any], actor: str, origin: str, preview_key: str | None,
        previewed: bool,
    ) -> int:
        row = db.execute(
            "SELECT COALESCE(MAX(version_no),0) AS m FROM annotation_versions"
            " WHERE annotation_id=?", (annotation_id,)).fetchone()
        version_no = row["m"] + 1
        db.execute(
            "INSERT INTO annotation_versions(annotation_id, version_no, source_markup, ast,"
            " plain_text, canonical, rule, origin, preview_key, previewed, status, created_by,"
            " created_at) VALUES(?,?,?,?,?,?,?,?,?,?, 'draft', ?, ?)",
            (annotation_id, version_no, source_markup,
             json.dumps(parsed["ast"], ensure_ascii=False), parsed["text"],
             parsed["canonical"], parsed["rule"], origin, preview_key,
             1 if previewed else 0, actor, _now()))
        db.execute(
            "UPDATE annotations SET current_revision=?, updated_at=? WHERE id=?",
            (version_no, _now(), annotation_id))
        return version_no

    def get_version(self, annotation_id: int, version_no: int) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            return self._row(db.execute(
                "SELECT * FROM annotation_versions WHERE annotation_id=? AND version_no=?",
                (annotation_id, version_no)).fetchone())

    def list_versions(self, annotation_id: int) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT id, annotation_id, version_no, source_markup, ast, plain_text,"
                " canonical, rule, origin, preview_key, previewed, status, created_by, created_at"
                " FROM annotation_versions WHERE annotation_id=? ORDER BY version_no",
                (annotation_id,)).fetchall()
            return [self._row(r) for r in rows]  # type: ignore[list-item]

    # ---------------- 交付/离线/培训 ----------------
    def add_delivery(self, db: sqlite3.Connection, **kw: Any) -> int:
        cur = db.execute(
            "INSERT INTO deliveries(annotation_id, version_no, store_id, device_id, rule, markup,"
            " ast, evidence_status, offline_shown, delivered_at, evidence_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (kw["annotation_id"], kw["version_no"], kw["store_id"], kw.get("device_id"),
             kw["rule"], kw["markup"], json.dumps(kw["ast"], ensure_ascii=False),
             kw.get("evidence_status", "shown"), 1, _now(),
             _now() if kw.get("evidence_status") == "evidence_received" else None))
        return cur.lastrowid

    def list_deliveries(self, annotation_id: int) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT * FROM deliveries WHERE annotation_id=? ORDER BY id",
                (annotation_id,)).fetchall()
            return [self._row(r) for r in rows]  # type: ignore[list-item]

    def add_offline_use(self, **kw: Any) -> int:
        with self.tx() as db:
            cur = db.execute(
                "INSERT INTO offline_uses(annotation_id, version_no, segment_index, segment_text,"
                " consultation_id, seat_id, store_id, closed, used_at, flagged)"
                " VALUES(?,?,?,?,?,?,?,?,?,0)",
                (kw["annotation_id"], kw["version_no"], kw.get("segment_index"),
                 kw.get("segment_text"), kw["consultation_id"], kw["seat_id"],
                 kw.get("store_id"), 1 if kw.get("closed", True) else 0, _now()))
            return cur.lastrowid

    def list_offline_uses(self, annotation_id: int) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM offline_uses WHERE annotation_id=? ORDER BY id",
                (annotation_id,)).fetchall()]

    def flag_offline_uses(self, db: sqlite3.Connection, annotation_id: int,
                          segment_texts: list[str]) -> int:
        count = 0
        for r in db.execute(
            "SELECT * FROM offline_uses WHERE annotation_id=? AND flagged=0",
            (annotation_id,)).fetchall():
            if r["segment_text"] in segment_texts or r["closed"] == 1:
                db.execute("UPDATE offline_uses SET flagged=1 WHERE id=?", (r["id"],))
                count += 1
        return count

    def add_training_handover(self, db: sqlite3.Connection, annotation_id: int,
                              version_no: int, seat_id: str, rule: str) -> None:
        db.execute(
            "INSERT INTO training_handovers(annotation_id, version_no, seat_id, handed_at, rule)"
            " VALUES(?,?,?,?,?)", (annotation_id, version_no, seat_id, _now(), rule))

    def list_training_handovers(self, annotation_id: int) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM training_handovers WHERE annotation_id=? ORDER BY id",
                (annotation_id,)).fetchall()]

    def stores(self) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            return [dict(r) for r in db.execute("SELECT * FROM stores ORDER BY store_id")]


store = AnnotationStore()
