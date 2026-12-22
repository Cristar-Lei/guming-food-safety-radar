from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta
from typing import Any

from . import db
from .regions import division_key, region_aliases, split_region_label


def seed_mock_closures(conn) -> int:
    store = db.fetch_one(
        conn,
        "SELECT id FROM stores WHERE status='active' "
        "ORDER BY CASE WHEN store_code='GM003' THEN 0 ELSE 1 END, id LIMIT 1",
    )
    if not store:
        return 0

    store_id = int(store["id"])
    db.execute(
        conn,
        "UPDATE alert_closures SET store_id=%s "
        "WHERE data_source='mock' AND alert_key LIKE 'p2-mock-alert-%%'",
        (store_id,),
    )
    base = datetime(2026, 12, 1, 8, 0, 0)
    types = (
        "cold_chain_temperature",
        "expiry",
        "store_check",
        "complaint",
    )
    levels = ("medium", "high", "severe")
    inserted = 0
    for index in range(12):
        detected = base + timedelta(days=index, hours=index % 4)
        assigned = detected + timedelta(minutes=15)
        handled = assigned + timedelta(minutes=35 + index * 3)
        closed = handled + timedelta(minutes=20)
        closure_key = hashlib.sha256(f"p2-mock-closure:{index:02d}".encode()).hexdigest()
        evidence = {
            "work_order": f"WO-P2-{index + 1:03d}",
            "summary": "mock operational closure evidence",
            "mock": True,
        }
        _, count = db.execute(
            conn,
            """
            INSERT INTO alert_closures (
                closure_key, alert_id, alert_key, store_id, device_id,
                alert_type, alert_level, detected_at, assigned_at, handled_at,
                closed_at, handler_name, handler_open_id, handler_role,
                action_taken, action_category, root_cause, closure_status,
                reviewer_name, reviewed_at, review_result, evidence_ref,
                evidence_json, data_source, quality_flags
            ) VALUES (
                %s, NULL, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, 'closed',
                %s, %s, 'accepted', %s,
                %s, 'mock', %s
            ) ON DUPLICATE KEY UPDATE id=id
            """,
            (
                closure_key,
                f"p2-mock-alert-{index + 1:02d}",
                store_id,
                f"device-{index % 4 + 1}",
                types[index % len(types)],
                levels[index % len(levels)],
                detected,
                assigned,
                handled,
                closed,
                "Mock Handler",
                "ou_mock_handler",
                "店长",
                "完成异常处置并复核",
                "process_fix",
                "mock root cause",
                "Mock Reviewer",
                closed + timedelta(minutes=5),
                f"mock-work-order:{index + 1}",
                json.dumps(evidence, ensure_ascii=False),
                json.dumps({"late_closure": index % 5 == 0}, ensure_ascii=False),
            ),
        )
        inserted += count
    conn.commit()
    return inserted


def _normalize_place(value: Any) -> str:
    text = str(value or "").strip().lower()
    text = text.removeprefix("奶茶门店")
    text = re.sub(r"[\s\-－—，。,.!?：:；;]+", "", text)
    text = re.sub(r"(?:特别行政区|自治区|自治州|地区|新区|省|市|区|县|旗|盟)", "", text)
    text = re.sub(r"(?:门店|店)$", "", text)
    return text


def _store_scope_ids(conn, params: dict[str, Any]) -> list[int] | None:
    requested_codes = {
        str(value).strip().upper()
        for value in params.get("store_ids") or []
        if str(value).strip()
    }
    normalized_codes = {
        value if value.startswith("GM") else f"GM{value.zfill(3)}"
        for value in requested_codes
    }
    requested_query = str(
        params.get("store_query")
        or params.get("location_query")
        or ""
    ).strip()
    has_explicit_scope = any(
        str(params.get(key) or "").strip()
        for key in ("macro", "province", "city", "district")
    )
    if not requested_codes and not requested_query and not has_explicit_scope:
        return None

    stores = db.fetch_all(
        conn,
        "SELECT id, store_code, name, region, city, address "
        "FROM stores WHERE status='active' ORDER BY id",
    )
    code_matches: set[int] = set()
    for store in stores:
        store_id = int(store["id"])
        code = str(store.get("store_code") or "").upper()
        if requested_codes and (
            code in requested_codes
            or code in normalized_codes
            or str(store_id) in requested_codes
        ):
            code_matches.add(store_id)
    if requested_codes:
        if not code_matches:
            return []
        stores = [store for store in stores if int(store["id"]) in code_matches]

    for key in ("macro", "province", "city", "district"):
        requested = division_key(params.get(key))
        if not requested:
            continue
        filtered = []
        for store in stores:
            parts = split_region_label(store.get("region"))
            if division_key(getattr(parts, key)) == requested:
                filtered.append(store)
        stores = filtered

    query = _normalize_place(requested_query)
    if not query:
        return [int(store["id"]) for store in stores]

    specific_matches: set[int] = set()
    scope_matches: set[int] = set()
    for store in stores:
        store_id = int(store["id"])
        city = str(store.get("city") or "")
        name = str(store.get("name") or "")
        specific_aliases = {
            store.get("store_code"),
            name,
            name.removeprefix("奶茶门店"),
            name.removeprefix(f"奶茶门店{city}"),
        }
        if any(
            alias and len(alias) >= 2 and alias in query
            for alias in (_normalize_place(value) for value in specific_aliases)
        ):
            specific_matches.add(store_id)

        parts = split_region_label(store.get("region"))
        aliases = set(region_aliases(store.get("region")))
        aliases.update(
            {
                parts.macro,
                parts.province,
                parts.city,
                parts.district,
                city,
            }
        )
        if any(
            alias and len(alias) >= 2 and alias in query
            for alias in (_normalize_place(value) for value in aliases)
        ):
            scope_matches.add(store_id)
    if specific_matches:
        return sorted(specific_matches)
    if scope_matches:
        return sorted(scope_matches)
    if not requested_codes and not has_explicit_scope:
        return None
    return []


def fetch_alert_closures(conn, params: dict[str, Any]) -> dict[str, Any]:
    selected_ids = _store_scope_ids(conn, params)
    days = max(1, min(int(params.get("days") or 6), 365))
    status = str(params.get("status") or "closed")
    data_source = str(params.get("data_source") or "mock")

    conditions = [
        "data_source=%s",
        "detected_at >= DATE_SUB(NOW(), INTERVAL %s DAY)",
        "detected_at <= NOW()",
    ]
    values: list[Any] = [data_source, days]
    if status != "all":
        conditions.insert(0, "closure_status=%s")
        values.insert(0, status)
    if selected_ids is not None:
        if not selected_ids:
            conditions.append("1=0")
        else:
            id_placeholders = ", ".join(["%s"] * len(selected_ids))
            conditions.append(f"store_id IN ({id_placeholders})")
            values.extend(selected_ids)

    records = db.fetch_all(
        conn,
        "SELECT v.*, s.store_code, s.name AS store_name, s.region, s.city, s.address "
        "FROM v_alert_closure_evidence v JOIN stores s ON s.id=v.store_id WHERE "
        + " AND ".join(
            condition
            if condition == "1=0" or "." in condition
            else f"v.{condition}"
            for condition in conditions
        )
        + " ORDER BY v.detected_at DESC, v.closure_key",
        tuple(values),
    )
    closed_minutes = [
        int(row["closure_duration_minutes"])
        for row in records
        if row.get("closure_duration_minutes") is not None
    ]
    by_type: dict[str, int] = {}
    by_level: dict[str, int] = {}
    for row in records:
        by_type[row["alert_type"]] = by_type.get(row["alert_type"], 0) + 1
        by_level[row["alert_level"]] = by_level.get(row["alert_level"], 0) + 1

    missing = []
    if selected_ids is not None:
        placeholders = ", ".join(["%s"] * len(selected_ids))
        if not selected_ids:
            placeholders = "NULL"
        missing = db.fetch_all(
            conn,
            "SELECT v.alert_key, v.closure_status, v.detected_at, "
            "s.store_code, s.name AS store_name FROM v_alert_closure_evidence v "
            "JOIN stores s ON s.id=v.store_id "
            f"WHERE v.closure_status<>'closed' AND v.store_id IN "
            f"({placeholders}) "
            "ORDER BY v.detected_at",
            tuple(selected_ids),
        )

    return {
        "records": records,
        "summary": {
            "count": len(records),
            "closed": sum(
                1 for row in records if row.get("closure_status") == "closed"
            ),
            "avg_closure_minutes": (
                round(sum(closed_minutes) / len(closed_minutes))
                if closed_minutes
                else None
            ),
            "by_type": by_type,
            "by_level": by_level,
        },
        "missing": missing,
        "scope": {
            "store_ids": selected_ids,
            "matched_store_count": (
                len(selected_ids) if selected_ids is not None else None
            ),
        },
        "evidence_ref": {
            "artifact_id": f"radar:alert-closures:{data_source}:{days}d",
            "locator": "v_alert_closure_evidence",
        },
        "data_source": data_source,
        "generated_at": datetime.now().astimezone().isoformat(),
    }
