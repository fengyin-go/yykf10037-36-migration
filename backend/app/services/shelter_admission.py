"""避难场所状态协议迁移与名额核验。

状态记录迁移和名额核验放一起，因为核验必须看到"换码后是否可信"：

1. 迁移：把一个场所的主记录和它名下的历史状态记录汇总成一条结论，
   重复记录只记一次，识别不了/相互矛盾的保留原文不换码；
2. 名额：容量减去已入住家庭和已占用床位才是实际空床，未核验的场所不放行。
"""
from __future__ import annotations

from typing import Any

from app.protocols.shelter_status import (
    CURRENT_PROTOCOL,
    LEGACY_PROTOCOL,
    MIGRATION_SOURCE,
    MIGRATION_VERSION,
    SHELTER_LEGACY_FIELD,
    SHELTER_STATUS_TO_CODE,
    VERIFIED,
    apply_protocol,
    build_basis,
    summarize_records,
)
from app.store import store

# 只有「已启用」的场所能对新家庭确认空床；草稿/待准备/关闭都不放行。
OCCUPIABLE_STATUSES = {"已启用"}
# 入驻记录的协议状态：只有这些算占用床位。
ACTIVE_STAY_STATUSES = {"已入住"}


def _families() -> list[dict[str, Any]]:
    return store.rows("shelter_family")


def _occupancy() -> list[dict[str, Any]]:
    return store.rows("shelter_occupancy")


def status_records(shelter: dict[str, Any]) -> list[dict[str, Any]]:
    """一个场所名下参与迁移的全部状态记录（主记录排第一）。"""
    records = [shelter]
    records.extend(
        record for record in store.rows("shelter_status_record")
        if record.get("shelter_id") == shelter.get("id")
    )
    return records


def families_in_shelter(shelter_id: int) -> list[dict[str, Any]]:
    """该场所下仍算有效入住的家庭（撤离/取消的不占床位）。"""
    return [
        family for family in _families()
        if family.get("shelter_id") == shelter_id
        and family.get("入住状态") in ACTIVE_STAY_STATUSES
    ]


def active_occupancy(shelter_id: int) -> list[dict[str, Any]]:
    """该场所下仍算占用的非家庭床位（救援队轮休、志愿者铺位等）。"""
    return [
        item for item in _occupancy()
        if item.get("shelter_id") == shelter_id and item.get("占用状态") == "已占用"
    ]


def occupancy_people(item: dict[str, Any]) -> int:
    try:
        return max(0, int(item.get("占用床位数", 0) or 0))
    except (TypeError, ValueError):
        return 0


def family_people(family: dict[str, Any]) -> int:
    try:
        count = int(family.get("人数", 0))
    except (TypeError, ValueError):
        count = 0
    return max(0, count)


def shelter_beds(shelter: dict[str, Any]) -> dict[str, Any]:
    """场所床位账：容量 - 已入住家庭 - 已占用床位 = 实际空床。"""
    shelter_id = int(shelter.get("id", 0))
    try:
        capacity = int(shelter.get("容纳人数", 0) or 0)
    except (TypeError, ValueError):
        capacity = 0
    families = families_in_shelter(shelter_id)
    family_people_total = sum(family_people(family) for family in families)
    occupancy = active_occupancy(shelter_id)
    occupied_people = sum(occupancy_people(item) for item in occupancy)
    used = family_people_total + occupied_people
    return {
        "容纳人数": capacity,
        "已入住家庭数": len(families),
        "已入住人数": family_people_total,
        "已占用床位数": occupied_people,
        "已用床位": used,
        "实际空床": max(0, capacity - used),
        "超员": used > capacity,
    }


def supersede_records(shelter_id: int, *, basis: str) -> int:
    """把旧结论标为被取代：原文保留进依据，但不再参与状态判定。

    用于两类场景：人工补核，以及旧页面在当前记录上执行了状态动作。
    补核之后新到的状态记录仍会重新触发矛盾，不会被静默吞掉。
    """
    count = 0
    for record in store.rows("shelter_status_record"):
        if record.get("shelter_id") == shelter_id and not record.get("已取代"):
            record["已取代"] = basis
            count += 1
    return count


def migrate_shelter(shelter: dict[str, Any]) -> dict[str, Any]:
    """迁移一个场所：汇总全部状态记录，重复只记一次，结论写回主记录。"""
    summary = summarize_records(status_records(shelter))
    basis = build_basis(summary)
    outcome = apply_protocol(shelter, summary, basis=basis)
    return {
        "id": shelter.get("id"),
        "场所名称": shelter.get("场所名称"),
        "changed": outcome["changed"],
        "verified": outcome["verified"],
        "status": summary["status"],
        "verification": summary["verification"],
        "status_code": shelter.get("status_code"),
        "duplicate_records_skipped": summary["skipped"],
        "unresolved": summary["unresolved"],
        "conflicts": summary["conflicts"],
        "basis": basis,
    }


def migrate_all() -> dict[str, Any]:
    """迁移全部场所。重复执行同一份数据时 changed=0（幂等）。"""
    results = [migrate_shelter(shelter) for shelter in store.rows("shelter")]
    return {
        "protocol": CURRENT_PROTOCOL,
        "legacy_protocol": LEGACY_PROTOCOL,
        "migration": MIGRATION_SOURCE,
        "version": MIGRATION_VERSION,
        "shelters": len(results),
        "changed": sum(1 for item in results if item["changed"]),
        "verified": sum(1 for item in results if item["verified"]),
        "unverified": sum(1 for item in results if not item["verified"]),
        "duplicates_skipped": sum(item["duplicate_records_skipped"] for item in results),
        "results": results,
    }


def reverify_shelter(
    shelter_id: int,
    *,
    status: str,
    basis: str,
    operator: str,
) -> dict[str, Any]:
    """人工回原记录补核：把核验后的中文状态写回，再重新换码。

    补核不是"随便改状态"：必须指明依据，原文写入后仍走同一套迁移，
    这样 state 和「场所状态」保持一致，后续迁移不会再报矛盾。
    """
    shelter = store.find("shelter", shelter_id)
    if shelter is None:
        return {"ok": False, "message": f"场所 {shelter_id} 不存在或已归档"}
    if not str(operator or "").strip():
        return {"ok": False, "message": "补核必须记录操作人"}
    # 补核只接受协议词表里的原值；旧别名（如"筹备中"）不借补核洗成新状态。
    normalized = str(status or "").strip()
    if normalized not in SHELTER_STATUS_TO_CODE:
        return {"ok": False, "message": f"状态「{status}」不在协议词表内，仍需保留原文"}
    if not str(basis or "").strip():
        return {"ok": False, "message": "补核必须填写依据，便于回原记录核对"}

    shelter["status"] = normalized
    shelter[SHELTER_LEGACY_FIELD] = normalized
    shelter.pop("已取代", None)
    # 人工补核结论优先于此前各版本记录：历史记录标为"已取代"后仍保留在
    # 依据里，但不再参与状态判定；补核之后新到的记录仍会重新触发矛盾。
    supersede_records(shelter_id, basis=f"{operator} 补核取代：{basis}")
    store.rows("shelter_status_record").append({
        "id": max((int(item.get("id", 0)) for item in store.rows("shelter_status_record")), default=0) + 1,
        "shelter_id": shelter_id,
        "status": normalized,
        SHELTER_LEGACY_FIELD: normalized,
        "来源记录": f"{operator} 补核",
        "recorded_at": "2026-12-01",
        "已取代": f"{operator} 补核结论（依据：{basis}）",
        "备注说明": "名额核验联回原记录补核后的结论",
    })
    summary = summarize_records(status_records(shelter))
    basis_text = build_basis(summary)
    apply_protocol(shelter, summary, basis=basis_text)
    return {
        "ok": True,
        "message": f"场所 {shelter_id} 已按依据补核为「{normalized}」",
        "entry": shelter,
        "verification": summary["verification"],
        "床位": shelter_beds(shelter),
    }


def is_verified(shelter: dict[str, Any]) -> bool:
    return shelter.get("协议核验状态") == VERIFIED and shelter.get("status_code") is not None


def operational_status(shelter: dict[str, Any]) -> str | None:
    """可接待状态；未核验/矛盾/协议不支持的返回 None，调用方不得放行。"""
    if not is_verified(shelter):
        return None
    summary = summarize_records([shelter])
    if summary["verification"] != VERIFIED:
        return None
    return summary["status"]


def release_occupancy(
    shelter_id: int,
    *,
    operator: str,
    basis: str,
    family_id: int | None = None,
) -> dict[str, Any]:
    """关场前腾退：默认排空非家庭占用，给 family_id 时办理指定家庭撤离。

    每笔释放都记依据和操作人；家庭撤离后不再占床，但仍保留在入住记录里。
    """
    if family_id is not None:
        family = next(
            (item for item in families_in_shelter(shelter_id) if item.get("id") == family_id),
            None,
        )
        if family is None:
            return {"ok": False, "message": f"场所 {shelter_id} 没有编号 {family_id} 的有效入住家庭"}
        family["入住状态"] = "已撤离"
        family["status"] = "已撤离"
        family["转出依据"] = basis
        family["转出人"] = operator
        shelter = store.find("shelter", shelter_id)
        if shelter is not None:
            _sync_placed_count(shelter)
        return {
            "ok": True,
            "message": f"「{family.get('家庭名称')}」已办理转出：{basis}",
            "released_family": family,
        }
    if not str(operator or "").strip() or not str(basis or "").strip():
        return {"ok": False, "message": "释放占用床位必须记录操作人和依据"}
    items = active_occupancy(shelter_id)
    if not items:
        return {"ok": True, "message": "该场所没有需要释放的占用床位", "released": 0}
    released = 0
    for item in items:
        item["占用状态"] = "已释放"
        item["释放依据"] = basis
        item["释放人"] = operator
        item["status"] = "已释放"
        released += occupancy_people(item)
    shelter = store.find("shelter", shelter_id)
    if shelter is not None:
        _sync_placed_count(shelter)
    return {
        "ok": True,
        "message": f"已释放 {len(items)} 笔占用（{released} 人床位）：{basis}",
        "released": released,
    }


# 安置点名称与避难场所一一对应：旧版安置登记和场所床位账使用同一批场馆。
POINT_TO_SHELTER = {
    "福州市晋安区体育馆": 1,
    "厦门市集美区会展中心": 2,
    "凉山州美姑县中学": 3,
    "石家庄市文化宫": 4,
    "福州市晋安区青少年活动中心": 5,
    "福州市仓山区临时避难点": 6,
    "福州市台江区社区服务中心": 7,
}
SHELTER_TO_POINT = {shelter_id: name for name, shelter_id in POINT_TO_SHELTER.items()}


def shelter_for_point(point_name: str) -> dict[str, Any] | None:
    shelter_id = POINT_TO_SHELTER.get(str(point_name).strip())
    return store.find("shelter", shelter_id) if shelter_id else None


def _sync_placed_count(shelter: dict[str, Any]) -> None:
    """把有效入住家庭人数写回旧版「已安置人数」，两个页面读数一致。

    非家庭的轮休铺位只占床位、不计入"已安置人数"；实际空床另见 shelter_beds。
    """
    shelter_id = int(shelter.get("id", 0))
    placed = shelter_beds(shelter)["已入住人数"]
    shelter["已安置人数"] = placed
    point_name = SHELTER_TO_POINT.get(shelter_id)
    if point_name is None:
        return
    for affiliate in store.rows("affiliate"):
        if str(affiliate.get("安置点名称", "")).strip() == point_name:
            affiliate["已安置人数"] = placed


def admit_family(
    *,
    shelter_id: int,
    family_name: str,
    people: int,
    operator: str,
    source: str = "",
) -> dict[str, Any]:
    """名额核验联的入场核验：决定是否给新家庭确认空床。

    - 场所未核验 / 非「已启用」→ 不确认；
    - 空床 = 容量 - 有效入住家庭 - 已占用床位，不足不放行；
    - 同一家庭的重复补录（不论来源）沿用原家庭，不重复占床；
    - 通过后写回「已安置人数」，旧版登记看到的数字同步变化。
    """
    shelter = store.find("shelter", shelter_id)
    if shelter is None:
        return {"ok": False, "message": f"场所 {shelter_id} 不存在或已归档"}
    if not str(family_name or "").strip():
        return {"ok": False, "message": "缺少家庭名称"}
    if people <= 0:
        return {"ok": False, "message": "申请人数必须大于 0"}
    if not str(operator or "").strip():
        return {"ok": False, "message": "入场核验必须记录核验人员"}

    if not is_verified(shelter):
        detail = shelter.get("协议核验说明") or "原文不可识别"
        return {
            "ok": False,
            "message": (
                f"场所 {shelter_id} 状态尚未核验（{detail}），"
                "暂不能对新家庭确认空床，请回原记录补核"
            ),
            "需要补核": True,
            "verification": shelter.get("协议核验状态"),
        }

    status = operational_status(shelter)
    if status not in OCCUPIABLE_STATUSES:
        return {
            "ok": False,
            "message": f"场所 {shelter_id} 当前为「{status}」，不对新家庭确认空床",
            "当前状态": status,
        }

    beds = shelter_beds(shelter)
    if people > beds["实际空床"]:
        return {
            "ok": False,
            "message": f"场所 {shelter_id} 实际空床 {beds['实际空床']}，不足 {people} 人，暂不确认空床",
            "床位": beds,
        }

    source_label = source or "现场登记"
    # 迟到的入住补录可能换了来源（现场/旧页面/新服务），同一家庭只保留一份名额。
    duplicate = [
        family for family in families_in_shelter(shelter_id)
        if family.get("家庭名称") == family_name
    ]
    if duplicate:
        # 同一家庭的重复补录：沿用原家庭，人数只按较大值补，不叠加。
        family = duplicate[0]
        if family_people(family) < people:
            family["人数"] = people
        message = f"「{family_name}」已有入住记录（来源「{family.get('来源')}」），沿用原名额，不重复占床"
    else:
        family = {
            "id": max((int(item.get("id", 0)) for item in _families()), default=0) + 1,
            "shelter_id": shelter_id,
            "家庭名称": family_name,
            "人数": people,
            "入住状态": "已入住",
            "来源": source_label,
            "核验人员": operator,
            "status": "已入住",
        }
        _families().append(family)
        message = f"已为「{family_name}」确认 {people} 人床位"

    _sync_placed_count(shelter)
    return {
        "ok": True,
        "message": message,
        "duplicate": bool(duplicate),
        "family": family,
        "床位": shelter_beds(shelter),
    }


def shelter_ledger(shelter_id: int) -> dict[str, Any]:
    """现场核对用：状态结论 + 原文依据 + 床位账。"""
    shelter = store.find("shelter", shelter_id)
    if shelter is None:
        return {"ok": False, "message": f"场所 {shelter_id} 不存在或已归档"}
    summary = summarize_records(status_records(shelter))
    return {
        "ok": True,
        "场所": shelter,
        "状态协议": {
            "status_code": shelter.get("status_code"),
            "protocol": shelter.get("status_protocol"),
            "中文状态": summary["status"],
            "核验": summary["verification"],
            "依据": shelter.get("status_basis"),
            "说明": shelter.get("协议核验说明"),
            "去重跳过": summary["skipped"],
            "原文": summary["evidence"],
        },
        "床位": shelter_beds(shelter),
        "有效入住家庭": families_in_shelter(shelter_id),
        "占用床位": active_occupancy(shelter_id),
    }
