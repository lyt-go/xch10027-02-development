"""成对营养盐判据：把同一站、同一次采样的硝酸盐与磷酸盐配成一对，
按氮磷比跟进线判定是否需要进入赤潮复查。

硬规则（业务约定，路由层不做判断）：
- 一对浓度必须来自同站、同次采样的同一条化验记录；
  引擎只按站点 + 采样组/采样时间筛选，绝不跨站补值（邻站的磷不能补齐本站的氮）。
- 缺一项有效化验时判定为 ``待补化验``，缺值保持缺失，绝不按 0 参与比值。
- 化验被更正后，当前值与申请时的原判据分开保存：
  原判据可从 ``corrections`` 更正历史回溯（更正前的原始浓度）。
"""
from __future__ import annotations

import re
from typing import Any

from app.store import Store

#: 氮、磷浓度字段（与 nutrient_monitor.LIST_FIELDS 对应）
NITRATE_FIELD = "硝酸盐浓度"
PHOSPHATE_FIELD = "磷酸盐浓度"
CONCENTRATION_FIELDS = [NITRATE_FIELD, PHOSPHATE_FIELD, "硅酸盐浓度", "氨氮浓度"]

#: 视为“缺项/未出结果”的原始写法；这些值不能解析成 0
MISSING_TOKENS = {
    "", " ", "—", "–", "-", "--", "---", "/", "na", "n/a", "null", "none",
    "undefined", "待检", "待测", "待测定", "未测", "未检出?", "缺失", "缺项",
    "暂无", "无数据",
}

#: 采样组关键词 → 标准组名（先匹配长词，避免“午”误匹配）
GROUP_KEYWORDS: list[tuple[str, str]] = [
    ("中午组", "中午组"),
    ("午间组", "中午组"),
    ("正午组", "中午组"),
    ("午组", "中午组"),
    ("上午组", "上午组"),
    ("晨间组", "上午组"),
    ("晨组", "上午组"),
    ("早组", "上午组"),
    ("下午组", "下午组"),
    ("傍晚组", "晚组"),
    ("晚间组", "晚组"),
    ("晚上组", "晚组"),
    ("夜间组", "晚组"),
    ("夜组", "晚组"),
    ("晚组", "晚组"),
]

_TIME_RE = re.compile(r"(\d{1,2})\s*[:：]\s*(\d{2})")
_DATE_RE = re.compile(r"(\d{4})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})")
_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")


def parse_concentration(raw: Any) -> float | None:
    """把 ``'18'``、``'0.5μmol/L'``、``1.5`` 等解析为 float。

    空值/``待测``/``—`` 等缺项写法返回 ``None``（调用方据此走待补，而不是零值）。
    """
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip()
    if not text:
        return None
    if text.lower() in MISSING_TOKENS:
        return None
    # “未检出”之类没有数字的文本按缺项处理；带数字的连单位一起剥离
    match = _NUMBER_RE.search(text.replace(",", ""))
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def normalize_station(station: str | None) -> str:
    """站点标识归一：``st_42`` / ``ST-42`` / ``st 42`` 视为同一站。"""
    return re.sub(r"[\s_\-－—]", "", str(station or "")).lower()


def station_matches(row_station: str | None, query_station: str | None) -> bool:
    """同站判定：精确相等优先，其次归一相等，最后允许带后缀的包含匹配。

    包含匹配要求查询标识至少 3 个归一字符，避免 ``st4`` 误配 ``st42``。
    """
    if not query_station:
        return True
    left = str(row_station or "").strip()
    right = str(query_station).strip()
    if not right:
        return True
    if left == right:
        return True
    nl, nr = normalize_station(left), normalize_station(right)
    if not nl or not nr:
        return False
    if nl == nr:
        return True
    if len(nr) >= 3 and (nr in nl or nl in nr):
        return True
    return False


def resolve_group(row: dict[str, Any]) -> str:
    """解析一条化验所属的采样组：显式 ``采样组别`` → 备注关键词 → 监测时间小时段 → 日期。"""
    explicit = row.get("采样组别")
    if explicit is not None and str(explicit).strip():
        return str(explicit).strip()
    haystack = " ".join(
        str(row.get(field, "") or "")
        for field in ("备注说明", "采样深度", "监测时间", "采样时间")
    )
    for keyword, label in GROUP_KEYWORDS:
        if keyword in haystack:
            return label
    time_text = str(row.get("监测时间") or row.get("采样时间") or "")
    clock = _TIME_RE.search(time_text)
    if clock:
        hour = int(clock.group(1))
        if 5 <= hour < 11:
            return "上午组"
        if 11 <= hour < 15:
            return "中午组"
        if 15 <= hour < 18:
            return "下午组"
        return "晚组"
    date = _DATE_RE.search(time_text)
    if date:
        return f"{int(date.group(1)):04d}-{int(date.group(2)):02d}-{int(date.group(3)):02d}"
    return "未分组"


def sampled_at_text(row: dict[str, Any]) -> str:
    return str(row.get("监测时间") or row.get("采样时间") or "").strip()


def event_key(row: dict[str, Any], group: str | None = None) -> str:
    """同次采样事件键：同站 + 同组 + 同采样时间。"""
    group = group or resolve_group(row)
    return f"{normalize_station(row.get('监测站点'))}|{group}|{sampled_at_text(row)}"


def assay_no(row: dict[str, Any]) -> str:
    """化验号：优先使用登记的 ``化验编号``，否则用记录 id 生成稳定化验号。"""
    explicit = row.get("化验编号") or row.get("assay_no")
    if explicit and str(explicit).strip():
        return str(explicit).strip()
    return f"NUT-{int(row.get('id', 0) or 0):04d}"


def original_field_raw(row: dict[str, Any], field: str) -> Any:
    """回溯某浓度字段在历次更正之前的原始录入值。

    更正历史按追加顺序保存 ``old_value/new_value``；取该字段最早一条更正的
    ``old_value`` 即原始化验值。没有更正历史时返回当前值。
    """
    history = row.get("corrections") or []
    field_entries = [c for c in history if c.get("field") == field]
    if field_entries:
        return field_entries[0].get("old_value")
    return row.get(field)


def _slot(row: dict[str, Any], field: str, *, original: bool = False) -> dict[str, Any]:
    raw = original_field_raw(row, field) if original else row.get(field)
    value = parse_concentration(raw)
    return {
        "field": field,
        "raw": raw if raw is not None else "",
        "value": value,
        "present": value is not None,
        "assay_id": row.get("id"),
        "assay_no": assay_no(row),
        "station": row.get("监测站点", ""),
    }


def judge_pair(
    nitrate_slot: dict[str, Any],
    phosphate_slot: dict[str, Any],
    line: float = 20.0,
) -> dict[str, Any]:
    """对一对（同记录/同事件的）氮磷浓度做判据判定。"""
    nitrate = nitrate_slot["value"]
    phosphate = phosphate_slot["value"]
    missing: list[str] = []
    if nitrate is None:
        missing.append(NITRATE_FIELD)
    if phosphate is None:
        missing.append(PHOSPHATE_FIELD)

    result: dict[str, Any] = {
        "line": line,
        "ratio": None,
        "ratio_text": None,
        "hit": False,
        "complete": not missing,
        "missing": missing,
        "verdict": "待补化验" if missing else "",
        "reason": "",
    }
    if missing:
        result["reason"] = "缺少有效化验：" + "、".join(missing) + "，按待补件办理，缺值不按零值计算"
        return result

    assert nitrate is not None and phosphate is not None
    if phosphate == 0:
        # 显式零值（与“缺值”不同）：比值不可计算，氮磷失衡必然越过任何有限跟进线
        result["ratio_text"] = "∞"
        result["hit"] = nitrate > 0
        result["verdict"] = "触发跟进" if result["hit"] else "未达跟进线"
        result["reason"] = "磷酸盐读数为 0，氮磷比无穷大"
        return result

    ratio = round(nitrate / phosphate, 2)
    result["ratio"] = ratio
    result["ratio_text"] = f"{ratio:g}"
    result["hit"] = ratio >= line
    if result["hit"]:
        result["verdict"] = "触发跟进"
        result["reason"] = f"氮磷比 {ratio:g} 达到/超过跟进线 {line:g}"
    else:
        result["verdict"] = "未达跟进线"
        result["reason"] = f"氮磷比 {ratio:g} 低于跟进线 {line:g}"
    return result


class PairCriterionEngine:
    """成对营养盐判据的查询与判定（无状态，全部从 store 读取）。"""

    @staticmethod
    def matched_rows(store: Store, station: str | None = None, group: str | None = None) -> list[dict[str, Any]]:
        """取同站（且可选同组）的营养盐化验记录；严格不跨站。"""
        rows = store.rows("nutrient_monitor")
        out = []
        for row in rows:
            if station and not station_matches(row.get("监测站点"), station):
                continue
            if group and resolve_group(row) != str(group).strip():
                continue
            out.append(row)
        return out

    @staticmethod
    def assess_row(
        row: dict[str, Any],
        line: float = 20.0,
        *,
        original: bool = False,
    ) -> dict[str, Any]:
        """评估单条化验记录内的氮磷对（天然同站、同次采样）。"""
        group = resolve_group(row)
        nitrate_slot = _slot(row, NITRATE_FIELD, original=original)
        phosphate_slot = _slot(row, PHOSPHATE_FIELD, original=original)
        judgment = judge_pair(nitrate_slot, phosphate_slot, line)
        corrected_fields = sorted({
            c.get("field") for c in (row.get("corrections") or []) if c.get("field")
        })
        return {
            "station": row.get("监测站点", ""),
            "group": group,
            "sampled_at": sampled_at_text(row),
            "event_key": event_key(row, group),
            "assay_id": row.get("id"),
            "assay_no": assay_no(row),
            "nitrate": nitrate_slot,
            "phosphate": phosphate_slot,
            "same_station": True,
            "same_event": True,
            "corrected_fields": corrected_fields,
            "correction_count": len(row.get("corrections") or []),
            **judgment,
        }

    @classmethod
    def evaluate(
        cls,
        store: Store,
        station: str,
        group: str,
        line: float = 20.0,
        *,
        original: bool = False,
    ) -> dict[str, Any] | None:
        """评估指定站+组的最近一次采样事件；没有匹配化验返回 None。"""
        rows = cls.matched_rows(store, station, group)
        if not rows:
            return None
        # 同组可能有多条采样记录：取监测时间/ id 最新的一条作为本组当前判据
        row = sorted(
            rows,
            key=lambda r: (sampled_at_text(r), int(r.get("id", 0) or 0)),
            reverse=True,
        )[0]
        return cls.assess_row(row, line, original=original)

    @classmethod
    def evaluate_original(cls, store: Store, station: str, group: str, line: float = 20.0) -> dict[str, Any] | None:
        """申请时采用的原判据：按更正历史回溯更正前浓度。"""
        return cls.evaluate(store, station, group, line, original=True)

    @classmethod
    def list_groups(
        cls,
        store: Store,
        station: str | None = None,
        line: float = 20.0,
    ) -> list[dict[str, Any]]:
        """列出（可选指定站点的）全部采样组判据，按站点、组、时间排序。"""
        assessments = [cls.assess_row(row, line) for row in cls.matched_rows(store, station)]
        assessments.sort(
            key=lambda a: (normalize_station(a["station"]), a["group"], a["sampled_at"], a["assay_id"] or 0)
        )
        return assessments


pair_criterion = PairCriterionEngine()
