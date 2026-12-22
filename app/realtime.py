from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta
from typing import Any

from . import db
from .rules import Finding, StoreRisk


MAX_ATTEMPTS = 3
LEVEL_RANK = {"normal": 0, "low": 1, "medium": 2, "high": 3, "severe": 4}


def alert_fingerprint(risk: StoreRisk) -> str:
    signature = {
        "level": risk.level,
        "score": risk.score,
        "rules": sorted(finding.rule for finding in risk.findings),
    }
    raw = json.dumps(signature, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:32]


def alert_key(
    risk: StoreRisk,
    fingerprint: str | None = None,
    cycle_id: str | None = None,
) -> str:
    digest = fingerprint or alert_fingerprint(risk)
    key = f"{risk.store_id}:{risk.report_date.isoformat()}:{risk.level}:{digest}"
    return f"{key}:{cycle_id}" if cycle_id else key


def _closure_type(risk: StoreRisk) -> str:
    rules = " ".join(finding.rule for finding in risk.findings)
    if "temperature" in rules:
        return "cold_chain_temperature"
    if "expiry" in rules or "batch" in rules:
        return "expiry"
    if "complaint" in rules:
        return "complaint"
    if "check" in rules:
        return "store_check"
    return "other"


def _ensure_open_closure(
    conn,
    *,
    alert_id: int,
    key: str,
    risk: StoreRisk,
    now: datetime,
) -> None:
    existing = db.fetch_one(
        conn,
        "SELECT id FROM alert_closures WHERE alert_id=%s ORDER BY id LIMIT 1",
        (alert_id,),
    )
    if existing:
        return
    level = risk.level if risk.level in {"medium", "high", "severe"} else "medium"
    closure_key = hashlib.sha256(
        f"realtime:{key}".encode("utf-8")
    ).hexdigest()
    evidence = {
        "realtime_level": risk.level,
        "score": risk.score,
        "findings": [
            {
                "rule": finding.rule,
                "level": finding.level,
                "title": finding.title,
            }
            for finding in risk.findings
        ],
    }
    db.execute(
        conn,
        """
        INSERT INTO alert_closures (
            closure_key, alert_id, alert_key, store_id, alert_type, alert_level,
            detected_at, closure_status, evidence_ref, evidence_json,
            data_source, quality_flags
        ) VALUES (
            %s, %s, %s, %s, %s, %s,
            %s, 'open', %s, %s,
            'real', %s
        )
        """,
        (
            closure_key,
            alert_id,
            key,
            risk.store_id,
            _closure_type(risk),
            level,
            now.replace(tzinfo=None),
            f"realtime_alerts:{alert_id}",
            json.dumps(evidence, ensure_ascii=False),
            json.dumps({"source": "scheduler"}, ensure_ascii=False),
        ),
    )


def claim_alert(conn, risk: StoreRisk, now: datetime, cycle_id: str | None = None) -> int | None:
    fingerprint = alert_fingerprint(risk)
    key = alert_key(risk, fingerprint, cycle_id)
    existing = db.fetch_one(
        conn,
        "SELECT id, status, attempts FROM realtime_alerts WHERE alert_key = %s FOR UPDATE",
        (key,),
    )
    if existing:
        _ensure_open_closure(
            conn,
            alert_id=int(existing["id"]),
            key=key,
            risk=risk,
            now=now,
        )
        if existing["status"] == "success":
            conn.commit()
            return None
        attempts = int(existing["attempts"] or 0)
        if attempts >= MAX_ATTEMPTS:
            conn.commit()
            return None
        alert_id = int(existing["id"])
        db.execute(
            conn,
            "UPDATE realtime_alerts SET status = 'sending', attempts = attempts + 1, "
            "last_attempt_at = %s, error = NULL WHERE id = %s",
            (now.replace(tzinfo=None), alert_id),
        )
        conn.commit()
        return alert_id

    alert_id, _ = db.execute(
        conn,
        "INSERT INTO realtime_alerts "
        "(alert_key, store_id, alert_date, level, fingerprint, status, attempts, last_attempt_at) "
        "VALUES (%s, %s, %s, %s, %s, 'sending', 1, %s)",
        (key, risk.store_id, risk.report_date, risk.level, fingerprint, now.replace(tzinfo=None)),
    )
    _ensure_open_closure(
        conn,
        alert_id=alert_id,
        key=key,
        risk=risk,
        now=now,
    )
    conn.commit()
    return alert_id


def finish_alert(
    conn,
    alert_id: int,
    status: str,
    message: str,
    payload_json: str | None,
    error: str | None,
    now: datetime,
) -> None:
    db.execute(
        conn,
        "UPDATE realtime_alerts SET status = %s, message = %s, payload_json = %s, error = %s, "
        "sent_at = CASE WHEN %s = 'success' THEN %s ELSE sent_at END WHERE id = %s",
        (status, message, payload_json, error, status, now.replace(tzinfo=None), alert_id),
    )
    conn.commit()


def recent_alerts(conn, limit: int = 10) -> list[dict[str, Any]]:
    return db.fetch_all(
        conn,
        "SELECT ra.*, s.name AS store_name, s.store_code FROM realtime_alerts ra "
        "JOIN stores s ON s.id = ra.store_id ORDER BY ra.id DESC LIMIT %s",
        (max(1, min(100, int(limit))),),
    )


def meets_min_level(level: str, min_level: str) -> bool:
    return LEVEL_RANK.get(level, 0) >= LEVEL_RANK.get(min_level, LEVEL_RANK["medium"])


def quiet_fingerprint(risk: StoreRisk) -> str:
    """静默窗口内按异常规则去重；同一门店同一组规则只保留最严重的一次。"""
    signature = sorted(finding.rule for finding in risk.findings) or [f"score:{risk.score}"]
    raw = json.dumps(signature, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:32]


def _risk_snapshot(risk: StoreRisk) -> str:
    payload = {
        "store_id": int(risk.store_id),
        "store_name": risk.store_name,
        "report_date": risk.report_date.isoformat(),
        "score": int(risk.score),
        "level": risk.level,
        "findings": [
            {
                "rule": finding.rule,
                "level": finding.level,
                "title": finding.title,
                "detail": finding.detail,
                "evidence": finding.evidence,
            }
            for finding in risk.findings
        ],
        "suggestions": list(risk.suggestions or []),
        "store_code": risk.store_code,
        "region": risk.region,
        "manager_name": risk.manager_name,
        "manager_open_id": risk.manager_open_id,
        "supervisor_name": risk.supervisor_name,
        "supervisor_open_id": risk.supervisor_open_id,
        "handling_status": risk.handling_status,
        "handling_note": risk.handling_note,
        "handler_name": risk.handler_name,
        "handled_at": risk.handled_at.isoformat() if risk.handled_at else None,
    }
    return json.dumps(payload, ensure_ascii=False, default=str)


def risk_from_quiet_row(row: dict[str, Any]) -> StoreRisk:
    payload = json.loads(row["risk_json"])
    report_date = row.get("alert_date") or payload.get("report_date")
    if isinstance(report_date, datetime):
        report_date = report_date.date()
    elif not isinstance(report_date, date):
        report_date = date.fromisoformat(str(report_date))
    handled_at = payload.get("handled_at")
    if isinstance(handled_at, str) and handled_at:
        try:
            handled_at = datetime.fromisoformat(handled_at)
        except ValueError:
            handled_at = None
    findings = [
        Finding(
            rule=str(item.get("rule", "")),
            level=str(item.get("level", "low")),
            title=str(item.get("title", "")),
            detail=str(item.get("detail", "")),
            evidence=item.get("evidence") or {},
        )
        for item in payload.get("findings", [])
    ]
    return StoreRisk(
        store_id=int(payload["store_id"]),
        store_name=str(payload.get("store_name", "")),
        report_date=report_date,
        score=int(payload.get("score", 0)),
        level=str(row.get("level") or payload.get("level", "low")),
        findings=findings,
        suggestions=[str(item) for item in payload.get("suggestions", [])],
        store_code=str(payload.get("store_code", "")),
        region=str(payload.get("region", "")),
        manager_name=str(payload.get("manager_name", "")),
        manager_open_id=str(payload.get("manager_open_id", "")),
        supervisor_name=str(payload.get("supervisor_name", "")),
        supervisor_open_id=str(payload.get("supervisor_open_id", "")),
        handling_status=str(payload.get("handling_status", "none")),
        handling_note=str(payload.get("handling_note", "")),
        handler_name=str(payload.get("handler_name", "")),
        handled_at=handled_at,
    )


def record_quiet_alerts(conn, window_key: str, risks: list[StoreRisk], now: datetime) -> int:
    """静默期只落库不发送；同一窗口、门店、日期、规则指纹只保留一条。"""
    recorded = 0
    for risk in risks:
        fingerprint = quiet_fingerprint(risk)
        existing = db.fetch_one(
            conn,
            "SELECT id, status, score FROM realtime_quiet_alerts "
            "WHERE window_key = %s AND store_id = %s AND alert_date = %s AND fingerprint = %s FOR UPDATE",
            (window_key, risk.store_id, risk.report_date, fingerprint),
        )
        snapshot = _risk_snapshot(risk)
        if existing:
            if existing["status"] != "success" and int(existing.get("score") or 0) < risk.score:
                db.execute(
                    conn,
                    "UPDATE realtime_quiet_alerts SET level = %s, score = %s, risk_json = %s, error = NULL "
                    "WHERE id = %s",
                    (risk.level, risk.score, snapshot, int(existing["id"])),
                )
                recorded += 1
            continue
        db.execute(
            conn,
            "INSERT INTO realtime_quiet_alerts "
            "(window_key, store_id, alert_date, level, score, fingerprint, status, attempts, risk_json) "
            "VALUES (%s, %s, %s, %s, %s, %s, 'pending', 0, %s)",
            (window_key, risk.store_id, risk.report_date, risk.level, risk.score, fingerprint, snapshot),
        )
        recorded += 1
    conn.commit()
    return recorded


def pending_quiet_alerts(conn, now: datetime) -> list[dict[str, Any]]:
    stale_before = now.replace(tzinfo=None) - timedelta(minutes=10)
    return db.fetch_all(
        conn,
        "SELECT * FROM realtime_quiet_alerts "
        "WHERE status = 'pending' OR (status = 'sending' AND (last_attempt_at IS NULL OR last_attempt_at < %s)) "
        "ORDER BY id",
        (stale_before,),
    )


def mark_quiet_sending(conn, alert_ids: list[int], now: datetime) -> None:
    if not alert_ids:
        return
    placeholders = ", ".join(["%s"] * len(alert_ids))
    db.execute(
        conn,
        f"UPDATE realtime_quiet_alerts SET status = 'sending', attempts = attempts + 1, "
        f"last_attempt_at = %s, error = NULL WHERE id IN ({placeholders})",
        (now.replace(tzinfo=None), *alert_ids),
    )
    conn.commit()


def finish_quiet_alerts(
    conn,
    alert_ids: list[int],
    status: str,
    message: str,
    payload_json: str | None,
    error: str | None,
    now: datetime,
) -> None:
    if not alert_ids:
        return
    placeholders = ", ".join(["%s"] * len(alert_ids))
    db.execute(
        conn,
        f"UPDATE realtime_quiet_alerts SET status = %s, message = %s, payload_json = %s, error = %s, "
        f"sent_at = CASE WHEN %s = 'success' THEN %s ELSE sent_at END WHERE id IN ({placeholders})",
        (status, message, payload_json, error, status, now.replace(tzinfo=None), *alert_ids),
    )
    conn.commit()


def count_pending_quiet(conn) -> int:
    return int(db.scalar(conn, "SELECT COUNT(*) FROM realtime_quiet_alerts WHERE status IN ('pending', 'sending')") or 0)


def has_pending_quiet(conn, now: datetime) -> bool:
    stale_before = now.replace(tzinfo=None) - timedelta(minutes=10)
    row = db.fetch_one(
        conn,
        "SELECT 1 AS pending FROM realtime_quiet_alerts "
        "WHERE status = 'pending' OR (status = 'sending' AND (last_attempt_at IS NULL OR last_attempt_at < %s)) "
        "LIMIT 1",
        (stale_before,),
    )
    return bool(row)
