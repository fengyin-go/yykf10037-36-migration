"""避难场所领域服务：中文业务状态照旧，额外维护新协议码和核验结论。

- 列表/筛选/导出仍按中文业务状态（「场所状态」）走，旧版入口不用改；
- 登记和动作之后自动刷新协议码，重复迁移同一份原文不会重复记；
- 动作在核验前只写中文状态，状态码由迁移统一派生，避免两边各说一套。
"""
from __future__ import annotations

from typing import Any

from app.protocols.shelter_status import (
    CURRENT_PROTOCOL,
    LEGACY_PROTOCOL,
    SHELTER_LEGACY_FIELD,
    apply_status_protocol,
)
from app.services.base import BaseModuleService, ServiceValidationError
from app.services.shelter_admission import (
    families_in_shelter,
    migrate_shelter,
    supersede_records,
)
from app.store import store


class ShelterService(BaseModuleService):
    MODULE = "shelter"
    ENTITY = "场所"
    OPERATION_TERM = "确认准备"
    LIST_FIELDS = ["场所名称", "场所类型", "容纳人数", "所在区域", "设施情况", "管理单位", "场所状态", "备注说明"]
    REQUIRED_FIELDS = ["场所名称", "场所类型", "容纳人数"]
    STATUS_ORDER = ["草稿", "待准备", "已启用", "已关闭"]
    ACTION_RULES = {"确认准备": "已启用", "扩容调整": "待准备", "关闭撤离": "已关闭"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is None:
            return entry, missing
        # 旧版登记只填「场所状态」；中文状态照抄成主状态后立即换码。
        legacy = str(values.get(SHELTER_LEGACY_FIELD) or values.get("status") or "").strip()
        if legacy:
            entry[SHELTER_LEGACY_FIELD] = legacy
            entry["status"] = legacy
        else:
            entry[SHELTER_LEGACY_FIELD] = entry["status"]
        apply_status_protocol(entry)
        return entry, missing

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action == "关闭撤离":
            shelter = store.find(self.MODULE, entry_id)
            if shelter is not None:
                families = families_in_shelter(entry_id)
                if families:
                    names = "、".join(str(f.get("家庭名称")) for f in families)
                    raise ServiceValidationError(
                        f"场所 {entry_id} 仍有 {len(families)} 户有效入住（{names}），"
                        "不能直接关场；请先办理家庭转出")
        entry, message = super().run_action(entry_id, action)
        if entry is None:
            return entry, message
        # 动作改的是中文业务状态，协议码必须跟着重算，不能停留在上一个状态。
        # 旧页面刚做的决定视为当前结论：早先的历史记录仍进依据，但不再参与判定。
        entry[SHELTER_LEGACY_FIELD] = entry.get("status")
        supersede_records(
            int(entry.get("id", 0)),
            basis=f"旧页面执行「{action}」写入 {entry.get('status')}（协议 {CURRENT_PROTOCOL}）",
        )
        store.rows("shelter_status_record").append({
            "id": max((int(item.get("id", 0)) for item in store.rows("shelter_status_record")), default=0) + 1,
            "shelter_id": int(entry.get("id", 0)),
            "status": entry.get("status"),
            SHELTER_LEGACY_FIELD: entry.get(SHELTER_LEGACY_FIELD),
            "来源记录": f"旧页面动作-{action}",
            "recorded_at": "2026-12-01",
            "备注说明": "旧页面动作写入的当前结论，作为新依据保留",
        })
        refresh = migrate_shelter(entry)
        if not refresh["verified"]:
            message += "；协议核验未通过，保留原文待补核"
        else:
            message += f"；已同步新协议码 {entry.get('status_code')}"
        return entry, message

    def domain_snapshot(self) -> dict[str, Any]:
        snapshot = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        snapshot["protocol"] = {
            "current": CURRENT_PROTOCOL,
            "legacy": LEGACY_PROTOCOL,
            "unverified": sum(
                1 for row in rows if row.get("协议核验状态") != "已核验"),
        }
        return snapshot
