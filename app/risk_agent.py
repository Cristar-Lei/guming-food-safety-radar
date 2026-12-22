from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Iterable

from . import db
from .config import APP_TIMEZONE
from .rules import (
    Batch,
    Check,
    Complaint,
    Finding,
    Reading,
    Report,
    StoreRisk,
    analyze_store_data,
)


def _as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _as_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    if isinstance(value, Decimal):
        return float(value)
    return float(value)


def resolve_report_date(conn, preferred: date | None = None) -> date:
    if preferred is not None:
        return preferred
    latest = db.scalar(conn, "SELECT MAX(recorded_at) AS latest FROM iot_readings")
    if latest is None:
        return datetime.now(APP_TIMEZONE).date()
    return min(_as_date(latest), datetime.now(APP_TIMEZONE).date())


def daily_report_date(now: datetime | None = None) -> date:
    """日报固定复盘昨天，不使用数据库里“最新一条读数”的日期。"""
    current = now or datetime.now(APP_TIMEZONE)
    return current.date() - timedelta(days=1)


def realtime_report_date(now: datetime | None = None) -> date:
    """实时告警只看当天数据；历史日期只允许通过显式参数查询。"""
    current = now or datetime.now(APP_TIMEZONE)
    return current.date()


def latest_data_date(conn) -> date | None:
    latest = db.scalar(conn, "SELECT MAX(recorded_at) AS latest FROM iot_readings")
    return None if latest is None else _as_date(latest)


def has_data_for_date(conn, report_date: date) -> bool:
    start = datetime.combine(report_date, time.min)
    end = start + timedelta(days=1)
    return bool(
        db.scalar(
            conn,
            "SELECT 1 FROM iot_readings WHERE recorded_at >= %s AND recorded_at < %s LIMIT 1",
            (start, end),
        )
    )


def load_store_data(conn, store_id: int, report_date: date) -> dict[str, list[Any]]:
    start = datetime.combine(report_date, time.min)
    end = start + timedelta(days=1)
    readings = [
        Reading(
            recorded_at=row["recorded_at"],
            temperature_c=_as_float(row["temperature_c"]),
            status=str(row["status"] or "online"),
        )
        for row in db.fetch_all(
            conn,
            "SELECT recorded_at, temperature_c, status FROM iot_readings "
            "WHERE store_id = %s AND recorded_at >= %s AND recorded_at < %s ORDER BY recorded_at",
            (store_id, start, end),
        )
    ]
    batches = [
        Batch(
            batch_id=str(row["batch_id"]),
            sku=str(row["sku"]),
            product_name=str(row["product_name"]),
            expiry_at=row["expiry_at"],
            stock_qty=_as_float(row["stock_qty"]),
            unit=str(row["unit"]),
            status=str(row["status"]),
        )
        for row in db.fetch_all(
            conn,
            "SELECT batch_id, sku, product_name, expiry_at, stock_qty, unit, status "
            "FROM inventory_batches WHERE store_id = %s AND status = 'in_stock' AND stock_qty > 0 "
            "AND received_at < %s",
            (store_id, end),
        )
    ]
    checks = [
        Check(
            check_date=_as_date(row["check_date"]),
            check_item=str(row["check_item"]),
            completed=bool(row["completed"]),
        )
        for row in db.fetch_all(
            conn,
            "SELECT check_date, check_item, completed FROM store_checks "
            "WHERE store_id = %s AND check_date = %s",
            (store_id, report_date),
        )
    ]
    complaints = [
        Complaint(
            complaint_date=_as_date(row["complaint_date"]),
            complaint_type=str(row["complaint_type"]),
            count=int(row["count"] or 0),
            refund_amount=_as_float(row["refund_amount"]),
            summary=str(row["summary"] or ""),
        )
        for row in db.fetch_all(
            conn,
            "SELECT complaint_date, complaint_type, count, refund_amount, summary FROM after_sales "
            "WHERE store_id = %s AND complaint_date = %s",
            (store_id, report_date),
        )
    ]
    return {"readings": readings, "batches": batches, "checks": checks, "complaints": complaints}


def analyze_store(conn, store: dict[str, Any], report_date: date) -> StoreRisk:
    data = load_store_data(conn, int(store["id"]), report_date)
    risk = analyze_store_data(
        store,
        data["readings"],
        data["batches"],
        data["checks"],
        data["complaints"],
        report_date,
    )
    handling = db.fetch_one(
        conn,
        "SELECT status, handler_name, note, handled_at FROM risk_handling "
        "WHERE store_id = %s AND handling_date = %s",
        (risk.store_id, report_date),
    )
    if handling:
        risk.handling_status = str(handling.get("status") or "pending")
        risk.handler_name = str(handling.get("handler_name") or "")
        risk.handling_note = str(handling.get("note") or "")
        risk.handled_at = handling.get("handled_at")
    return risk


def _upsert_risk(conn, risk: StoreRisk) -> None:
    reasons = json.dumps([asdict(finding) for finding in risk.findings], ensure_ascii=False)
    evidence = json.dumps({finding.rule: finding.evidence for finding in risk.findings}, ensure_ascii=False)
    suggestions = json.dumps(risk.suggestions, ensure_ascii=False)
    db.execute(
        conn,
        "INSERT INTO risk_scores (store_id, score_date, level, score, reasons, evidence, suggestions) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s) "
        "ON DUPLICATE KEY UPDATE "
        "ai_suggestions = IF(reasons <> VALUES(reasons) OR evidence <> VALUES(evidence) "
        "OR suggestions <> VALUES(suggestions), NULL, ai_suggestions), "
        "ai_analysis = IF(reasons <> VALUES(reasons) OR evidence <> VALUES(evidence) "
        "OR suggestions <> VALUES(suggestions), NULL, ai_analysis), "
        "ai_summary = IF(reasons <> VALUES(reasons) OR evidence <> VALUES(evidence) "
        "OR suggestions <> VALUES(suggestions), NULL, ai_summary), "
        "ai_source = IF(reasons <> VALUES(reasons) OR evidence <> VALUES(evidence) "
        "OR suggestions <> VALUES(suggestions), '', ai_source), "
        "ai_kind = IF(reasons <> VALUES(reasons) OR evidence <> VALUES(evidence) "
        "OR suggestions <> VALUES(suggestions), '', ai_kind), "
        "ai_level = IF(reasons <> VALUES(reasons) OR evidence <> VALUES(evidence) "
        "OR suggestions <> VALUES(suggestions), '', ai_level), "
        "ai_score = IF(reasons <> VALUES(reasons) OR evidence <> VALUES(evidence) "
        "OR suggestions <> VALUES(suggestions), NULL, ai_score), "
        "ai_updated_at = IF(reasons <> VALUES(reasons) OR evidence <> VALUES(evidence) "
        "OR suggestions <> VALUES(suggestions), NULL, ai_updated_at), "
        "level = VALUES(level), score = VALUES(score), "
        "reasons = VALUES(reasons), evidence = VALUES(evidence), suggestions = VALUES(suggestions)",
        (risk.store_id, risk.report_date, risk.level, risk.score, reasons, evidence, suggestions),
    )


def save_ai_insight(
    conn,
    store_id: int,
    score_date: date,
    advice: Iterable[str] | None,
    analysis: str,
    summary: str,
    source: str,
    kind: str,
    level: str = "",
    score: int = 0,
) -> None:
    """把 AI/回退建议持久化到风险记录，供风险面板详情查看。"""
    items = [str(item).strip() for item in (advice or []) if str(item).strip()]
    db.execute(
        conn,
        "UPDATE risk_scores SET ai_suggestions = %s, ai_analysis = %s, ai_summary = %s, "
        "ai_source = %s, ai_kind = %s, ai_level = %s, ai_score = %s, ai_updated_at = %s "
        "WHERE store_id = %s AND score_date = %s",
        (
            json.dumps(items, ensure_ascii=False),
            " ".join(str(analysis or "").split()).strip(),
            summary or "",
            source or "",
            kind or "",
            level or "",
            int(score or 0),
            datetime.now(APP_TIMEZONE).replace(tzinfo=None),
            store_id,
            score_date,
        ),
    )


def analyze_all(conn, report_date: date | None = None) -> tuple[date, list[StoreRisk]]:
    target_date = resolve_report_date(conn, report_date)
    stores = db.fetch_all(conn, "SELECT * FROM stores WHERE status = 'active' ORDER BY id")
    risks: list[StoreRisk] = []
    for store in stores:
        risk = analyze_store(conn, store, target_date)
        _upsert_risk(conn, risk)
        risks.append(risk)
    conn.commit()
    return target_date, risks


def _load_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _row_to_risk(row: dict[str, Any]) -> StoreRisk:
    reasons = _load_json(row.get("reasons"), [])
    findings = [
        Finding(
            rule=str(item.get("rule", "")),
            level=str(item.get("level", "low")),
            title=str(item.get("title", "")),
            detail=str(item.get("detail", "")),
            evidence=item.get("evidence") or {},
        )
        for item in reasons
    ]
    return StoreRisk(
        store_id=int(row["store_id"]),
        store_name=str(row["store_name"]),
        report_date=_as_date(row["score_date"]),
        score=int(row["score"]),
        level=str(row["level"]),
        findings=findings,
        suggestions=_load_json(row.get("suggestions"), []),
        store_code=str(row.get("store_code", "")),
        region=str(row.get("region", "")),
        manager_name=str(row.get("manager_name", "")),
        manager_open_id=str(row.get("manager_open_id", "")),
        supervisor_name=str(row.get("supervisor_name", "")),
        supervisor_open_id=str(row.get("supervisor_open_id", "")),
        handling_status=str(row.get("handling_status") or "none"),
        handling_note=str(row.get("handling_note") or ""),
        handler_name=str(row.get("handler_name") or ""),
        handled_at=row.get("handled_at"),
    )


def build_report(conn, report_date: date | None = None, top_n: int = 5) -> Report:
    target_date = resolve_report_date(conn, report_date)
    rows = db.fetch_all(
        conn,
        "SELECT rs.store_id, rs.score_date, rs.level, rs.score, rs.reasons, rs.suggestions, "
        "s.store_code, s.name AS store_name, s.region, s.manager_name, s.manager_open_id, "
        "s.supervisor_name, s.supervisor_open_id, "
        "COALESCE(rh.status, 'none') AS handling_status, rh.note AS handling_note, "
        "rh.handler_name, rh.handled_at "
        "FROM risk_scores rs JOIN stores s ON s.id = rs.store_id "
        "LEFT JOIN risk_handling rh ON rh.store_id = rs.store_id AND rh.handling_date = rs.score_date "
        "WHERE rs.score_date = %s AND s.status = 'active' ORDER BY rs.score DESC, s.id ASC",
        (target_date,),
    )
    risks = [_row_to_risk(row) for row in rows]
    counts = {"normal": 0, "low": 0, "medium": 0, "high": 0, "severe": 0}
    for risk in risks:
        counts[risk.level] = counts.get(risk.level, 0) + 1
    top = [risk for risk in risks if risk.level != "normal"][: max(1, top_n)]
    total_stores = int(db.scalar(conn, "SELECT COUNT(*) FROM stores WHERE status = 'active'") or 0)
    return Report(
        report_date=target_date,
        total_stores=total_stores,
        counts=counts,
        top_risks=top,
        generated_at=datetime.now(APP_TIMEZONE),
    )


def load_risks_by_ids(conn, risk_ids: Iterable[int]) -> list[StoreRisk]:
    ids = [int(risk_id) for risk_id in risk_ids]
    if not ids:
        return []
    placeholders = ", ".join(["%s"] * len(ids))
    rows = db.fetch_all(
        conn,
        "SELECT rs.id, rs.store_id, rs.score_date, rs.level, rs.score, rs.reasons, rs.suggestions, "
        "s.store_code, s.name AS store_name, s.region, s.manager_name, s.manager_open_id, "
        "s.supervisor_name, s.supervisor_open_id, "
        "COALESCE(rh.status, 'none') AS handling_status, rh.note AS handling_note, "
        "rh.handler_name, rh.handled_at "
        "FROM risk_scores rs JOIN stores s ON s.id = rs.store_id "
        "LEFT JOIN risk_handling rh ON rh.store_id = rs.store_id AND rh.handling_date = rs.score_date "
        f"WHERE rs.id IN ({placeholders}) ORDER BY rs.score DESC, rs.id ASC",
        tuple(ids),
    )
    return [_row_to_risk(row) for row in rows]


def refresh_report(conn, report_date: date | None = None, top_n: int = 5) -> Report:
    target_date, _ = analyze_all(conn, report_date)
    return build_report(conn, target_date, top_n)


def report_staleness_days(conn, report_date: date | None = None) -> int:
    target_date = resolve_report_date(conn, report_date)
    return max(0, (datetime.now(APP_TIMEZONE).date() - target_date).days)
