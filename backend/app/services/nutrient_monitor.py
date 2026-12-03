"""营养盐监测领域服务：链接水质监测，为赤潮预警提供营养盐富集化分析。

新增成对营养盐判据所需的化验能力：
- ``采样组别`` 字段标识同一次采样的组（中午组/晚组等），与站点共同界定同站同次采样；
- ``correct_entry`` 提供带更正历史的浓度订正（原浓度保留在 ``corrections``）；
- ``register_assay`` 允许只录入部分有效化验（缺一项氮/磷时按待补件流转，不按零值）。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services.cross_module import CrossModule
from app.services.nutrient_pair import parse_concentration
from app.store import store


class NutrientMonitorService(BaseModuleService):
    MODULE = "nutrient_monitor"
    ENTITY = "营养盐数据"
    OPERATION_TERM = "采集水样"
    ACTION_HOLD = None
    LIST_FIELDS = ["监测站点", "硝酸盐浓度", "磷酸盐浓度", "硅酸盐浓度", "氨氮浓度",
                   "采样深度", "监测时间", "采样组别", "备注说明"]
    REQUIRED_FIELDS = ["监测站点", "硝酸盐浓度", "磷酸盐浓度"]
    #: 允许实验室更正的化验浓度项
    CORRECTABLE_FIELDS = ["硝酸盐浓度", "磷酸盐浓度", "硅酸盐浓度", "氨氮浓度"]
    STATUS_ORDER = ["待采集", "已采集", "已分析", "超标预警"]
    ACTION_RULES = {"采集水样": "已采集", "提交数据": "已分析", "标记预警": "超标预警"}
    NEGATIVE_ACTIONS = []

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        items, total = super().list_entries(filters=filters, keyword=keyword, status=status, page=page, size=size)
        for item in items:
            station_name = item.get("监测站点", "")
            quality = CrossModule.water_quality_by_station(store, station_name)
            redtide = CrossModule.red_tide_alerts_by_sea(store, station_name)
            item["_link_quality"] = len(quality)
            item["_link_redtide"] = len(redtide)
            item["_eutrophication_risk"] = "高" if item.get("status") == "超标预警" else "中"
            item["_nitrate_value"] = parse_concentration(item.get("硝酸盐浓度"))
            item["_phosphate_value"] = parse_concentration(item.get("磷酸盐浓度"))
            item["_assay_complete"] = (
                item["_nitrate_value"] is not None and item["_phosphate_value"] is not None
            )
            item["_correction_count"] = len(item.get("corrections") or [])
        return items, total

    def cross_module_snapshot(self) -> dict:
        return {
            "nutrient_warning": len([r for r in store.rows(self.MODULE) if r.get("status") == "超标预警"]),
            "total_nutrients": len(store.rows(self.MODULE)),
        }

    # ── 成对判据：化验录入（允许缺项） ─────────────────────

    def register_assay(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """登记一组氮磷化验；站点必填，硝酸盐/磷酸盐允许缺一项（待补件）。"""
        station = str(values.get("监测站点") or values.get("station") or "").strip()
        if not station:
            return None, ["监测站点"]
        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
            for field in self.LIST_FIELDS:
                if field == "采样组别" and values.get("group") is not None and not values.get("采样组别"):
                    entry[field] = str(values.get("group")).strip()
                else:
                    raw = values.get(field)
                    entry[field] = "" if raw is None else raw
            # 兼容英文键
            for src, dst in (("nitrate", "硝酸盐浓度"), ("phosphate", "磷酸盐浓度"),
                             ("silicate", "硅酸盐浓度"), ("ammonia", "氨氮浓度"),
                             ("sampled_at", "监测时间"), ("depth", "采样深度"),
                             ("remark", "备注说明")):
                if values.get(src) is not None and not entry.get(dst):
                    entry[dst] = values.get(src)
            entry["监测站点"] = station
            nitrate_ok = parse_concentration(entry.get("硝酸盐浓度")) is not None
            phosphate_ok = parse_concentration(entry.get("磷酸盐浓度")) is not None
            complete = nitrate_ok and phosphate_ok
            entry["status"] = "已分析" if complete else "已采集"
            entry["pending"] = not complete
            entry["abnormal"] = False
            assay_no = values.get("assay_no") or values.get("化验编号") or f"NUT-{entry['id']:04d}"
            entry["化验编号"] = assay_no
            entry["corrections"] = []
            rows.append(entry)
            return entry, []

    # ── 实验室更正（保留更正历史，原判据可回溯） ───────────

    @staticmethod
    def _normalize_corrected_value(new_value: Any, old_raw: Any) -> str:
        """把更正值写成与原记录一致的文本形式；裸数字沿用原浓度单位后缀。"""
        if isinstance(new_value, bool):
            text = str(new_value)
        elif isinstance(new_value, (int, float)):
            text = ("%g" % new_value)
        else:
            text = str(new_value).strip()
        old_text = str(old_raw or "")
        match = re.match(r"^\s*[-+]?\d+(?:\.\d+)?\s*(.*)$", old_text)
        if match:
            unit = match.group(1).strip()
            if unit and not re.search(r"[^\d.\-+eE]", text):
                text = f"{text}{unit}"
        return text

    @classmethod
    def _record_correction(cls, entry: dict[str, Any], field: str, new_value: Any,
                          operator: str | None, reason: str | None) -> dict[str, Any]:
        """在已打开的写事务内追加一条更正历史并更新字段（不另开事务）。"""
        history = entry.setdefault("corrections", [])
        old_raw = entry.get(field, "")
        new_raw = cls._normalize_corrected_value(new_value, old_raw)
        record = {
            "seq": len(history) + 1,
            "field": field,
            "old_value": old_raw,
            "new_value": new_raw,
            "old_numeric": parse_concentration(old_raw),
            "new_numeric": parse_concentration(new_raw),
            "operator": operator or "实验室",
            "reason": reason or "实验室复核更正",
            "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        history.append(record)
        entry[field] = new_raw
        return record

    def correct_entry(
        self,
        entry_id: int,
        changes: dict[str, Any],
        *,
        operator: str | None = None,
        reason: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """更正一条化验的浓度项；每次更正追加 ``corrections`` 历史，不改写历史。"""
        if not changes:
            return None, "未提供需要更正的浓度内容"
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"营养盐数据 {entry_id} 不存在或已归档"
            changed: list[str] = []
            for field, new_value in changes.items():
                if field not in self.CORRECTABLE_FIELDS:
                    return None, f"字段「{field}」不是可更正的化验浓度项"
                record = self._record_correction(entry, field, new_value, operator, reason)
                changed.append(f"{field}：{record['old_value'] or '（空）'} → {record['new_value']}")
            return entry, "化验浓度已更正并留痕：" + "；".join(changed)

    def update_entry(
        self,
        entry_id: int,
        values: dict[str, Any],
        *,
        operator: str | None = None,
        reason: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """通用更新入口：浓度字段的改动自动走更正留痕，其余列表字段直接更新。"""
        if not values:
            return None, "未提供需要更新的字段"
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"营养盐数据 {entry_id} 不存在或已归档"
            changed: list[str] = []
            for field in self.CORRECTABLE_FIELDS:
                if field in values and str(values.get(field) or "") != str(entry.get(field, "") or ""):
                    record = self._record_correction(entry, field, values[field], operator, reason)
                    changed.append(f"{field}：{record['old_value'] or '（空）'} → {record['new_value']}")
            for field in self.LIST_FIELDS:
                if field in values and field not in self.CORRECTABLE_FIELDS:
                    entry[field] = values.get(field)
            if changed:
                return entry, "化验已更正并留痕：" + "；".join(changed)
            return entry, "营养盐数据已更新"
