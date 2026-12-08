"""批注复核子系统 HTTP 路由。

角色通过请求头 X-Role 传入：reviewer（受权审核人）/ agent（普通坐席）/
store（门店）。训练与预测输入接口单独保留用户真实输入，不接受批注节点。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header
from pydantic import BaseModel, Field

from app.annotation.service import service

router = APIRouter(prefix="/api/annotation", tags=["批注复核"])

REVIEWER = "reviewer"


def role_of(x_role: str | None) -> str:
    return (x_role or "reviewer").strip().lower()


class CreateBody(BaseModel):
    title: str
    source_text: str
    actor: str = "reviewer-1"


class MarkupBody(BaseModel):
    markup: str
    actor: str = "reviewer-1"
    rule: str = "v2"
    preview_key: str | None = None


class SaveBody(BaseModel):
    markup: str
    actor: str = "reviewer-1"
    expected_revision: int | None = None


class PublishBody(BaseModel):
    version_no: int
    actor: str = "reviewer-1"
    expected_revision: int | None = None


class WithdrawBody(BaseModel):
    version_no: int
    segment_texts: list[str] = Field(default_factory=list)
    actor: str = "reviewer-1"
    expected_revision: int | None = None


class DeliverBody(BaseModel):
    version_no: int
    store_id: str
    device_id: str | None = None
    markup: str
    rule: str = "v1"
    evidence: bool = False


class OfflineUseBody(BaseModel):
    version_no: int
    consultation_id: str
    seat_id: str
    store_id: str | None = None
    segment_index: int | None = None
    segment_text: str | None = None
    closed: bool = True


class TrainingBody(BaseModel):
    version_no: int
    seat_id: str


class ReplayBody(BaseModel):
    markup: str
    rule: str = "v1"
    actor: str = "reviewer-1"


class ReconnectBody(BaseModel):
    public_version: int | None = None
    return_fragments: list[str] = Field(default_factory=list)
    expected_revision: int | None = None
    actor: str = "reviewer-1"


class RealInputBody(BaseModel):
    """预测输入 / 训练样本：只接受用户真实输入原文，不接受批注节点。"""
    text: str
    source: str = "user_real_input"
    as_annotation: bool = False


@router.get("/checklist")
def checklist(x_role: str | None = Header(default=None)) -> dict[str, Any]:
    """批注结果回写复核清单。"""
    from app.annotation.storage import store as ann_store
    role = role_of(x_role)
    items = []
    for ann in ann_store.list_annotations():
        detail = service.detail(ann["id"], role)
        items.append({
            "id": ann["id"],
            "title": ann["title"],
            "status": ann["status"],
            "revision": ann["current_revision"],
            "published_version": ann["published_version"],
            "public_version": ann["public_version"],
            "version_count": len(detail["versions"]),
            "withdrawn": len(detail["withdrawn_segments"]),
            "deliveries": len(detail["deliveries"]),
            "pending_evidence_stores": [
                d["store_id"] for d in detail["deliveries"]
                if d["evidence_status"] != "evidence_received"],
        })
    return {"items": items, "total": len(items)}


@router.post("/annotations")
def create_annotation(body: CreateBody, x_role: str | None = Header(default=None)):
    role = role_of(x_role)
    if role != REVIEWER:
        from fastapi import HTTPException
        raise HTTPException(403, "仅审核人可以建立批注复核单")
    return service.create(body.title, body.source_text, body.actor)


@router.get("/annotations")
def list_annotations():
    from app.annotation.storage import store
    return {"items": store.list_annotations()}


@router.get("/annotations/{annotation_id}")
def get_annotation(annotation_id: int, x_role: str | None = Header(default=None)):
    return service.detail(annotation_id, role_of(x_role))


@router.post("/annotations/{annotation_id}/save")
def save_annotation(annotation_id: int, body: SaveBody,
                    x_role: str | None = Header(default=None)):
    return service.save(annotation_id, body.markup, body.actor, role_of(x_role),
                        body.expected_revision)


@router.post("/annotations/{annotation_id}/preview")
def preview_annotation(annotation_id: int, body: MarkupBody,
                       x_role: str | None = Header(default=None)):
    return service.preview(annotation_id, body.markup, body.actor, role_of(x_role),
                           body.rule, body.preview_key)


@router.post("/annotations/{annotation_id}/publish")
def publish_annotation(annotation_id: int, body: PublishBody,
                       x_role: str | None = Header(default=None)):
    return service.publish(annotation_id, body.version_no, body.actor,
                           role_of(x_role), body.expected_revision)


@router.post("/annotations/{annotation_id}/withdraw")
def withdraw_annotation(annotation_id: int, body: WithdrawBody,
                        x_role: str | None = Header(default=None)):
    return service.withdraw(annotation_id, body.version_no, body.segment_texts,
                            body.actor, role_of(x_role), body.expected_revision)


@router.post("/annotations/{annotation_id}/deliver")
def deliver_annotation(annotation_id: int, body: DeliverBody,
                       x_role: str | None = Header(default=None)):
    return service.deliver(annotation_id, body.model_dump(), role_of(x_role))


@router.post("/annotations/{annotation_id}/deliveries/{delivery_id}/evidence")
def evidence(annotation_id: int, delivery_id: int,
             x_role: str | None = Header(default=None)):
    return service.receive_evidence(annotation_id, delivery_id, "reviewer-1",
                                    role_of(x_role))


@router.post("/annotations/{annotation_id}/offline-uses")
def offline_use(annotation_id: int, body: OfflineUseBody):
    return service.offline_use(annotation_id, body.model_dump())


@router.post("/annotations/{annotation_id}/training-handover")
def training_handover(annotation_id: int, body: TrainingBody,
                      x_role: str | None = Header(default=None)):
    return service.training_handover(annotation_id, body.version_no, body.seat_id,
                                     role_of(x_role))


@router.post("/annotations/{annotation_id}/replay")
def replay(annotation_id: int, body: ReplayBody,
           x_role: str | None = Header(default=None)):
    return service.replay(annotation_id, body.markup, body.rule, body.actor,
                          role_of(x_role))


@router.post("/annotations/{annotation_id}/reconnect")
def reconnect(annotation_id: int, body: ReconnectBody,
              x_role: str | None = Header(default=None)):
    return service.reconnect_resolution(annotation_id, body.model_dump(), role_of(x_role))


@router.get("/annotations/{annotation_id}/reconnect-report")
def reconnect_report(annotation_id: int):
    return service.reconnect_report(annotation_id)


@router.post("/real-input")
def real_input(body: RealInputBody):
    """预测/训练入口：保存用户真实输入；拒绝把批注节点伪装成输入。"""
    if body.as_annotation:
        from fastapi import HTTPException
        raise HTTPException(422, "预测输入与训练样本只能使用用户真实输入，不能提交批注节点")
    if not body.text:
        from fastapi import HTTPException
        raise HTTPException(400, "真实输入不能为空")
    return {"ok": True, "stored_as": "raw_user_input", "length": len(body.text),
            "source": body.source}
