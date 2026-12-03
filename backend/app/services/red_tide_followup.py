"""赤潮跟进单领域服务：成对营养盐判据 → 赤潮跟进申请 → 受理 → 复查 → 引用上报。

存储复用 ``app.store.store`` 的 SQLite 文件，另建两张表：

- ``rt_followups``：赤潮跟进单（原申请），冻结申请时的原判据快照与更正后的当前判据；
- ``rt_reviews``：复查记录，``followup_id`` 唯一约束保证**一笔原申请只能关联一笔复查**，
  失败后重试只在同一笔复查上累加尝试历史，不会产生第二笔复查。

状态机：

    待补件（缺化验）──补全──▶ 待受理 ──受理──▶ 已受理 ──执行复查──▶ 复查通过
                                  └──────────────▶ 复查失败 ──重试复查──▶ 复查通过
                          └─驳回─▶ 已驳回
    复查通过 ──引用上报──▶ 已上报（生成 red_tide_alert 记录并回写关联）
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from typing import Any

from app.services.nutrient_pair import PairCriterionEngine, station_matches, resolve_group
from app.store import store


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_text() -> str:
    return datetime.now().strftime("%Y%m%d")


class FollowupRepository:
    """赤潮跟进单 / 复查记录的 SQLite 仓储（与 modules JSON 表同库不同表）。"""

    def __init__(self, db_path: str | None = None):
        self.path = db_path or str(store.path)
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS rt_followups (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticket_no TEXT NOT NULL UNIQUE,
                    station TEXT NOT NULL,
                    group_label TEXT NOT NULL,
                    line REAL NOT NULL,
                    status TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS rt_reviews (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    review_no TEXT NOT NULL UNIQUE,
                    followup_id INTEGER NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    result TEXT NOT NULL DEFAULT '{}',
                    history TEXT NOT NULL DEFAULT '[]',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )"""
            )
            db.commit()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    # ── 跟进单 ──────────────────────────────────────────────

    @staticmethod
    def _row_to_ticket(row: sqlite3.Row) -> dict[str, Any]:
        ticket = json.loads(row["payload"])
        ticket.update({
            "id": row["id"],
            "ticket_no": row["ticket_no"],
            "station": row["station"],
            "group": row["group_label"],
            "line": row["line"],
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        })
        return ticket

    def insert_ticket(self, ticket: dict[str, Any]) -> dict[str, Any]:
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            cur = db.execute(
                "INSERT INTO rt_followups (ticket_no, station, group_label, line, status, payload, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (
                    ticket["ticket_no"], ticket["station"], ticket["group"],
                    float(ticket["line"]), ticket["status"],
                    json.dumps(ticket, ensure_ascii=False),
                    ticket["created_at"], ticket["updated_at"],
                ),
            )
            ticket["id"] = cur.lastrowid
            return ticket

    def update_ticket(self, ticket: dict[str, Any]) -> dict[str, Any]:
        ticket["updated_at"] = now_text()
        with closing(self.connect()) as db, db:
            db.execute(
                "UPDATE rt_followups SET status=?, payload=?, updated_at=? WHERE id=?",
                (ticket["status"], json.dumps(ticket, ensure_ascii=False), ticket["updated_at"], ticket["id"]),
            )
        return ticket

    def get_ticket(self, ticket_id: int) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM rt_followups WHERE id=?", (ticket_id,)).fetchone()
        return self._row_to_ticket(row) if row else None

    def get_ticket_by_no(self, ticket_no: str) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM rt_followups WHERE ticket_no=?", (ticket_no,)).fetchone()
        return self._row_to_ticket(row) if row else None

    def list_tickets(
        self,
        *,
        station: str | None = None,
        group: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM rt_followups WHERE 1=1"
        params: list[Any] = []
        if station:
            sql += " AND station = ?"
            params.append(station)
        if group:
            sql += " AND group_label = ?"
            params.append(group)
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY id DESC"
        with closing(self.connect()) as db:
            rows = db.execute(sql, params).fetchall()
        return [self._row_to_ticket(r) for r in rows]

    def next_ticket_no(self) -> str:
        with closing(self.connect()) as db:
            row = db.execute("SELECT COUNT(*) AS c FROM rt_followups").fetchone()
        return f"RT-FU-{today_text()}-{int(row['c']) + 1:04d}"

    # ── 复查（一笔申请唯一一笔） ───────────────────────────

    @staticmethod
    def _row_to_review(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "review_no": row["review_no"],
            "followup_id": row["followup_id"],
            "status": row["status"],
            "scope": json.loads(row["scope"]),
            "result": json.loads(row["result"] or "{}"),
            "history": json.loads(row["history"] or "[]"),
            "attempts": row["attempts"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def get_review(self, review_id: int) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM rt_reviews WHERE id=?", (review_id,)).fetchone()
        return self._row_to_review(row) if row else None

    def get_review_by_followup(self, followup_id: int) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT * FROM rt_reviews WHERE followup_id=?", (followup_id,)
            ).fetchone()
        return self._row_to_review(row) if row else None

    def insert_review(self, followup_id: int, scope: dict[str, Any]) -> dict[str, Any]:
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            count = db.execute("SELECT COUNT(*) AS c FROM rt_reviews").fetchone()["c"]
            review_no = f"RT-RV-{today_text()}-{count + 1:04d}"
            ts = now_text()
            cur = db.execute(
                "INSERT INTO rt_reviews (review_no, followup_id, status, scope, result, history, attempts,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (review_no, followup_id, "待复查", json.dumps(scope, ensure_ascii=False),
                 "{}", "[]", 0, ts, ts),
            )
            review_id = cur.lastrowid
        review = self.get_review(review_id)
        assert review is not None
        return review

    def update_review(self, review: dict[str, Any]) -> dict[str, Any]:
        review["updated_at"] = now_text()
        with closing(self.connect()) as db, db:
            db.execute(
                "UPDATE rt_reviews SET status=?, scope=?, result=?, history=?, attempts=?, updated_at=? WHERE id=?",
                (
                    review["status"], json.dumps(review["scope"], ensure_ascii=False),
                    json.dumps(review["result"], ensure_ascii=False),
                    json.dumps(review["history"], ensure_ascii=False),
                    int(review["attempts"]), review["updated_at"], review["id"],
                ),
            )
        return review


repository = FollowupRepository()


class RedTideFollowupService:
    """赤潮跟进单工作流（路由层只做参数转发，业务判断全在这里）。"""

    # 跟进单状态
    STATUS_PENDING_SUPPLEMENT = "待补件"
    STATUS_PENDING_ACCEPT = "待受理"
    STATUS_ACCEPTED = "已受理"
    STATUS_REVIEWING = "复查中"
    STATUS_REVIEW_PASSED = "复查通过"
    STATUS_REVIEW_FAILED = "复查失败"
    STATUS_REPORTED = "已上报"
    STATUS_REJECTED = "已驳回"

    # ── 判据组装 ───────────────────────────────────────────

    @staticmethod
    def _assessment_brief(assessment: dict[str, Any] | None) -> dict[str, Any] | None:
        if assessment is None:
            return None
        return {
            "station": assessment["station"],
            "group": assessment["group"],
            "sampled_at": assessment["sampled_at"],
            "event_key": assessment["event_key"],
            "assay_id": assessment["assay_id"],
            "assay_no": assessment["assay_no"],
            "nitrate": assessment["nitrate"],
            "phosphate": assessment["phosphate"],
            "ratio": assessment["ratio"],
            "ratio_text": assessment["ratio_text"],
            "line": assessment["line"],
            "complete": assessment["complete"],
            "missing": assessment["missing"],
            "hit": assessment["hit"],
            "verdict": assessment["verdict"],
            "reason": assessment["reason"],
            "same_station": assessment.get("same_station", True),
            "same_event": assessment.get("same_event", True),
            "corrected_fields": assessment.get("corrected_fields", []),
            "correction_count": assessment.get("correction_count", 0),
        }

    def board(self, station: str | None = None, line: float = 20.0) -> dict[str, Any]:
        """赤潮页判据看板：各组当前判据 + 已关联的最新跟进单。"""
        groups = PairCriterionEngine.list_groups(store, station=station or None, line=float(line))
        tickets = repository.list_tickets(station=station or None)
        latest_by_key: dict[tuple[str, str], dict[str, Any]] = {}
        for ticket in tickets:
            key = (ticket["station"], ticket["group"])
            if key not in latest_by_key or ticket["id"] > latest_by_key[key]["id"]:
                latest_by_key[key] = ticket
        items = []
        for g in groups:
            ticket = latest_by_key.get((g["station"], g["group"]))
            items.append({
                **self._assessment_brief(g),
                "latest_ticket": self._ticket_summary(ticket) if ticket else None,
            })
        # 有跟进单但化验已被（直接）改动导致组列表筛选不到时，也把单子带出来
        return {"items": items, "total": len(items), "line": float(line)}

    # ── 提交原跟进申请 ─────────────────────────────────────

    def apply(
        self,
        *,
        station: str,
        group: str,
        line: float = 20.0,
        applicant: str = "预警员",
        remark: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        station = (station or "").strip()
        group = (group or "").strip()
        if not station or not group:
            return None, "提交跟进申请必须指定站点和采样组（如 st_42 中午组）"
        line = float(line)

        current = PairCriterionEngine.evaluate(store, station, group, line, original=False)
        original = PairCriterionEngine.evaluate(store, station, group, line, original=True)
        if current is None and original is None:
            return None, f"未找到 {station} {group} 的营养盐化验记录，无法配对氮磷判据"

        # 申请依据 = 更正前的原判据；从未更正时与当前判据一致
        basis = original if original is not None and original["complete"] else current
        assert basis is not None
        missing = sorted(set(basis["missing"]) | set((current or {}).get("missing", [])))

        if not basis["complete"]:
            status = self.STATUS_PENDING_SUPPLEMENT
            eligible = False
            accept_reasons = [f"缺项化验：{'、'.join(basis['missing'])}，补齐前作为待补件继续办理"]
        elif basis["hit"]:
            status = self.STATUS_PENDING_ACCEPT
            eligible = True
            accept_reasons = [basis["reason"]]
        else:
            status = self.STATUS_PENDING_ACCEPT
            eligible = False
            accept_reasons = [f"原判据{basis['reason']}，未达到跟进线，不构成可受理跟进"]

        ts = now_text()
        ticket_no = repository.next_ticket_no()
        ticket: dict[str, Any] = {
            "ticket_no": ticket_no,
            "station": station,
            "group": group,
            "line": line,
            "status": status,
            "applicant": applicant or "预警员",
            "remark": remark or "",
            "criterion": "paired_nitrate_phosphate_ratio",
            "criterion_name": "成对营养盐氮磷比判据",
            "original_criterion": self._assessment_brief(original or current),
            "current_criterion": self._assessment_brief(current),
            "missing_assays": missing,
            "acceptance": {"eligible": eligible, "reasons": accept_reasons, "checked_at": ts},
            "review_id": None,
            "review_no": None,
            "red_tide_id": None,
            "red_tide_no": None,
            "reference_check": None,
            "timeline": [
                {"at": ts, "action": "提交跟进申请", "by": applicant or "预警员",
                 "note": remark or f"按{group}成对氮磷判据提交原跟进（跟进线 {line:g}）"}
            ],
            "created_at": ts,
            "updated_at": ts,
        }
        repository.insert_ticket(ticket)
        message = self._apply_message(ticket)
        return ticket, message

    @staticmethod
    def _apply_message(ticket: dict[str, Any]) -> str:
        if ticket["status"] == RedTideFollowupService.STATUS_PENDING_SUPPLEMENT:
            return (f"赤潮跟进单 {ticket['ticket_no']} 已登记为待补件："
                    f"{'、'.join(ticket['missing_assays'])} 待补，补齐化验后可继续受理")
        orig = ticket["original_criterion"] or {}
        cur = ticket["current_criterion"] or {}
        if ticket["acceptance"]["eligible"]:
            extra = ""
            if orig.get("correction_count"):
                extra = (f"；原报氮磷比 {orig.get('ratio_text')}（{orig.get('verdict')}），"
                         f"更正后当前氮磷比 {cur.get('ratio_text')}（{cur.get('verdict')}），"
                         "原判据已随申请冻结留痕")
            return f"赤潮跟进单 {ticket['ticket_no']} 已提交，原判据{orig.get('verdict')}，可受理{extra}"
        return f"赤潮跟进单 {ticket['ticket_no']} 已提交，但{ '；'.join(ticket['acceptance']['reasons'])}"

    # ── 查询 ───────────────────────────────────────────────

    @staticmethod
    def _ticket_summary(ticket: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": ticket["id"],
            "ticket_no": ticket["ticket_no"],
            "station": ticket["station"],
            "group": ticket["group"],
            "line": ticket["line"],
            "status": ticket["status"],
            "applicant": ticket.get("applicant"),
            "review_id": ticket.get("review_id"),
            "review_no": ticket.get("review_no"),
            "red_tide_id": ticket.get("red_tide_id"),
            "red_tide_no": ticket.get("red_tide_no"),
            "created_at": ticket.get("created_at"),
            "updated_at": ticket.get("updated_at"),
        }

    def list_tickets(self, *, station=None, group=None, status=None) -> dict[str, Any]:
        tickets = repository.list_tickets(station=station, group=group, status=status)
        return {"items": [self._ticket_summary(t) for t in tickets], "total": len(tickets)}

    def get_ticket(self, ticket_id: int) -> dict[str, Any] | None:
        ticket = repository.get_ticket(ticket_id)
        if ticket is None:
            return None
        review = repository.get_review_by_followup(ticket_id)
        ticket["review"] = review
        return ticket

    def get_by_no(self, ticket_no: str) -> dict[str, Any] | None:
        ticket = repository.get_ticket_by_no(ticket_no)
        if ticket is None:
            return None
        ticket["review"] = repository.get_review_by_followup(ticket["id"])
        return ticket

    # ── 状态流转 ───────────────────────────────────────────

    def _add_timeline(self, ticket: dict[str, Any], action: str, by: str, note: str = "") -> None:
        ticket.setdefault("timeline", []).append(
            {"at": now_text(), "action": action, "by": by or "值班员", "note": note}
        )

    def accept(self, ticket_id: int, *, operator: str = "值班员", remark: str = "") -> tuple[dict[str, Any] | None, str]:
        ticket = repository.get_ticket(ticket_id)
        if ticket is None:
            return None, f"赤潮跟进单 {ticket_id} 不存在"
        if ticket["status"] == self.STATUS_PENDING_SUPPLEMENT:
            return None, f"跟进单 {ticket['ticket_no']} 仍是待补件（{'、'.join(ticket['missing_assays'])}），补齐有效化验后才能受理"
        if ticket["status"] != self.STATUS_PENDING_ACCEPT:
            return None, f"跟进单 {ticket['ticket_no']} 当前状态为「{ticket['status']}」，不能受理"
        if not ticket.get("acceptance", {}).get("eligible"):
            return None, "原判据未达到跟进线，不予受理；如确需跟进请先核实判据"

        # 一笔原申请只能关联一笔复查：已存在则复用（理论上首受理时不存在）
        review = repository.get_review_by_followup(ticket["id"])
        reused = review is not None
        if review is None:
            orig = ticket["original_criterion"] or {}
            scope = {
                "criterion": "paired_nitrate_phosphate_ratio",
                "station": ticket["station"],
                "group": ticket["group"],
                "line": ticket["line"],
                "event_key": orig.get("event_key"),
                "sampled_at": orig.get("sampled_at"),
                "assay_ids": [orig.get("assay_id")] if orig.get("assay_id") is not None else [],
                "assay_nos": [orig.get("assay_no")] if orig.get("assay_no") else [],
                "analytes": ["硝酸盐浓度", "磷酸盐浓度"],
                "scope_text": (
                    f"{ticket['station']} {ticket['group']} 同站同次采样配对化验"
                    f"（化验号 {'、'.join(scope_assay_nos(orig))}），氮磷比跟进线 {ticket['line']:g}"
                ),
                "valid": True,
                "created_at": now_text(),
            }
            review = repository.insert_review(ticket["id"], scope)

        ticket["status"] = self.STATUS_ACCEPTED
        ticket["review_id"] = review["id"]
        ticket["review_no"] = review["review_no"]
        self._add_timeline(ticket, "受理跟进单", operator,
                           remark or f"受理并建立复查 {review['review_no']}" + ("（复用已有复查）" if reused else ""))
        repository.update_ticket(ticket)
        ticket["review"] = review
        return ticket, (f"跟进单 {ticket['ticket_no']} 已受理，复查单 {review['review_no']} 已建立"
                        + ("（原申请仅关联此一笔复查）" if not reused else "（复用原有关联复查）"))

    def reject(self, ticket_id: int, *, operator: str = "值班员", remark: str = "") -> tuple[dict[str, Any] | None, str]:
        ticket = repository.get_ticket(ticket_id)
        if ticket is None:
            return None, f"赤潮跟进单 {ticket_id} 不存在"
        if ticket["status"] not in (self.STATUS_PENDING_ACCEPT, self.STATUS_PENDING_SUPPLEMENT):
            return None, f"跟进单 {ticket['ticket_no']} 状态「{ticket['status']}」不可驳回"
        ticket["status"] = self.STATUS_REJECTED
        self._add_timeline(ticket, "驳回跟进单", operator, remark or "不符合受理条件")
        repository.update_ticket(ticket)
        return ticket, f"跟进单 {ticket['ticket_no']} 已驳回"

    def supplement(self, ticket_id: int, *, operator: str = "化验员", remark: str = "") -> tuple[dict[str, Any] | None, str]:
        """待补件补全后重新核对：缺项补齐且原判据达标 → 回到待受理；否则仍待补。"""
        ticket = repository.get_ticket(ticket_id)
        if ticket is None:
            return None, f"赤潮跟进单 {ticket_id} 不存在"
        current = PairCriterionEngine.evaluate(store, ticket["station"], ticket["group"], ticket["line"], original=False)
        original = PairCriterionEngine.evaluate(store, ticket["station"], ticket["group"], ticket["line"], original=True)
        ticket["current_criterion"] = self._assessment_brief(current)
        if original is not None:
            ticket["original_criterion"] = self._assessment_brief(original)
        missing = sorted(set((current or {}).get("missing", [])))
        ticket["missing_assays"] = missing
        if not missing and (current and current["complete"]):
            basis = original if original and original["complete"] and original["hit"] else current
            eligible = bool(basis and basis["complete"] and basis["hit"])
            ticket["acceptance"] = {
                "eligible": eligible,
                "reasons": [basis["reason"]] if basis else ["无判据"],
                "checked_at": now_text(),
            }
            if eligible:
                ticket["status"] = self.STATUS_PENDING_ACCEPT
                self._add_timeline(ticket, "补全化验", operator, remark or "缺项化验已补齐，重新判据达标，转为待受理")
                repository.update_ticket(ticket)
                return ticket, f"跟进单 {ticket['ticket_no']} 缺项已补齐，判据达标，可受理"
            ticket["status"] = self.STATUS_PENDING_ACCEPT
            self._add_timeline(ticket, "补全化验", operator, "缺项已补齐但氮磷比未达跟进线")
            repository.update_ticket(ticket)
            return ticket, f"跟进单 {ticket['ticket_no']} 化验已补齐，但判据未达跟进线"
        self._add_timeline(ticket, "核对补件", operator, remark or f"仍缺：{'、'.join(missing) or '无匹配化验'}")
        repository.update_ticket(ticket)
        return ticket, f"跟进单 {ticket['ticket_no']} 仍为待补件，缺少：{'、'.join(missing) or '匹配化验记录'}"

    # ── 复查执行 / 失败 / 重试（同一笔复查） ───────────────

    def _verify_scope(self, ticket: dict[str, Any], review: dict[str, Any]) -> dict[str, Any]:
        """核对复查范围与当前有效化验号：同站、同组、同次采样、化验号仍存在。"""
        scope = review["scope"]
        checks: list[dict[str, Any]] = []
        ok = True
        for assay_id in scope.get("assay_ids", []):
            row = store.find("nutrient_monitor", int(assay_id))
            if row is None:
                checks.append({"check": f"化验号 {assay_id}", "ok": False, "detail": "化验记录不存在或已归档"})
                ok = False
                continue
            station_ok = station_matches(row.get("监测站点"), scope.get("station"))
            group_ok = resolve_group(row) == scope.get("group")
            same_event = (not scope.get("event_key")) or event_key_of(row) == scope.get("event_key")
            assay_no_ok = assay_no_of(row) in scope.get("assay_nos", []) or assay_no_of(row) == f"NUT-{int(assay_id):04d}"
            item_ok = station_ok and group_ok and same_event and assay_no_ok
            ok = ok and item_ok
            checks.append({
                "check": f"化验 {assay_no_of(row)}（id={assay_id}）",
                "ok": item_ok,
                "detail": (f"站点 {row.get('监测站点')} 匹配={station_ok}；"
                          f"采样组 {resolve_group(row)} 匹配={group_ok}；"
                          f"同次采样={same_event}；化验号匹配={assay_no_ok}"),
            })
        # 范围必须与跟进单采用的化验号一致
        orig = ticket.get("original_criterion") or {}
        ticket_assay_nos = [orig.get("assay_no")] if orig.get("assay_no") else []
        scope_nos = scope.get("assay_nos", [])
        nos_match = sorted(ticket_assay_nos) == sorted(scope_nos)
        checks.append({"check": "跟进单采用化验号 ↔ 复查范围", "ok": nos_match,
                       "detail": f"跟进单={ticket_assay_nos}；复查范围={scope_nos}"})
        ok = ok and nos_match
        current = PairCriterionEngine.evaluate(
            store, ticket["station"], ticket["group"], ticket["line"], original=False)
        checks.append({
            "check": "本次有效判据（更正后当前值）",
            "ok": bool(current and current["complete"]),
            "detail": (f"氮磷比 {current['ratio_text']}（{current['verdict']}）"
                       if current and current["complete"]
                       else f"判据不完整：{'、'.join(current['missing']) if current else '无记录'}"),
        })
        return {"ok": ok, "checked_at": now_text(), "checks": checks,
                "current_criterion": self._assessment_brief(current)}

    def run_review(self, ticket_id: int, *, operator: str = "值班员", note: str = "") -> tuple[dict[str, Any] | None, str]:
        ticket = repository.get_ticket(ticket_id)
        if ticket is None:
            return None, f"赤潮跟进单 {ticket_id} 不存在"
        review = repository.get_review_by_followup(ticket_id)
        if review is None:
            return None, f"跟进单 {ticket['ticket_no']} 尚未受理，没有关联复查"
        verification = self._verify_scope(ticket, review)
        review["attempts"] = int(review.get("attempts", 0)) + 1
        review["result"] = verification
        if verification["ok"]:
            review["status"] = self.STATUS_REVIEW_PASSED
            ticket["status"] = self.STATUS_REVIEW_PASSED
            action = "执行复查" if review["attempts"] == 1 else "重试复查通过"
            msg = (f"复查 {review['review_no']} 第 {review['attempts']} 次核对通过："
                   "化验号、同站同次采样范围一致，复查范围有效")
        else:
            review["status"] = self.STATUS_REVIEW_FAILED
            ticket["status"] = self.STATUS_REVIEW_FAILED
            action = "复查未通过"
            problems = [c["detail"] for c in verification["checks"] if not c["ok"]]
            msg = f"复查 {review['review_no']} 第 {review['attempts']} 次核对失败：{'；'.join(problems)}"
        review["history"].append({
            "attempt": review["attempts"], "at": now_text(), "action": action,
            "by": operator or "值班员", "note": note or msg, "ok": verification["ok"],
        })
        repository.update_review(review)
        self._add_timeline(ticket, action, operator, note or msg)
        repository.update_ticket(ticket)
        ticket["review"] = review
        return ticket, msg

    def fail_review(self, ticket_id: int, *, operator: str = "值班员", remark: str = "") -> tuple[dict[str, Any] | None, str]:
        """人工标记本次复查失败（用于失败后重试流程）。"""
        ticket = repository.get_ticket(ticket_id)
        if ticket is None:
            return None, f"赤潮跟进单 {ticket_id} 不存在"
        review = repository.get_review_by_followup(ticket_id)
        if review is None:
            return None, f"跟进单 {ticket['ticket_no']} 尚未受理，没有关联复查"
        review["attempts"] = int(review.get("attempts", 0)) + 1
        review["status"] = self.STATUS_REVIEW_FAILED
        review["result"] = {"ok": False, "checked_at": now_text(),
                            "checks": [{"check": "人工判定复查失败", "ok": False, "detail": remark or "复查条件未满足"}]}
        review["history"].append({"attempt": review["attempts"], "at": now_text(),
                                 "action": "标记复查失败", "by": operator or "值班员",
                                 "note": remark or "复查失败，可重试", "ok": False})
        repository.update_review(review)
        ticket["status"] = self.STATUS_REVIEW_FAILED
        self._add_timeline(ticket, "复查失败", operator, remark or "复查失败，等待重试")
        repository.update_ticket(ticket)
        ticket["review"] = review
        return ticket, f"复查 {review['review_no']} 已标记失败；重试将沿用同一笔复查（不会新增复查单）"

    def retry_review(self, ticket_id: int, *, operator: str = "值班员", note: str = "") -> tuple[dict[str, Any] | None, str]:
        """失败后重试：仍关联原申请的同一笔复查。"""
        ticket = repository.get_ticket(ticket_id)
        if ticket is None:
            return None, f"赤潮跟进单 {ticket_id} 不存在"
        review = repository.get_review_by_followup(ticket_id)
        if review is None:
            return None, f"跟进单 {ticket['ticket_no']} 尚未受理，没有关联复查"
        if review["status"] != self.STATUS_REVIEW_FAILED:
            # 非失败状态也允许重新核对，但不会新建复查
            pass
        return self.run_review(ticket_id, operator=operator, note=note or "失败后重试同一笔复查")

    # ── 赤潮上报入口引用跟进单 ─────────────────────────────

    def report_from_ticket(
        self,
        ticket_id: int,
        report_values: dict[str, Any],
        *,
        operator: str = "预警员",
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str]:
        """在赤潮上报入口引用跟进单办理上报。

        核对：跟进单已受理且存在唯一复查、复查本次有效（通过）、
        跟进单采用的化验号与复查范围一致且化验仍属同站同次采样。
        核对通过后创建 red_tide_alert 记录并直接置为「已上报」。
        """
        ticket = repository.get_ticket(ticket_id)
        if ticket is None:
            return None, None, f"赤潮跟进单 {ticket_id} 不存在"
        review = repository.get_review_by_followup(ticket_id)
        if review is None:
            return None, None, f"跟进单 {ticket['ticket_no']} 尚未受理/无复查，不能引用上报"
        if review["status"] != self.STATUS_REVIEW_PASSED:
            return None, None, (f"跟进单 {ticket['ticket_no']} 的复查 {review['review_no']} "
                                f"当前为「{review['status']}」，本次复查范围无效，不能办理上报")
        check = self._verify_scope(ticket, review)
        if not check["ok"]:
            ticket["reference_check"] = check
            repository.update_ticket(ticket)
            return None, None, "引用核对未通过：化验号或复查范围不一致，不予上报"

        required = ["发生海域", "优势藻种", "藻密度"]
        missing = [f for f in required if not str(report_values.get(f) or "").strip()]
        if missing:
            return None, None, f"赤潮上报缺少必填字段：{'、'.join(missing)}"

        scope = review["scope"]
        link = {
            "ticket_id": ticket["id"],
            "ticket_no": ticket["ticket_no"],
            "review_id": review["id"],
            "review_no": review["review_no"],
            "assay_ids": scope.get("assay_ids", []),
            "assay_nos": scope.get("assay_nos", []),
            "scope_text": scope.get("scope_text", ""),
            "reference_check": check,
        }
        # 延迟导入避免服务注册表层面的循环依赖
        from app.services.red_tide_alert import RedTideAlertService

        alert_service = RedTideAlertService()
        alert, create_missing = alert_service.create_linked_report(report_values, link, operator=operator)
        if alert is None:
            return None, None, f"赤潮记录登记失败：缺少 {'、'.join(create_missing)}"

        ticket["status"] = self.STATUS_REPORTED
        ticket["red_tide_id"] = alert["id"]
        ticket["red_tide_no"] = f"赤潮记录#{alert['id']}"
        ticket["reference_check"] = check
        self._add_timeline(
            ticket, "引用跟进单上报赤潮", operator,
            f"已生成赤潮记录 id={alert['id']}（{alert.get('发生海域')} / {alert.get('优势藻种')}），"
            f"核对化验号 {'、'.join(link['assay_nos'])} 与复查范围一致",
        )
        repository.update_ticket(ticket)
        ticket["review"] = review
        return ticket, alert, (
            f"已引用跟进单 {ticket['ticket_no']} 完成赤潮上报：赤潮记录 {alert['id']}（状态：已上报）；"
            f"核对化验号 {'、'.join(link['assay_nos'])} 与有效复查 {review['review_no']} 范围一致"
        )


def scope_assay_nos(assessment: dict[str, Any]) -> list[str]:
    nos: list[str] = []
    for slot_key in ("nitrate", "phosphate"):
        slot = assessment.get(slot_key) or {}
        no = slot.get("assay_no")
        if no and no not in nos:
            nos.append(no)
    if assessment.get("assay_no") and assessment["assay_no"] not in nos:
        nos.append(assessment["assay_no"])
    return nos


def event_key_of(row: dict[str, Any]) -> str:
    from app.services.nutrient_pair import event_key
    return event_key(row)


def assay_no_of(row: dict[str, Any]) -> str:
    from app.services.nutrient_pair import assay_no
    return assay_no(row)


followup_service = RedTideFollowupService()
