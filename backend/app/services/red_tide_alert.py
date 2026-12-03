"""赤潮预警领域服务：整合水质和营养盐数据，提供赤潮风险等级评估。

成对营养盐判据落地后，赤潮上报入口可引用「赤潮跟进单」：
``create_linked_report`` 在生成赤潮记录时回写跟进单号、复查单号、采用化验号
与本次有效复查范围，并把记录直接置为「已上报」。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.cross_module import CrossModule
from app.store import store


class RedTideAlertService(BaseModuleService):
    MODULE = "red_tide_alert"
    ENTITY = "赤潮记录"
    OPERATION_TERM = "上报赤潮"
    ACTION_HOLD = None
    LIST_FIELDS = ["发生海域", "优势藻种", "藻密度", "影响面积", "持续天数",
                   "记录人", "发现日期", "备注说明", "跟进单号"]
    REQUIRED_FIELDS = ["发生海域", "优势藻种", "藻密度"]
    STATUS_ORDER = ["已发现", "已上报", "持续中", "已消散"]
    ACTION_RULES = {"上报赤潮": "已上报", "更新状态": "持续中", "确认消散": "已消散"}
    NEGATIVE_ACTIONS = []

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        items, total = super().list_entries(filters=filters, keyword=keyword, status=status, page=page, size=size)
        for item in items:
            area = item.get("发生海域", "")
            quality = [r for r in store.rows("water_quality") if area in r.get("监测站点", "")]
            nutrient = [r for r in store.rows("nutrient_monitor") if area in r.get("监测站点", "")]
            item["_link_quality"] = len(quality)
            item["_link_nutrient"] = len(nutrient)
            item["_risk_score"] = min(100, len(quality) * 10 + len(nutrient) * 15)
        return items, total

    def cross_module_snapshot(self) -> dict:
        return CrossModule.red_tide_panel(store)

    def create_linked_report(
        self,
        values: dict[str, Any],
        link: dict[str, Any],
        *,
        operator: str | None = None,
    ) -> tuple[dict[str, Any] | None, list[str]]:
        """从赤潮跟进单办理上报：创建赤潮记录并回写跟进/复查/化验关联，直接置已上报。"""
        missing = [field for field in self.REQUIRED_FIELDS
                   if not str(values.get(field) or "").strip()]
        if missing:
            return None, missing
        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
            entry.update({field: values.get(field, "") for field in self.LIST_FIELDS})
            entry["status"] = "已上报"
            entry["pending"] = False
            entry["abnormal"] = False
            # 跟进单引用核对结果原样落档，便于值班员从赤潮记录查回
            entry["来源"] = "成对营养盐判据·赤潮跟进单"
            entry["followup_id"] = link.get("ticket_id")
            entry["跟进单号"] = link.get("ticket_no", "")
            entry["复查单号"] = link.get("review_no", "")
            entry["化验号"] = link.get("assay_nos", [])
            entry["复查范围"] = link.get("scope_text", "")
            entry["跟进核对"] = link.get("reference_check", {})
            if operator:
                entry["记录人"] = entry.get("记录人") or operator
            rows.append(entry)
            return entry, []
