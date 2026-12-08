"""批注复核领域服务：保存/预览/签发/撤回/离线交付/复联处置的业务规则。"""
from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException

from app.annotation.markup import (
    CURRENT_RULE,
    RULE_V1,
    RULE_V2,
    inline_text,
    parse_markup,
    render_canonical,
    render_plain_text,
)
from app.annotation.storage import store


class AnnotationService:
    # ---------------- 校验辅助 ----------------
    @staticmethod
    def _check_revision(db, annotation_id: int, expected: int | None) -> dict[str, Any]:
        row = db.execute(
            "SELECT * FROM annotations WHERE id=?", (annotation_id,)).fetchone()
        if row is None:
            raise HTTPException(404, f"批注 {annotation_id} 不存在")
        annotation = dict(row)
        if expected is not None and expected != annotation["current_revision"]:
            # 两台设备/两笔操作无法在同一笔保存中完成：后到者必须基于新版本重做。
            raise HTTPException(
                409,
                f"版本冲突：客户端基于修订 {expected}，服务端已是修订 "
                f"{annotation['current_revision']}，请重新打开后再提交",
            )
        return annotation

    @staticmethod
    def _version(db, annotation_id: int, version_no: int) -> dict[str, Any]:
        row = db.execute(
            "SELECT * FROM annotation_versions WHERE annotation_id=? AND version_no=?",
            (annotation_id, version_no)).fetchone()
        if row is None:
            raise HTTPException(404, f"版本 {version_no} 不存在")
        d = dict(row)
        d["ast"] = json.loads(d["ast"])
        return d

    @staticmethod
    def _store_allowed(db, store_id: str) -> None:
        row = db.execute(
            "SELECT * FROM stores WHERE store_id=? AND approved=1", (store_id,)).fetchone()
        if row is None:
            raise HTTPException(403, f"门店 {store_id} 不是独立获准门店，不能交付批注排版")

    # ---------------- 批注与原文 ----------------
    def create(self, title: str, source_text: str, actor: str) -> dict[str, Any]:
        if not title.strip() or not source_text.strip():
            raise HTTPException(400, "标题与客服原文均不能为空")
        return store.create_annotation(title.strip(), source_text, actor)

    def detail(self, annotation_id: int, role: str) -> dict[str, Any]:
        annotation = store.get_annotation(annotation_id)
        if annotation is None:
            raise HTTPException(404, "批注不存在")
        versions = store.list_versions(annotation_id)
        withdrawn = self._withdrawn(annotation_id)
        for v in versions:
            v["withdrawn_segments"] = [
                w["segment_text"] for w in withdrawn if w["version_no"] == v["version_no"]]
        deliveries = store.list_deliveries(annotation_id)
        data = {
            "annotation": annotation,
            "versions": versions,
            "deliveries": deliveries,
            "offline_uses": store.list_offline_uses(annotation_id),
            "training_handovers": store.list_training_handovers(annotation_id),
            "withdrawn_segments": withdrawn,
            "events": store.list_events(annotation_id),
            "stores": store.stores(),
        }
        if role == "agent":
            # 普通坐席只能看到仍批准的文字：整版撤回的不可见；
            # 部分撤回的版本保留其余段落，被撤段落从 AST 与文本中剔除。
            visible = []
            for v in versions:
                if v["status"] != "published":
                    continue
                removed = set(v["withdrawn_segments"])
                if not removed:
                    visible.append(v)
                    continue
                kept_ast = [
                    node for node in v["ast"]
                    if not (node["type"] == "paragraph"
                            and inline_text(node["children"]) in removed)
                ]
                if not any(n["type"] == "paragraph" for n in kept_ast):
                    continue  # 可见段落已全部撤回
                visible.append({
                    **v,
                    "ast": kept_ast,
                    "plain_text": render_plain_text(kept_ast),
                    "canonical": render_canonical(kept_ast),
                    "source_markup": render_canonical(kept_ast),
                    "filtered_withdrawn": True,
                })
            data["versions"] = visible
            data["deliveries"] = []
            data["events"] = [e for e in data["events"] if e["action"] in ("publish",)]
        return data

    def _withdrawn(self, annotation_id: int) -> list[dict[str, Any]]:
        from contextlib import closing
        with closing(store.connect()) as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM withdrawn_segments WHERE annotation_id=? ORDER BY id",
                (annotation_id,)).fetchall()]

    # ---------------- 保存与预览 ----------------
    def save(self, annotation_id: int, markup: str, actor: str, role: str,
             expected_revision: int | None) -> dict[str, Any]:
        if role != "reviewer":
            raise HTTPException(403, "仅受权审核人可以保存批注")
        parsed = parse_markup(markup, CURRENT_RULE).to_dict()
        if not parsed["ok"]:
            raise HTTPException(422, {"message": "有限排版未通过新规则校验",
                                      "parse": parsed})
        with store.tx() as db:
            self._check_revision(db, annotation_id, expected_revision)
            version_no = store.add_version(
                db, annotation_id, markup, parsed, actor,
                origin="saved", preview_key=None, previewed=False)
            store.event(db, annotation_id, actor, role, "save",
                        {"version_no": version_no, "rule": CURRENT_RULE,
                         "origin": "saved"}, version_no)
            return {"version_no": version_no, "parse": parsed, "origin": "saved"}

    def preview(self, annotation_id: int, markup: str, actor: str, role: str,
                rule: str, preview_key: str | None) -> dict[str, Any]:
        if role != "reviewer":
            raise HTTPException(403, "仅受权审核人可以预览批注")
        parsed = parse_markup(markup, rule).to_dict()
        # 预览节点单独持久化：中断恢复后能与「保存的原文/批注」明确区分。
        with store.tx() as db:
            self._check_revision(db, annotation_id, None)
            version_no = store.add_version(
                db, annotation_id, markup, parsed, actor,
                origin="preview", preview_key=preview_key or f"pv-{actor}",
                previewed=True)
            store.event(db, annotation_id, actor, role, "preview",
                        {"version_no": version_no, "rule": rule,
                         "preview_key": preview_key, "errors": parsed["errors"]},
                        version_no)
        return {"version_no": version_no, "parse": parsed, "origin": "preview"}

    # ---------------- 签发与撤回（并发只认一份有效签发） ----------------
    def publish(self, annotation_id: int, version_no: int, actor: str, role: str,
                expected_revision: int | None) -> dict[str, Any]:
        if role != "reviewer":
            raise HTTPException(403, "仅受权审核人可以签发批注")
        with store.tx() as db:
            annotation = self._check_revision(db, annotation_id, expected_revision)
            version = self._version(db, annotation_id, version_no)
            if version["status"] == "withdrawn":
                raise HTTPException(409, "该版本（或其段落）已被撤回，不能再签发")
            if annotation["status"] == "withdrawn":
                raise HTTPException(409, "批注已被撤回，须先复核新版本后再签发")
            db.execute(
                "UPDATE annotation_versions SET status='draft' WHERE annotation_id=?"
                " AND status='published'", (annotation_id,))
            db.execute(
                "UPDATE annotation_versions SET status='published' WHERE annotation_id=?"
                " AND version_no=?", (annotation_id, version_no))
            db.execute(
                "UPDATE annotations SET status='published', published_version=?,"
                " current_revision=current_revision+1, updated_at=? WHERE id=?",
                (version_no, _now_str(), annotation_id))
            store.event(db, annotation_id, actor, role, "publish",
                        {"version_no": version_no, "rule": version["rule"]}, version_no)
            return {"ok": True, "published_version": version_no}

    def withdraw(self, annotation_id: int, version_no: int, segment_texts: list[str],
                 actor: str, role: str, expected_revision: int | None) -> dict[str, Any]:
        if role != "reviewer":
            raise HTTPException(403, "仅受权审核人可以撤回批注")
        with store.tx() as db:
            self._check_revision(db, annotation_id, expected_revision)
            version = self._version(db, annotation_id, version_no)
            available = {p for p in _paragraph_texts(version["ast"])}
            unknown = [s for s in segment_texts if s not in available]
            if unknown:
                raise HTTPException(400, f"待撤回段落不存在：{unknown}")
            for text in segment_texts:
                db.execute(
                    "INSERT INTO withdrawn_segments(annotation_id, version_no, segment_text,"
                    " actor, created_at) VALUES(?,?,?,?,?)",
                    (annotation_id, version_no, text, actor, _now_str()))
            all_segments = available
            full = not (all_segments - set(segment_texts))
            new_status = "withdrawn" if full else "published"
            db.execute(
                "UPDATE annotation_versions SET status=? WHERE annotation_id=? AND version_no=?",
                ("withdrawn" if full else "published", annotation_id, version_no))
            db.execute(
                "UPDATE annotations SET status=?, current_revision=current_revision+1,"
                " updated_at=? WHERE id=?",
                (new_status, _now_str(), annotation_id))
            flagged = store.flag_offline_uses(db, annotation_id, segment_texts)
            store.event(db, annotation_id, actor, role, "withdraw",
                        {"version_no": version_no, "segments": segment_texts,
                         "full": full, "flagged_offline_uses": flagged}, version_no)
            return {"ok": True, "status": new_status,
                    "flagged_offline_uses": flagged}

    # ---------------- 门店离线交付（两家独立获准门店各自排版） ----------------
    def deliver(self, annotation_id: int, body: dict[str, Any], role: str) -> dict[str, Any]:
        if role == "agent":
            raise HTTPException(403, "普通坐席不能登记门店离线交付")
        store_id = body["store_id"]
        rule = body.get("rule", RULE_V1)  # 离线交付发生在规则收紧前，默认按旧规则重演
        parsed = parse_markup(body["markup"], rule).to_dict()
        with store.tx() as db:
            self._check_revision(db, annotation_id, None)
            self._store_allowed(db, store_id)
            delivery_id = store.add_delivery(
                db, annotation_id=annotation_id, version_no=body["version_no"],
                store_id=store_id, device_id=body.get("device_id"), rule=rule,
                markup=body["markup"], ast=parsed["ast"],
                evidence_status="evidence_received" if body.get("evidence") else "shown")
            store.event(db, annotation_id, store_id, "store", "deliver",
                        {"delivery_id": delivery_id, "rule": rule,
                         "evidence": bool(body.get("evidence")),
                         "errors": parsed["errors"]}, body["version_no"])
        return {"delivery_id": delivery_id, "parse": parsed}

    def receive_evidence(self, annotation_id: int, delivery_id: int,
                         actor: str, role: str) -> dict[str, Any]:
        if role != "reviewer":
            raise HTTPException(403, "仅中心审核人可以登记交付凭据")
        with store.tx() as db:
            row = db.execute("SELECT * FROM deliveries WHERE id=? AND annotation_id=?",
                             (delivery_id, annotation_id)).fetchone()
            if row is None:
                raise HTTPException(404, "交付记录不存在")
            db.execute(
                "UPDATE deliveries SET evidence_status='evidence_received', evidence_at=?"
                " WHERE id=?", (_now_str(), delivery_id))
            store.event(db, annotation_id, actor, role, "evidence",
                        {"delivery_id": delivery_id, "store_id": row["store_id"]},
                        row["version_no"])
        return {"ok": True}

    def offline_use(self, annotation_id: int, body: dict[str, Any]) -> dict[str, Any]:
        use_id = store.add_offline_use(
            annotation_id=annotation_id, version_no=body["version_no"],
            segment_index=body.get("segment_index"), segment_text=body.get("segment_text"),
            consultation_id=body["consultation_id"], seat_id=body["seat_id"],
            store_id=body.get("store_id"), closed=body.get("closed", True))
        return {"ok": True, "offline_use_id": use_id}

    def training_handover(self, annotation_id: int, version_no: int, seat_id: str,
                          role: str) -> dict[str, Any]:
        if role != "reviewer":
            raise HTTPException(403, "仅审核人可以登记离线培训席移交")
        with store.tx() as db:
            self._version(db, annotation_id, version_no)
            store.add_training_handover(db, annotation_id, version_no, seat_id, CURRENT_RULE)
            store.event(db, annotation_id, seat_id, "trainer", "training_handover",
                        {"version_no": version_no}, version_no)
        return {"ok": True}

    # ---------------- 旧规则重演：不生成批注节点、不改训练原文 ----------------
    def replay(self, annotation_id: int, markup: str, rule: str, actor: str,
               role: str) -> dict[str, Any]:
        if role != "reviewer":
            raise HTTPException(403, "仅受权审核人可以重演历史规则")
        if rule not in (RULE_V1, RULE_V2):
            raise HTTPException(400, "rule 仅支持 v1 / v2")
        parsed = parse_markup(markup, rule).to_dict()
        # 只解析与留痕，不写入 annotation_versions：训练原文不会被改成批注节点。
        with store.tx() as db:
            self._check_revision(db, annotation_id, None)
            store.event(db, annotation_id, actor, role, "replay",
                        {"rule": rule, "markup_length": len(markup),
                         "errors": parsed["errors"]})
        return {"parse": parsed, "persisted_as_annotation": False}

    # ---------------- 复联处置 ----------------
    def reconnect_resolution(self, annotation_id: int, body: dict[str, Any],
                             role: str) -> dict[str, Any]:
        if role != "reviewer":
            raise HTTPException(403, "仅审核人可以作出复联处置")
        with store.tx() as db:
            annotation = self._check_revision(db, annotation_id, body.get("expected_revision"))
            if body.get("public_version"):
                version = self._version(db, annotation_id, body["public_version"])
                if version["status"] == "withdrawn":
                    raise HTTPException(409, "已撤回版本不能作为公开稿")
                db.execute("UPDATE annotations SET public_version=?, status='published',"
                           " current_revision=current_revision+1, updated_at=? WHERE id=?",
                           (body["public_version"], _now_str(), annotation_id))
                store.event(db, annotation_id, body.get("actor", role), role,
                            "choose_public",
                            {"version_no": body["public_version"]}, body["public_version"])
            for fragment in body.get("return_fragments", []):
                db.execute(
                    "UPDATE annotations SET status='conflict',"
                    " current_revision=current_revision+1, updated_at=? WHERE id=?",
                    (_now_str(), annotation_id))
                store.event(db, annotation_id, body.get("actor", role), role,
                            "return_fragment", {"fragment": fragment})
        return {"ok": True, "annotation": store.get_annotation(annotation_id)}

    def reconnect_report(self, annotation_id: int) -> dict[str, Any]:
        """复联回查：哪些实际办结咨询展示过被撤段落，交给谁联系客户。"""
        detail = self.detail(annotation_id, "reviewer")
        withdrawn_texts = {w["segment_text"] for w in detail["withdrawn_segments"]}
        hits = []
        for use in detail["offline_uses"]:
            if use["segment_text"] in withdrawn_texts or use["flagged"]:
                hits.append({
                    "consultation_id": use["consultation_id"],
                    "seat_id": use["seat_id"],
                    "store_id": use["store_id"],
                    "segment_text": use["segment_text"],
                    "closed": bool(use["closed"]),
                    "owner": f"{use['store_id'] or '中心'} 复核专员",
                    "action": "联系客户说明该段已撤回并回查结论",
                })
        evidence = {d["store_id"]: d["evidence_status"] for d in detail["deliveries"]}
        return {
            "annotation_id": annotation_id,
            "consultations_to_review": hits,
            "delivery_evidence": evidence,
            "stores_without_evidence": [
                d["store_id"] for d in detail["deliveries"]
                if d["evidence_status"] != "evidence_received"],
            "public_version": detail["annotation"]["public_version"],
            "status": detail["annotation"]["status"],
        }


def _paragraph_texts(ast: list[dict[str, Any]]) -> list[str]:
    from app.annotation.markup import inline_text
    return [inline_text(n["children"]) for n in ast if n["type"] == "paragraph"]


def _now_str() -> str:
    import time
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


service = AnnotationService()
