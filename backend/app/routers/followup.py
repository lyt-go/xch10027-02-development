"""成对营养盐判据与赤潮跟进单 API。

路径前缀刻意使用独立段（``/api/nutrient-criteria``、``/api/red-tide-followups``），
并在 ``routers/__init__.py`` 中先于通用资源路由注册，避免被
``/api/{module}/{entry_id}`` 动态路由抢先匹配。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services.nutrient_monitor import NutrientMonitorService
from app.services.nutrient_pair import PairCriterionEngine
from app.services.red_tide_followup import followup_service
from app.store import store

router = APIRouter(prefix="/api", tags=["成对营养盐判据·赤潮跟进单"])

nutrient_service = NutrientMonitorService()


# ── 请求模型 ──────────────────────────────────────────────

class AssayIntake(BaseModel):
    station: str = Field(..., description="监测站点标识，如 st_42")
    group: str | None = Field(default=None, description="采样组，如 中午组/晚组")
    sampled_at: str | None = None
    nitrate: Any = Field(default=None, description="硝酸盐浓度（可缺项）")
    phosphate: Any = Field(default=None, description="磷酸盐浓度（可缺项）")
    silicate: Any = None
    ammonia: Any = None
    depth: str | None = None
    assay_no: str | None = None
    operator: str | None = None
    remark: str | None = None


class AssayCorrection(BaseModel):
    field: str | None = Field(default=None, description="浓度字段，如 磷酸盐浓度")
    value: Any = None
    nitrate: Any = None
    phosphate: Any = None
    changes: dict[str, Any] | None = None
    operator: str | None = "实验室"
    reason: str | None = "实验室复核更正"


class FollowupApplyRequest(BaseModel):
    station: str
    group: str
    line: float = Field(default=20.0, description="氮磷比跟进线")
    applicant: str | None = "预警员"
    remark: str | None = None


class TicketActionRequest(BaseModel):
    action: str
    operator: str | None = "值班员"
    remark: str | None = None
    note: str | None = None


class RedTideReportRequest(BaseModel):
    发生海域: str
    优势藻种: str
    藻密度: str
    影响面积: str | None = ""
    持续天数: str | None = ""
    记录人: str | None = "预警员"
    发现日期: str | None = None
    备注说明: str | None = ""


# ── 成对营养盐判据 ────────────────────────────────────────

@router.get("/nutrient-criteria/groups")
def criterion_groups(
    station: str | None = Query(default=None, description="站点标识，如 st_42；不传返回全部"),
    line: float = Query(default=20.0, ge=0, description="氮磷比跟进线"),
) -> dict[str, Any]:
    """赤潮页判据看板：按站/采样组返回同站同次采样的成对氮磷判定。"""
    return followup_service.board(station=station, line=line)


@router.get("/nutrient-criteria/evaluate")
def criterion_evaluate(
    station: str = Query(..., description="站点标识"),
    group: str = Query(..., description="采样组，如 中午组"),
    line: float = Query(default=20.0, ge=0),
    original: bool = Query(default=False, description="是否按更正历史回溯原判据"),
) -> dict[str, Any]:
    """评估指定站+组的一对氮磷化验；缺项返回 待补化验，不按零值处理。"""
    assessment = PairCriterionEngine.evaluate(store, station, group, line, original=original)
    if assessment is None:
        return {"found": False, "station": station, "group": group, "line": line,
                "verdict": "无匹配化验", "missing": []}
    return {"found": True, **assessment}


@router.post("/nutrient-criteria/assays")
def register_assay(payload: AssayIntake) -> dict[str, Any]:
    """录入一组氮磷化验；允许缺一项（晚组缺磷时登记为待补，而不是拒绝或置零）。"""
    values = {
        "监测站点": payload.station,
        "采样组别": payload.group or "",
        "监测时间": payload.sampled_at or "",
        "硝酸盐浓度": "" if payload.nitrate is None else payload.nitrate,
        "磷酸盐浓度": "" if payload.phosphate is None else payload.phosphate,
        "硅酸盐浓度": "" if payload.silicate is None else payload.silicate,
        "氨氮浓度": "" if payload.ammonia is None else payload.ammonia,
        "采样深度": payload.depth or "",
        "备注说明": payload.remark or "",
        "化验编号": payload.assay_no or "",
        "group": payload.group,
        "sampled_at": payload.sampled_at,
        "depth": payload.depth,
        "remark": payload.remark,
        "assay_no": payload.assay_no,
    }
    entry, missing = nutrient_service.register_assay(values)
    if entry is None:
        raise HTTPException(status_code=422, detail=f"化验登记缺少必填项：{'、'.join(missing)}")
    assessment = PairCriterionEngine.assess_row(entry, 20.0)
    return {"ok": True, "message": f"营养盐化验 {entry.get('化验编号')} 已登记",
            "entry": entry, "assessment": assessment}


@router.post("/nutrient-criteria/assays/{assay_id}/correct")
def correct_assay(assay_id: int, payload: AssayCorrection) -> dict[str, Any]:
    """实验室更正同组化验浓度：保留更正历史，原判据仍可从原跟进单查回。"""
    changes: dict[str, Any] = dict(payload.changes or {})
    if payload.field and payload.value is not None:
        changes[payload.field] = payload.value
    if payload.nitrate is not None:
        changes["硝酸盐浓度"] = payload.nitrate
    if payload.phosphate is not None:
        changes["磷酸盐浓度"] = payload.phosphate
    entry, message = nutrient_service.correct_entry(
        assay_id, changes, operator=payload.operator, reason=payload.reason)
    if entry is None:
        raise HTTPException(status_code=404 if "不存在" in message else 400, detail=message)
    # 更正后按当前跟进线 20 重新给出当前判据（调用方也可带 line 查询）
    assessment = PairCriterionEngine.assess_row(entry, 20.0)
    return {"ok": True, "message": message, "entry": entry, "assessment": assessment}


# ── 赤潮跟进单 ────────────────────────────────────────────

@router.get("/red-tide-followups")
def list_followups(
    station: str | None = Query(default=None),
    group: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> dict[str, Any]:
    """赤潮跟进单清单。"""
    return followup_service.list_tickets(station=station, group=group, status=status)


@router.post("/red-tide-followups")
def create_followup(payload: FollowupApplyRequest) -> dict[str, Any]:
    """预警员提交某站某组的赤潮跟进申请（原跟进）。

    服务端同时冻结更正前原判据与更正后当前判据；缺项组生成「待补件」跟进单。
    """
    ticket, message = followup_service.apply(
        station=payload.station, group=payload.group, line=payload.line,
        applicant=payload.applicant or "预警员", remark=payload.remark or "")
    if ticket is None:
        raise HTTPException(status_code=422, detail=message)
    return {"ok": True, "message": message, "ticket": ticket}


@router.get("/red-tide-followups/{ticket_id}")
def get_followup(ticket_id: int) -> dict[str, Any]:
    ticket = followup_service.get_ticket(ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail=f"赤潮跟进单 {ticket_id} 不存在")
    return {"ok": True, "ticket": ticket}


@router.post("/red-tide-followups/{ticket_id}/actions")
def followup_action(ticket_id: int, payload: TicketActionRequest) -> dict[str, Any]:
    """跟进单流转：受理/驳回/补全/复查/失败/重试（重试只沿用同一笔复查）。"""
    action = payload.action.strip()
    operator = payload.operator or "值班员"
    remark = payload.remark or payload.note or ""

    if action in ("受理", "接受受理"):
        ticket, message = followup_service.accept(ticket_id, operator=operator, remark=remark)
    elif action in ("驳回", "不予受理"):
        ticket, message = followup_service.reject(ticket_id, operator=operator, remark=remark)
    elif action in ("补全化验", "补充化验", "补件核对", "补全"):
        ticket, message = followup_service.supplement(ticket_id, operator=operator, remark=remark)
    elif action in ("执行复查", "提交复查", "复查"):
        ticket, message = followup_service.run_review(ticket_id, operator=operator, note=remark)
    elif action in ("复查失败", "标记复查失败"):
        ticket, message = followup_service.fail_review(ticket_id, operator=operator, remark=remark)
    elif action in ("重试复查", "重试"):
        ticket, message = followup_service.retry_review(ticket_id, operator=operator, note=remark)
    else:
        raise HTTPException(status_code=400, detail=f"跟进单动作「{action}」不在可执行范围")
    if ticket is None:
        raise HTTPException(status_code=409, detail=message)
    return {"ok": True, "message": message, "ticket": ticket}


@router.post("/red-tide-followups/{ticket_id}/report")
def report_from_followup(ticket_id: int, payload: RedTideReportRequest) -> dict[str, Any]:
    """赤潮上报入口：引用跟进单办理上报，核对采用化验号与本次有效复查范围。"""
    values = payload.model_dump(exclude_none=True)
    ticket, alert, message = followup_service.report_from_ticket(
        ticket_id, values, operator=payload.记录人 or "预警员")
    if ticket is None or alert is None:
        raise HTTPException(status_code=409, detail=message)
    return {
        "ok": True,
        "message": message,
        "ticket": ticket,
        "red_tide": alert,
        "reference_check": ticket.get("reference_check"),
    }
