"""避难场所状态协议与名额核验路由。

管理员切换协议时走这里：先迁移，再看逐场所核验结论，必要时回原记录补核。
名额核验联的入场核验也在这里独立提供，不依赖动作用户界面。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.protocols.shelter_status import CURRENT_PROTOCOL, LEGACY_PROTOCOL
from app.schemas import ReverifyPayload
from app.services.shelter_admission import (
    admit_family,
    migrate_all,
    release_occupancy,
    reverify_shelter,
    shelter_ledger,
)
from app.store import store

router = APIRouter(prefix="/api/shelter-protocol", tags=["避难场所状态协议"])


@router.get("/status")
def protocol_status() -> dict:
    """当前协议版本和逐场所的换码/核验概况。"""
    rows = store.rows("shelter")
    return {
        "current": CURRENT_PROTOCOL,
        "legacy": LEGACY_PROTOCOL,
        "shelters": len(rows),
        "migrated": sum(1 for row in rows if row.get("status_protocol") == CURRENT_PROTOCOL),
        "verified": sum(1 for row in rows if row.get("协议核验状态") == "已核验"),
        "unverified": sum(1 for row in rows if row.get("协议核验状态") != "已核验"),
        "items": [
            {
                "id": row.get("id"),
                "场所名称": row.get("场所名称"),
                "场所状态": row.get("场所状态"),
                "status": row.get("status"),
                "status_code": row.get("status_code"),
                "协议核验状态": row.get("协议核验状态"),
            }
            for row in rows
        ],
    }


@router.post("/migrate")
def migrate() -> dict:
    """把全部场所迁到新协议。重复调用幂等：同一份原文不会重复记。"""
    return migrate_all()


@router.get("/ledger/{shelter_id}")
def read_ledger(shelter_id: int) -> dict:
    """单个场所的核对账：状态结论、原文依据、床位和有效入住家庭。"""
    result = shelter_ledger(shelter_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("message"))
    return result


@router.post("/reverify/{shelter_id}")
def reverify(shelter_id: int, payload: ReverifyPayload) -> dict:
    """回原记录补核：写明依据后再换码，未核验期间该场所不能确认新空床。"""
    result = reverify_shelter(
        shelter_id,
        status=payload.status,
        basis=payload.basis,
        operator=payload.operator,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("message"))
    return result


@router.post("/admit")
def admit(payload: dict) -> dict:
    """名额核验联入场核验：给新家庭确认空床并更新已安置人数。"""
    result = admit_family(
        shelter_id=int(payload.get("shelter_id", 0)),
        family_name=str(payload.get("family_name", "")),
        people=int(payload.get("people", 0)),
        operator=str(payload.get("operator", "")),
        source=str(payload.get("source", "")),
    )
    if result.get("ok") or result.get("需要补核"):
        # 未核验是业务结论，不是请求错误：前端要拿到依据和补核提示。
        return result
    raise HTTPException(status_code=400, detail=result.get("message"))


@router.post("/release/{shelter_id}")
def release(shelter_id: int, payload: dict) -> dict:
    """关场前腾退：排空非家庭占用，或办理指定家庭转出。"""
    result = release_occupancy(
        shelter_id,
        operator=str(payload.get("operator", "")),
        basis=str(payload.get("basis", "")),
        family_id=int(payload["family_id"]) if payload.get("family_id") is not None else None,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("message"))
    return result
