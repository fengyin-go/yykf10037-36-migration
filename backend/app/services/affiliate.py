"""灾民安置领域服务：原有「确认供给」入口上加入场核验。

- 「确认供给」仍由物资中心发起，但核验决定落在名额核验联手里：
  只有场所已核验、已启用且有实际空床，才给新家庭确认床位；
- 旧版「已安置人数」继续照常维护，登记/动作后按有效入住重算；
- 已入住家庭不因协议切换消失，重复补录按同一来源去重，不重复占床。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService, ServiceValidationError
from app.services.shelter_admission import (
    admit_family,
    shelter_beds,
    shelter_for_point,
)
from app.store import store

class AffiliateService(BaseModuleService):
    MODULE = "affiliate"
    ENTITY = "安置记录"
    OPERATION_TERM = "确认供给"
    LIST_FIELDS = ["安置点名称", "容纳人数", "已安置人数", "物资供给", "管理人员", "启用日期", "安置状态", "备注说明"]
    REQUIRED_FIELDS = ["安置点名称", "容纳人数", "已安置人数"]
    STATUS_ORDER = ["草稿", "待确认", "已启用", "已撤离"]
    ACTION_RULES = {"确认供给": "已启用", "追加物资": "草稿", "组织撤离": "已撤离"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self,
        entry_id: int,
        action: str,
        *,
        applicant: dict[str, Any] | None = None,
        operator: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        """带新家庭申请时先做名额核验，核验不过不推进状态。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action == "组织撤离" and self._placed_from_shelter(entry) > 0:
            raise ServiceValidationError(
                f"该安置点仍有 {self._placed_from_shelter(entry)} 人有效入住，不能直接撤离")

        if applicant:
            shelter = shelter_for_point(str(entry.get("安置点名称", "")))
            if shelter is None:
                raise ServiceValidationError("该安置点未关联避难场所，无法做名额核验")
            try:
                people = int(applicant.get("人数", 1))
            except (TypeError, ValueError):
                raise ServiceValidationError("申请人数必须是整数") from None
            result = admit_family(
                shelter_id=int(shelter["id"]),
                family_name=str(applicant.get("家庭名称", "")).strip(),
                people=people,
                operator=operator or str(applicant.get("核验人员", "")).strip(),
                source=str(applicant.get("来源", "")).strip(),
            )
            if not result["ok"]:
                raise ServiceValidationError(result["message"])
            entry["已安置人数"] = result["床位"]["已入住人数"]

        entry, message = super().run_action(entry_id, action)
        if entry is None:
            return entry, message
        self._sync_placed(entry)
        return entry, message

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is None:
            return entry, missing
        # 登记时也校验已安置人数不能超过容纳人数。
        try:
            capacity = int(entry.get("容纳人数", 0) or 0)
            placed = int(entry.get("已安置人数", 0) or 0)
        except (TypeError, ValueError):
            store.rows(self.MODULE).remove(entry)
            raise ServiceValidationError("容纳人数和已安置人数必须是整数") from None
        if placed > capacity:
            store.rows(self.MODULE).remove(entry)
            raise ServiceValidationError("已安置人数不能超过容纳人数")
        return entry, missing

    def _placed_from_shelter(self, entry: dict[str, Any]) -> int:
        shelter = shelter_for_point(str(entry.get("安置点名称", "")))
        if shelter is None:
            try:
                return int(entry.get("已安置人数", 0) or 0)
            except (TypeError, ValueError):
                return 0
        return shelter_beds(shelter)["已入住人数"]

    def _sync_placed(self, entry: dict[str, Any]) -> None:
        shelter = shelter_for_point(str(entry.get("安置点名称", "")))
        if shelter is None:
            return
        entry["已安置人数"] = shelter_beds(shelter)["已入住人数"]
