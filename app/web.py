from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, is_dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

import pymysql
from flask import Flask, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for

from . import agent, alert_closures, charts, chat_archive, db, feishu, quiet_hours, realtime, recipients, regions, risk_agent, schedule_logic, scheduler as scheduler_module, seed, settings
from .card import build_todo_card, build_todo_text
from .config import APP_TIMEZONE, app_secret_key
from .rules import HANDLING_LABELS, RISK_LABELS, RISK_LEVEL_ORDER


TABLE_LABELS = {
    "stores": "门店",
    "iot_readings": "IoT 温度读数",
    "inventory_batches": "库存批次",
    "store_checks": "门店点检",
    "after_sales": "售后投诉",
    "risk_handling": "风险处理记录",
    "risk_scores": "风险评分",
    "push_schedules": "每日推送计划",
    "push_runs": "推送记录",
    "push_recipients": "区域负责人",
    "feishu_group_members": "飞书群成员目录",
    "realtime_alerts": "实时告警",
    "realtime_quiet_alerts": "静默时段告警暂存",
    "chat_archive_runs": "聊天归档记录",
    "simulation_ticks": "数据采集心跳",
}

STORE_SCOPED_TABLES = {
    "iot_readings",
    "inventory_batches",
    "store_checks",
    "after_sales",
    "risk_handling",
    "risk_scores",
    "realtime_alerts",
    "realtime_quiet_alerts",
}


def _jsonable(value: Any) -> Any:
    if is_dataclass(value):
        return _jsonable(asdict(value))
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        total = int(value.total_seconds()) % 86400
        return f"{total // 3600:02d}:{(total % 3600) // 60:02d}"
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _report_payload(report) -> dict[str, Any]:
    return {
        "report_date": report.report_date.isoformat(),
        "total_stores": report.total_stores,
        "counts": report.counts,
        "generated_at": report.generated_at.isoformat(),
        "top_risks": [_jsonable(risk) for risk in report.top_risks],
    }


def _format_dt(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, timedelta):
        total = int(value.total_seconds()) % 86400
        return f"{total // 3600:02d}:{(total % 3600) // 60:02d}"
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _load_json_value(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _json_pretty(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, indent=2)
    text = str(value)
    try:
        return json.dumps(json.loads(text), ensure_ascii=False, indent=2)
    except ValueError:
        return text


_FINDING_CITATION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "temperature": ("温度", "温控", "冷藏", "冰箱", "超温", "°c", "℃"),
    "expiry": ("临期", "过期", "效期", "保质期"),
    "check": ("点检", "漏检", "未完成", "补做", "记录缺失"),
    "complaint": ("投诉", "售后", "退款", "发酸", "异物", "变质", "腹泻", "呕吐", "腹痛", "异味"),
    "data": ("离线", "在线率", "断线", "监测缺失", "数据缺失"),
}


def _finding_category(rule: str) -> str:
    for category in _FINDING_CITATION_KEYWORDS:
        if rule.startswith(category):
            return category
    return ""


_NUMBER_PREFIX_RE = re.compile(r"^\s*(?:\d+\s*[.、)）]|[-•·])\s*")


def _split_numbered_items(value: Any) -> list[str]:
    """把 AI 文本按换行、分号或句号拆成可编号的条目。"""
    if isinstance(value, (list, tuple)):
        candidates = [str(item or "") for item in value]
    else:
        text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
        candidates = []
        for line in text.splitlines():
            for part in line.replace("；", "\n").replace(";", "\n").replace("。", "。\n").splitlines():
                if part.strip():
                    candidates.append(part)
    items: list[str] = []
    for candidate in candidates:
        text = " ".join(candidate.split()).strip()
        text = _NUMBER_PREFIX_RE.sub("", text).strip().rstrip("；;。").strip()
        if text and text not in items:
            items.append(text)
    return items


def _cited_findings(analysis: str | None, findings: Any) -> list[dict[str, Any]]:
    """只保留 AI 异常分析中实际引用到的规则证据。"""
    text = str(analysis or "").strip().casefold()
    if not text:
        return []
    cited: list[dict[str, Any]] = []
    for finding in findings or []:
        if not isinstance(finding, dict):
            continue
        rule = str(finding.get("rule") or "")
        if rule == "cross_signal":
            continue
        title = str(finding.get("title") or "").strip()
        detail = str(finding.get("detail") or "").strip()
        if (title and title.casefold() in text) or (detail and detail.casefold() in text):
            cited.append(finding)
            continue
        keywords = _FINDING_CITATION_KEYWORDS.get(_finding_category(rule), ())
        if any(keyword.casefold() in text for keyword in keywords):
            cited.append(finding)
    return cited


def _clamp_int(raw: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def _group_rows_by_city(rows: list[dict[str, Any]], label_key: str) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        label = str(row.get(label_key) or "").strip()
        parts = regions.split_region_label(label)
        key = regions.city_scope_label(label) or parts.label or label or "未分区"
        group = grouped.setdefault(
            key,
            {
                "key": key,
                "macro": parts.macro,
                "province": parts.province,
                "city": parts.city,
                "macro_label": regions.display_part(parts.macro, 0) or "未分区",
                "province_label": regions.display_part(parts.province, 1),
                "city_label": regions.display_part(parts.city, 2) if parts.city else "未识别城市",
                "rows": [],
            },
        )
        group["rows"].append(row)
    result = list(grouped.values())
    for group in result:
        group["rows"].sort(key=lambda item: (str(item.get("region") or ""), int(item.get("id") or 0)))
    result.sort(key=lambda group: (group["macro"], group["province"], group["city"], group["key"]))
    return result


def _scope_rows(rows: list[dict[str, Any]], label_key: str, macro: str, city: str) -> list[dict[str, Any]]:
    return [
        row
        for row in rows
        if regions.in_scope(str(row.get(label_key) or ""), macro, city)
    ]


def _set_secret_setting(conn, key: str, raw: str) -> None:
    value = (raw or "").strip()
    if value == "__CLEAR__":
        settings.set_setting(conn, key, "")
    elif value:
        settings.set_setting(conn, key, value)


def _get_conn():
    return g.conn


def _scheduler_status() -> dict[str, Any]:
    scheduler = current_app.extensions.get("scheduler")
    if scheduler is None:
        return {"running": False, "interval_seconds": 0, "last_tick_at": None, "last_error": None}
    return scheduler.status()


def _insight_worker_status() -> dict[str, Any]:
    worker = current_app.extensions.get("insight_worker")
    if worker is None:
        return {
            "running": False,
            "interval_seconds": 0,
            "last_tick_at": None,
            "last_error": None,
            "last_generated": 0,
            "pending": 0,
        }
    return worker.status()


def _simulator_status() -> dict[str, Any]:
    simulator = current_app.extensions.get("simulator")
    if simulator is None:
        return {
            "enabled": False,
            "running": False,
            "interval_seconds": 0,
            "last_tick_at": None,
            "last_error": None,
            "last_result": None,
        }
    return simulator.status()


def _report_date_or_latest(conn, raw: str | None = None, daily_default: bool = False) -> date:
    if raw:
        try:
            return date.fromisoformat(raw)
        except ValueError:
            pass
    return risk_agent.daily_report_date() if daily_default else risk_agent.resolve_report_date(conn)


def _primary_daily_schedule(conn) -> dict[str, Any] | None:
    return db.fetch_one(
        conn,
        "SELECT ps.*, (SELECT MAX(started_at) FROM push_runs pr WHERE pr.schedule_id = ps.id) AS last_run_at "
        "FROM push_schedules ps ORDER BY ps.enabled DESC, ps.id ASC LIMIT 1",
    )


def _save_primary_daily_schedule(conn, time_of_day: time, enabled: int) -> None:
    """设置页只维护一个每日推送计划，旧版多余计划会被合并移除。"""
    current = db.fetch_one(conn, "SELECT id FROM push_schedules ORDER BY enabled DESC, id ASC LIMIT 1")
    if current:
        db.execute(conn, "DELETE FROM push_schedules WHERE id <> %s", (int(current["id"]),))
        db.execute(
            conn,
            "UPDATE push_schedules SET name=%s, time_of_day=%s, enabled=%s WHERE id=%s",
            ("每日城市食安日报", time_of_day, enabled, int(current["id"])),
        )
        return
    db.execute(
        conn,
        "INSERT INTO push_schedules (name, time_of_day, enabled) VALUES (%s, %s, %s)",
        ("每日城市食安日报", time_of_day, enabled),
    )


def create_app() -> Flask:
    app = Flask(__name__)
    app.secret_key = app_secret_key()

    app.jinja_env.filters["dt"] = _format_dt
    app.jinja_env.filters["jsonpretty"] = _json_pretty
    app.jinja_env.filters["mask"] = feishu.mask_secret
    app.jinja_env.filters["risk_label"] = lambda value: RISK_LABELS.get(str(value), str(value))
    app.jinja_env.filters["time_text"] = schedule_logic.time_text
    app.jinja_env.filters["duration"] = settings.format_interval
    app.jinja_env.filters["split_items"] = _split_numbered_items

    @app.before_request
    def open_connection() -> None:
        if request.endpoint == "static":
            return
        g.conn = db.connect()

    @app.teardown_appcontext
    def close_connection(_error=None) -> None:
        conn = g.pop("conn", None)
        if conn is not None:
            conn.close()

    @app.route("/")
    def dashboard():
        conn = _get_conn()
        if int(db.scalar(conn, "SELECT COUNT(*) FROM stores") or 0) == 0:
            seed.ensure_seed()
            conn.commit()
        report_date = risk_agent.resolve_report_date(conn)
        risk_agent.analyze_all(conn, report_date)
        top_n = settings.get_int_setting(conn, "report_top_n", 5)
        report = risk_agent.build_report(conn, report_date, top_n)
        stats = {
            "stores": int(db.scalar(conn, "SELECT COUNT(*) FROM stores") or 0),
            "readings": int(db.scalar(conn, "SELECT COUNT(*) FROM iot_readings") or 0),
            "batches": int(db.scalar(conn, "SELECT COUNT(*) FROM inventory_batches") or 0),
            "complaints": int(db.scalar(conn, "SELECT COUNT(*) FROM after_sales") or 0),
        }
        runs = db.fetch_all(conn, "SELECT * FROM push_runs ORDER BY id DESC LIMIT 8")
        feishu_status = settings.get_feishu_status(conn)
        realtime_enabled = bool(settings.get_int_setting(conn, "realtime_enabled", 1))
        realtime_interval = settings.get_realtime_interval_seconds(conn)
        realtime_quiet_interval = settings.get_realtime_quiet_interval_seconds(conn)
        quiet_enabled = settings.get_setting(conn, "realtime_quiet_enabled", "0") == "1"
        quiet_start = settings.get_setting(conn, "realtime_quiet_start", "22:00")
        quiet_end = settings.get_setting(conn, "realtime_quiet_end", "08:00")
        quiet_active = (
            quiet_hours.active_window(datetime.now(APP_TIMEZONE), quiet_start, quiet_end)
            if quiet_enabled
            else None
        )
        quiet_pending_count = realtime.count_pending_quiet(conn)
        recent_alerts = realtime.recent_alerts(conn, 6)
        simulator_status = _simulator_status()
        region_issue_count = sum(
            1
            for row in db.fetch_all(conn, "SELECT region FROM stores WHERE status = 'active'")
            if regions.region_issues(row["region"])
        )
        return render_template(
            "dashboard.html",
            report=report,
            stats=stats,
            dashboard_charts=charts.dashboard_charts(conn, report_date, report.counts),
            runs=runs,
            feishu_status=feishu_status,
            realtime_enabled=realtime_enabled,
            realtime_interval=realtime_interval,
            realtime_quiet_interval=realtime_quiet_interval,
            quiet_enabled=quiet_enabled,
            quiet_start=quiet_start,
            quiet_end=quiet_end,
            quiet_active=quiet_active,
            quiet_pending_count=quiet_pending_count,
            recent_alerts=recent_alerts,
            simulator_status=simulator_status,
            region_issue_count=region_issue_count,
            staleness_days=risk_agent.report_staleness_days(conn, report_date),
        )

    @app.route("/healthz")
    def healthz():
        conn = _get_conn()
        db.scalar(conn, "SELECT 1")
        feishu_status = settings.get_feishu_status(conn)
        agent_status = settings.get_agent_status(conn)
        return jsonify(
            {
                "ok": True,
                "timezone": str(APP_TIMEZONE),
                "now": datetime.now(APP_TIMEZONE).isoformat(),
                "stores": int(db.scalar(conn, "SELECT COUNT(*) FROM stores") or 0),
                "readings": int(db.scalar(conn, "SELECT COUNT(*) FROM iot_readings") or 0),
                "scheduler": _scheduler_status(),
                "simulator": _simulator_status(),
                "insight_worker": _insight_worker_status(),
                "feishu": {
                    "send_mode": feishu_status["mode"],
                    "target_mode": feishu_status["target_mode"],
                    "configured": feishu_status["configured"],
                    "error": feishu_status["error"],
                },
                "agent": {
                    "enabled": agent_status["enabled"],
                    "configured": agent_status["configured"],
                    "model": agent_status["model"],
                    "workspace": agent_status["workspace"],
                },
            }
        )

    @app.route("/api/report")
    def api_report():
        conn = _get_conn()
        report_date = _report_date_or_latest(conn, request.args.get("date"))
        risk_agent.analyze_all(conn, report_date)
        top_n = settings.get_int_setting(conn, "report_top_n", 5)
        report = risk_agent.build_report(conn, report_date, top_n)
        return jsonify(_report_payload(report))

    @app.post("/api/collab/fetch-alert-closures")
    def api_collab_fetch_alert_closures():
        payload = request.get_json(silent=True) or {}
        params = payload.get("params") if isinstance(payload.get("params"), dict) else payload
        return jsonify(alert_closures.fetch_alert_closures(_get_conn(), params))

    @app.route("/admin/preview")
    def preview():
        conn = _get_conn()
        report_date = _report_date_or_latest(conn, request.args.get("date"), daily_default=True)
        report_date, all_risks = risk_agent.analyze_all(conn, report_date)
        report = risk_agent.build_report(conn, report_date, top_n=1000)
        groups = recipients.group_risks(conn, all_risks, include_normal=True)
        items = []
        for group in groups:
            insight = agent.stored_insight(
                conn,
                group.risks,
                report.report_date,
                kind="daily",
                region=group.display_name,
            )
            items.append(
                {
                    "recipient": group.display_name,
                    "region": group.region,
                    "open_id": group.open_id,
                    "open_ids": group.open_ids,
                    "manager_names": group.manager_names,
                    "risks": group.risks,
                    "insight": insight,
                    "text": build_todo_text(
                        group.display_name,
                        group.risks,
                        report.report_date,
                        report.generated_at,
                        group.open_id,
                        region=group.region,
                        insight=insight,
                        fallback_open_ids=group.open_ids,
                        fallback_names=group.manager_names,
                    ),
                    "card_json": _json_pretty(
                        build_todo_card(
                            group.display_name,
                            group.risks,
                            report.report_date,
                            report.generated_at,
                            group.open_id,
                            region=group.region,
                            insight=insight,
                            fallback_open_ids=group.open_ids,
                            fallback_names=group.manager_names,
                        )
                    ),
                }
            )
        return render_template(
            "preview.html",
            report=report,
            groups=groups,
            items=items,
        )

    @app.post("/admin/push-now")
    def push_now():
        scheduler = current_app.extensions.get("scheduler")
        if scheduler is None:
            flash("调度器尚未启动", "error")
            return redirect(url_for("dashboard"))
        run_id = scheduler.run_now("manual")
        flash(f"已触发立即推送，运行记录 #{run_id}", "success")
        return redirect(url_for("run_detail", run_id=run_id))

    @app.post("/admin/reseed")
    def reseed():
        result = seed.force_seed()
        simulator = current_app.extensions.get("simulator")
        if simulator is not None:
            simulator.prepare()
        conn = _get_conn()
        conn.commit()
        report_date, _ = risk_agent.analyze_all(conn)
        flash(f"门店数据已重建：{result.get('counts', {})}，分析日期 {report_date}", "success")
        return redirect(url_for("dashboard"))

    @app.get("/admin/areas")
    def area_view():
        conn = _get_conn()
        report_date = risk_agent.resolve_report_date(conn)
        rows = db.fetch_all(
            conn,
            "SELECT s.*, rs.level AS risk_level, rs.score AS risk_score, rs.score_date "
            "FROM stores s LEFT JOIN risk_scores rs "
            "ON rs.store_id = s.id AND rs.score_date = %s "
            "WHERE s.status = 'active' ORDER BY s.region, s.id",
            (report_date,),
        )
        macro = request.args.get("macro", "").strip()
        province = request.args.get("province", "").strip()
        city = request.args.get("city", "").strip()
        district = request.args.get("district", "").strip()
        if city and (not macro or not province):
            for row in rows:
                parts = regions.split_region_label(row.get("region"))
                if parts.city == city and (not macro or parts.macro == macro):
                    macro = macro or parts.macro
                    province = province or parts.province
                    break
        items: list[dict[str, Any]] = []
        for row in rows:
            parts = regions.split_region_label(row.get("region"))
            if macro and parts.macro != macro:
                continue
            if province and parts.province != province:
                continue
            if city and parts.city != city:
                continue
            if district and parts.district != district:
                continue
            item = dict(row)
            item["parts"] = parts
            item["region_label"] = parts.label
            item["region_path"] = regions.display_path(parts)
            item["region_issues"] = regions.region_issues(row.get("region"))
            items.append(item)
        region_issue_count = sum(1 for item in items if item["region_issues"])
        selected_parts = regions.RegionParts(macro, province, city, district)
        return render_template(
            "areas.html",
            selected={"macro": macro, "province": province, "city": city, "district": district},
            scope_path=regions.display_path(selected_parts) or "全部区域",
            scope_options=regions.scope_options((row["region"] for row in rows), macro),
            district_options=regions.scope_districts(
                (row["region"] for row in rows),
                macro,
                province,
                city,
            ) if city else [],
            item_groups=_group_rows_by_city(items, "region"),
            item_count=len(items),
            report_date=report_date,
            region_issue_count=region_issue_count,
        )

    @app.get("/admin/risks")
    def risk_list():
        conn = _get_conn()
        date_filter = request.args.get("date", "").strip()
        if not date_filter:
            latest = db.scalar(conn, "SELECT MAX(score_date) FROM risk_scores WHERE level <> 'normal' AND score > 0")
            date_filter = str(latest) if latest else risk_agent.resolve_report_date(conn).isoformat()
        elif date_filter != "all":
            try:
                date.fromisoformat(date_filter)
            except ValueError:
                latest = db.scalar(conn, "SELECT MAX(score_date) FROM risk_scores WHERE level <> 'normal' AND score > 0")
                date_filter = str(latest) if latest else risk_agent.resolve_report_date(conn).isoformat()
        level_filter = request.args.get("level", "").strip()
        if level_filter not in RISK_LEVEL_ORDER:
            level_filter = ""
        macro = request.args.get("macro", "").strip()
        city = request.args.get("city", "").strip()

        where = ["s.status = 'active'", "rs.level <> 'normal'", "rs.score > 0"]
        params: list[Any] = []
        if date_filter != "all":
            where.append("rs.score_date = %s")
            params.append(date_filter)
        rows = db.fetch_all(
            conn,
            "SELECT rs.id, rs.store_id, rs.score_date, rs.level, rs.score, rs.ai_suggestions, "
            "rs.ai_source, rs.ai_kind, rs.ai_updated_at, "
            "s.store_code, s.name AS store_name, s.region, s.manager_name, s.supervisor_name, "
            "(SELECT COALESCE(SUM(a.count), 0) FROM after_sales a "
            " WHERE a.store_id = rs.store_id AND a.complaint_date = rs.score_date) AS complaint_count, "
            "COALESCE(rh.status, 'none') AS handling_status, rh.note AS handling_note, "
            "rh.handler_name, rh.handled_at "
            "FROM risk_scores rs JOIN stores s ON s.id = rs.store_id "
            "LEFT JOIN risk_handling rh ON rh.store_id = rs.store_id AND rh.handling_date = rs.score_date "
            f"WHERE {' AND '.join(where)} "
            "ORDER BY rs.score_date DESC, rs.score DESC, rs.id DESC LIMIT 2000",
            tuple(params),
        )
        if city and not macro:
            for row in rows:
                parts = regions.split_region_label(row.get("region"))
                if parts.city == city:
                    macro = parts.macro
                    break

        scope_options = regions.scope_options((row["region"] for row in rows), macro)
        region_rows = _scope_rows(rows, "region", macro, city)
        level_counts = {level: 0 for level in RISK_LEVEL_ORDER}
        for row in region_rows:
            level_counts[str(row["level"])] = level_counts.get(str(row["level"]), 0) + 1
        items = []
        for row in region_rows:
            if level_filter and row["level"] != level_filter:
                continue
            item = dict(row)
            ai_items = _load_json_value(row.get("ai_suggestions"), [])
            item["ai_items"] = ai_items if isinstance(ai_items, list) else []
            item["has_ai"] = bool(item["ai_items"])
            items.append(item)

        stats = {
            "records": len(items),
            "stores": len({int(item["store_id"]) for item in items}),
            "ai_ready": sum(1 for item in items if item["has_ai"]),
            "open": sum(1 for item in items if item["handling_status"] in {"none", "pending", "processing"}),
        }
        date_options = [
            str(row["score_date"])
            for row in db.fetch_all(
                conn,
                "SELECT DISTINCT score_date FROM risk_scores ORDER BY score_date DESC LIMIT 60",
            )
        ]
        return render_template(
            "risks.html",
            items=items,
            item_groups=_group_rows_by_city(items, "region"),
            stats=stats,
            level_counts=level_counts,
            level_order=RISK_LEVEL_ORDER,
            level_filter=level_filter,
            date_filter=date_filter,
            date_options=date_options,
            scope_options=scope_options,
            selected_scope={"macro": macro, "city": city},
            handling_labels=HANDLING_LABELS,
            insight_status=_insight_worker_status(),
        )

    @app.get("/admin/risks/<int:risk_id>")
    def risk_detail(risk_id: int):
        conn = _get_conn()
        row = db.fetch_one(
            conn,
            "SELECT rs.id, rs.store_id, rs.score_date, rs.level, rs.score, rs.reasons, "
            "rs.evidence, rs.suggestions, rs.ai_suggestions, rs.ai_analysis, rs.ai_summary, rs.ai_source, "
            "rs.ai_kind, rs.ai_updated_at, s.store_code, s.name AS store_name, s.region, "
            "s.address, s.manager_name, s.manager_open_id, s.supervisor_name, s.supervisor_open_id, "
            "COALESCE(rh.status, 'none') AS handling_status, rh.note AS handling_note, "
            "rh.handler_name, rh.handled_at, rh.verified_at "
            "FROM risk_scores rs JOIN stores s ON s.id = rs.store_id "
            "LEFT JOIN risk_handling rh ON rh.store_id = rs.store_id AND rh.handling_date = rs.score_date "
            "WHERE rs.id = %s",
            (risk_id,),
        )
        if not row or row.get("level") == "normal" or int(row.get("score") or 0) <= 0:
            abort(404)
        item = dict(row)
        item["findings"] = _load_json_value(row.get("reasons"), [])
        item["rule_suggestions"] = _load_json_value(row.get("suggestions"), [])
        item["ai_items"] = _load_json_value(row.get("ai_suggestions"), [])
        item["evidence"] = _load_json_value(row.get("evidence"), {})
        item["handling_label"] = HANDLING_LABELS.get(str(row.get("handling_status") or "none"), "未登记")
        complaints = db.fetch_all(
            conn,
            "SELECT complaint_date, complaint_type, count, refund_amount, batch_id, summary "
            "FROM after_sales WHERE store_id = %s AND complaint_date = %s ORDER BY id DESC",
            (row["store_id"], row["score_date"]),
        )
        if not item.get("ai_analysis"):
            item["ai_analysis"] = agent.fallback_analysis_from_findings(item["findings"], complaints)
            item["ai_source"] = "fallback"
            item["ai_pending"] = True
        elif item.get("ai_source") == "fallback":
            item["ai_pending"] = True
        item["cited_findings"] = _cited_findings(item.get("ai_analysis"), item["findings"])
        if not item["ai_items"] and item["rule_suggestions"]:
            item["ai_items"] = list(item["rule_suggestions"])
            item["ai_advice_fallback"] = True
        store_data = risk_agent.load_store_data(conn, int(row["store_id"]), row["score_date"])
        detail_charts = charts.risk_detail_charts(
            conn,
            int(row["store_id"]),
            row["score_date"],
            store_data,
        )
        back_args = {
            "date": request.args.get("date") or str(row.get("score_date") or ""),
            "level": request.args.get("level") or None,
            "macro": request.args.get("macro") or None,
            "city": request.args.get("city") or None,
        }
        query_args = {key: value for key, value in back_args.items() if value}
        return render_template(
            "risk_detail.html",
            item=item,
            complaints=complaints,
            cited_findings=item["cited_findings"],
            detail_charts=detail_charts,
            back_url=url_for("risk_list", **query_args),
        )

    @app.route("/admin/stores")
    def store_list():
        conn = _get_conn()
        all_stores = db.fetch_all(conn, "SELECT * FROM stores ORDER BY id")
        macro = request.args.get("macro", "").strip()
        city = request.args.get("city", "").strip()
        stores = _scope_rows(all_stores, "region", macro, city)
        return render_template(
            "stores.html",
            stores=stores,
            store_groups=_group_rows_by_city(stores, "region"),
            scope_options=regions.scope_options((row["region"] for row in all_stores), macro),
            selected_scope={"macro": macro, "city": city},
            total_stores=len(all_stores),
        )

    @app.route("/admin/stores/new", methods=["GET", "POST"])
    def store_new():
        if request.method == "POST":
            return _save_store(None)
        macro = request.args.get("macro", "").strip()
        province = request.args.get("province", "").strip()
        city = request.args.get("city", "").strip()
        store = None
        if macro or province or city:
            store = {
                "region": "-".join(value for value in (macro, province, city) if value),
                "city": city,
                "status": "active",
            }
        return render_template("store_form.html", store=store, title="新增门店")

    @app.route("/admin/stores/<int:store_id>/edit", methods=["GET", "POST"])
    def store_edit(store_id: int):
        conn = _get_conn()
        store = db.fetch_one(conn, "SELECT * FROM stores WHERE id = %s", (store_id,))
        if not store:
            flash("门店不存在", "error")
            return redirect(url_for("store_list"))
        if request.method == "POST":
            return _save_store(store)
        return render_template("store_form.html", store=store, title="编辑门店")

    def _save_store(existing: dict[str, Any] | None):
        conn = _get_conn()
        fields = {
            "store_code": request.form.get("store_code", "").strip(),
            "name": request.form.get("name", "").strip(),
            "region": request.form.get("region", "").strip(),
            "city": request.form.get("city", "").strip(),
            "address": request.form.get("address", "").strip(),
            "manager_name": request.form.get("manager_name", "").strip(),
            "manager_open_id": request.form.get("manager_open_id", "").strip(),
            "supervisor_name": request.form.get("supervisor_name", "").strip(),
            "supervisor_open_id": request.form.get("supervisor_open_id", "").strip(),
            "status": request.form.get("status", "active"),
        }
        form_store = {**existing, **fields} if existing else fields
        if not fields["store_code"] or not fields["name"]:
            flash("门店编码和门店名称必填", "error")
            return render_template("store_form.html", store=form_store, title="编辑门店" if existing else "新增门店")
        try:
            if existing:
                db.execute(
                    conn,
                    "UPDATE stores SET store_code=%s, name=%s, region=%s, city=%s, address=%s, "
                    "manager_name=%s, manager_open_id=%s, supervisor_name=%s, supervisor_open_id=%s, status=%s "
                    "WHERE id=%s",
                    (
                        fields["store_code"], fields["name"], fields["region"], fields["city"], fields["address"],
                        fields["manager_name"], fields["manager_open_id"], fields["supervisor_name"],
                        fields["supervisor_open_id"], fields["status"], existing["id"],
                    ),
                )
                flash("门店已更新", "success")
            else:
                db.execute(
                    conn,
                    "INSERT INTO stores (store_code, name, region, city, address, manager_name, manager_open_id, "
                    "supervisor_name, supervisor_open_id, status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        fields["store_code"], fields["name"], fields["region"], fields["city"], fields["address"],
                        fields["manager_name"], fields["manager_open_id"], fields["supervisor_name"],
                        fields["supervisor_open_id"], fields["status"],
                    ),
                )
                flash("门店已创建", "success")
            conn.commit()
        except pymysql.err.IntegrityError as exc:
            conn.rollback()
            flash(f"保存失败，门店编码可能重复：{exc}", "error")
            return render_template("store_form.html", store=form_store, title="编辑门店" if existing else "新增门店")
        return redirect(url_for("store_list"))

    @app.post("/admin/stores/<int:store_id>/delete")
    def store_delete(store_id: int):
        conn = _get_conn()
        db.execute(conn, "DELETE FROM stores WHERE id = %s", (store_id,))
        conn.commit()
        flash("门店及其关联数据已删除", "success")
        return redirect(url_for("store_list"))

    @app.route("/admin/recipients")
    def recipient_list():
        conn = _get_conn()
        all_recipient_rows = db.fetch_all(conn, "SELECT * FROM push_recipients ORDER BY id")
        macro = request.args.get("macro", "").strip()
        city = request.args.get("city", "").strip()
        recipient_rows = _scope_rows(all_recipient_rows, "prefix", macro, city)
        recipient_groups = _group_rows_by_city(recipient_rows, "prefix")
        for group in recipient_groups:
            group["bound_count"] = sum(1 for row in group["rows"] if str(row.get("open_id") or "").strip())
            group["missing_count"] = len(group["rows"]) - group["bound_count"]
        feishu_status = settings.get_feishu_status(conn)
        chat_id = str(feishu_status.get("chat_id") or "").strip()
        group_members = recipients.load_group_members(conn, chat_id)
        missing_open_ids = int(
            db.scalar(
                conn,
                "SELECT COUNT(*) FROM push_recipients "
                "WHERE enabled = 1 AND match_field = 'region' AND open_id = ''",
            )
            or 0
        )
        return render_template(
            "recipients.html",
            recipients=recipient_rows,
            all_recipients=all_recipient_rows,
            recipient_groups=recipient_groups,
            match_fields=recipients.MATCH_FIELD_LABELS,
            group_members=group_members,
            chat_id=chat_id,
            missing_open_ids=missing_open_ids,
            scope_options=regions.scope_options((row["prefix"] for row in all_recipient_rows), macro),
            selected_scope={"macro": macro, "city": city},
        )

    @app.route("/admin/recipients/new", methods=["GET", "POST"])
    def recipient_new():
        if request.method == "POST":
            return _save_recipient(None)
        conn = _get_conn()
        macro = request.args.get("macro", "").strip()
        province = request.args.get("province", "").strip()
        city = request.args.get("city", "").strip()
        recipient = None
        if macro or province or city:
            recipient = {
                "prefix": "-".join(value for value in (macro, province, city) if value),
                "display_name": regions.display_part(city, 2) if city else "",
                "match_field": "region",
                "enabled": 1,
            }
        return render_template(
            "recipient_form.html",
            recipient=recipient,
            match_fields=recipients.MATCH_FIELD_LABELS,
            group_members=recipients.load_group_members(
                conn,
                str(settings.get_feishu_status(conn).get("chat_id") or "").strip(),
            ),
            title="新增区域负责人",
        )

    @app.route("/admin/recipients/<int:recipient_id>/edit", methods=["GET", "POST"])
    def recipient_edit(recipient_id: int):
        conn = _get_conn()
        recipient = db.fetch_one(conn, "SELECT * FROM push_recipients WHERE id = %s", (recipient_id,))
        if not recipient:
            flash("区域负责人不存在", "error")
            return redirect(url_for("recipient_list"))
        if request.method == "POST":
            return _save_recipient(recipient)
        return render_template(
            "recipient_form.html",
            recipient=recipient,
            match_fields=recipients.MATCH_FIELD_LABELS,
            group_members=recipients.load_group_members(
                conn,
                str(settings.get_feishu_status(conn).get("chat_id") or "").strip(),
            ),
            title="编辑区域负责人",
        )

    def _save_recipient(existing: dict[str, Any] | None):
        conn = _get_conn()
        chat_id = str(settings.get_feishu_status(conn).get("chat_id") or "").strip()
        group_members = recipients.load_group_members(conn, chat_id)
        fields = {
            "prefix": request.form.get("prefix", "").strip(),
            "display_name": request.form.get("display_name", "").strip(),
            "match_field": request.form.get("match_field", "region").strip(),
            "open_id": request.form.get(
                "member_open_id",
                request.form.get("open_id", ""),
            ).strip(),
            "enabled": 1 if request.form.get("enabled") == "1" else 0,
        }
        form_recipient = {**existing, **fields} if existing else fields

        def render_form():
            return render_template(
                "recipient_form.html",
                recipient=form_recipient,
                match_fields=recipients.MATCH_FIELD_LABELS,
                group_members=group_members,
                title="编辑区域负责人" if existing else "新增区域负责人",
            )

        if not fields["prefix"] or not fields["display_name"]:
            flash("前缀和群昵称必填", "error")
            return render_form()
        if fields["match_field"] not in recipients.MATCH_FIELD_LABELS:
            fields["match_field"] = "region"
        if fields["open_id"] and not fields["open_id"].startswith("ou_"):
            flash("请从已同步的群成员目录选择区域经理；留空时不会产生真实 @ 提醒", "error")
            return render_form()
        existing_open_id = str((existing or {}).get("open_id") or "").strip()
        member_open_ids = {
            str(member.get("open_id") or "").strip()
            for member in group_members
            if str(member.get("open_id") or "").strip()
        }
        if fields["open_id"] and fields["open_id"] not in member_open_ids and fields["open_id"] != existing_open_id:
            flash("该 Open ID 不在当前群成员目录中，请先同步群成员，再从列表选择区域经理", "error")
            return render_form()
        try:
            if existing:
                db.execute(
                    conn,
                    "UPDATE push_recipients SET prefix=%s, display_name=%s, match_field=%s, "
                    "open_id=%s, enabled=%s WHERE id=%s",
                    (
                        fields["prefix"],
                        fields["display_name"],
                        fields["match_field"],
                        fields["open_id"],
                        fields["enabled"],
                        existing["id"],
                    ),
                )
                flash(
                    "区域负责人已更新；已绑定真实 Open ID，可以 @ 到区域经理"
                    if fields["open_id"]
                    else "区域负责人已更新，但未绑定 Open ID，卡片不会真实 @ 到人",
                    "success" if fields["open_id"] else "error",
                )
            else:
                db.execute(
                    conn,
                    "INSERT INTO push_recipients (prefix, display_name, match_field, open_id, enabled) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (
                        fields["prefix"],
                        fields["display_name"],
                        fields["match_field"],
                        fields["open_id"],
                        fields["enabled"],
                    ),
                )
                flash(
                    "区域负责人已创建；已绑定真实 Open ID，可以 @ 到区域经理"
                    if fields["open_id"]
                    else "区域负责人已创建，但未绑定 Open ID，卡片不会真实 @ 到人",
                    "success" if fields["open_id"] else "error",
                )
            conn.commit()
        except pymysql.err.IntegrityError:
            conn.rollback()
            flash("相同匹配字段和前缀已存在", "error")
            return render_form()
        return redirect(url_for("recipient_list"))

    @app.post("/admin/recipients/<int:recipient_id>/toggle")
    def recipient_toggle(recipient_id: int):
        conn = _get_conn()
        db.execute(conn, "UPDATE push_recipients SET enabled = 1 - enabled WHERE id = %s", (recipient_id,))
        conn.commit()
        flash("启用状态已切换", "success")
        return redirect(url_for("recipient_list"))

    @app.post("/admin/recipients/<int:recipient_id>/delete")
    def recipient_delete(recipient_id: int):
        conn = _get_conn()
        db.execute(conn, "DELETE FROM push_recipients WHERE id = %s", (recipient_id,))
        conn.commit()
        flash("区域负责人已删除", "success")
        return redirect(url_for("recipient_list"))

    @app.post("/admin/recipients/sync-members")
    def recipient_sync_members():
        conn = _get_conn()
        status = settings.get_feishu_status(conn)
        app_id, app_secret = settings.get_feishu_app_credentials(conn)
        chat_id = str(status.get("chat_id") or "").strip()
        if not app_id or not app_secret or not chat_id:
            flash("请先在设置页填写 App ID、App Secret 和 chat_id", "error")
            return redirect(url_for("recipient_list"))
        try:
            members = feishu.list_chat_members(app_id, app_secret, chat_id)
            result = recipients.sync_group_members(conn, chat_id, members)
            conn.commit()
        except feishu.FeishuError as exc:
            conn.rollback()
            flash(f"同步群成员失败：{exc}", "error")
            return redirect(url_for("recipient_list"))
        if result["members"] and not result["members_with_open_id"]:
            flash(
                f"已读取 {result['members']} 个群成员，但接口没有返回 Open ID，无法真实 @。"
                "请确认应用已开通 im:chat:readonly 或 im:chat.members:read，并重新发布应用版本。",
                "error",
            )
        elif result["matched"]:
            missing_text = ""
            if result["missing_regions"]:
                missing_text = "；仍未绑定：" + "、".join(result["missing_regions"][:8])
            flash(
                f"已读取 {result['members']} 个群成员，其中 {result['members_with_open_id']} 个返回 Open ID；"
                f"自动匹配 {result['matched']} 个区域，新绑定 {result['updated']} 个{missing_text}",
                "success",
            )
        elif result["members"]:
            flash(
                f"已读取 {result['members']} 个群成员，但群昵称未能自动匹配区域。"
                "请在下方成员目录中选择成员并手动绑定。",
                "error",
            )
        else:
            flash("飞书接口没有返回群成员，请检查应用权限和机器人是否仍在群内", "error")
        return redirect(url_for("recipient_list"))

    @app.post("/admin/recipients/bind-member")
    def recipient_bind_member():
        conn = _get_conn()
        recipient_id = request.form.get("recipient_id", "").strip()
        member_row_id = request.form.get("member_row_id", "").strip()
        if not recipient_id.isdigit() or not member_row_id.isdigit():
            flash("绑定参数不完整", "error")
            return redirect(url_for("recipient_list"))
        member = db.fetch_one(
            conn,
            "SELECT id, name, open_id, user_id FROM feishu_group_members WHERE id = %s",
            (int(member_row_id),),
        )
        recipient = db.fetch_one(conn, "SELECT * FROM push_recipients WHERE id = %s", (int(recipient_id),))
        if not member or not recipient:
            flash("区域负责人或群成员不存在，请重新同步群成员", "error")
            return redirect(url_for("recipient_list"))
        open_id = str(member.get("open_id") or "").strip()
        if not open_id:
            flash(
                "该成员没有返回 Open ID，无法真实 @。请确认应用已开通 im:chat:readonly 或 "
                "im:chat.members:read，并重新同步群成员。",
                "error",
            )
            return redirect(url_for("recipient_list"))
        db.execute(
            conn,
            "UPDATE push_recipients SET open_id = %s WHERE id = %s",
            (open_id, int(recipient_id)),
        )
        conn.commit()
        flash(
            f"已将 {member.get('name') or member.get('user_id') or open_id} 绑定到 "
            f"{recipient.get('display_name') or recipient.get('prefix')}",
            "success",
        )
        return redirect(url_for("recipient_list"))

    @app.route("/admin/data")
    def data_browser():
        conn = _get_conn()
        table = request.args.get("table", "stores")
        if table not in TABLE_LABELS:
            table = "stores"
        try:
            page = max(1, int(request.args.get("page", "1") or 1))
        except (TypeError, ValueError):
            page = 1
        page_size = 50
        store_id = request.args.get("store_id", "").strip()
        where = ""
        params: list[Any] = []
        if store_id and table in STORE_SCOPED_TABLES:
            if store_id.isdigit():
                where = " WHERE store_id = %s"
                params.append(int(store_id))
            else:
                store_id = ""
        elif store_id and table == "stores":
            if store_id.isdigit():
                where = " WHERE id = %s"
                params.append(int(store_id))
            else:
                store_id = ""
        order = "setting_key" if table == "app_settings" else "id DESC"
        total = int(db.scalar(conn, f"SELECT COUNT(*) FROM `{table}`{where}", tuple(params)) or 0)
        offset = (page - 1) * page_size
        with conn.cursor() as cur:
            cur.execute(f"SELECT * FROM `{table}`{where} ORDER BY {order} LIMIT %s OFFSET %s", (*params, page_size, offset))
            rows = list(cur.fetchall())
            columns = [description[0] for description in cur.description]
        pages = max(1, math.ceil(total / page_size))
        stores = db.fetch_all(conn, "SELECT id, store_code, name FROM stores ORDER BY id")
        return render_template(
            "data.html",
            table=table,
            table_label=TABLE_LABELS[table],
            tables=TABLE_LABELS,
            rows=rows,
            columns=columns,
            page=page,
            pages=pages,
            total=total,
            store_id=store_id,
            stores=stores,
            store_scoped=table in STORE_SCOPED_TABLES or table == "stores",
        )

    @app.post("/admin/data/delete")
    def data_delete():
        conn = _get_conn()
        table = request.form.get("table", "")
        if table not in TABLE_LABELS or table == "app_settings":
            flash("不允许删除该表记录", "error")
            return redirect(url_for("data_browser", table=table or "stores"))
        row_id = request.form.get("id", "")
        if not row_id.isdigit():
            flash("非法记录 ID", "error")
            return redirect(url_for("data_browser", table=table))
        db.execute(conn, f"DELETE FROM `{table}` WHERE id = %s", (int(row_id),))
        conn.commit()
        flash("记录已删除", "success")
        return redirect(url_for("data_browser", table=table))

    @app.route("/admin/schedules")
    def schedule_list():
        return redirect(url_for("app_settings") + "#daily-push")

    @app.route("/admin/schedules/new", methods=["GET", "POST"])
    def schedule_new():
        return redirect(url_for("app_settings") + "#daily-push")

    @app.route("/admin/schedules/<int:schedule_id>/edit", methods=["GET", "POST"])
    def schedule_edit(schedule_id: int):
        return redirect(url_for("app_settings") + "#daily-push")

    @app.post("/admin/schedules/<int:schedule_id>/toggle")
    def schedule_toggle(schedule_id: int):
        return redirect(url_for("app_settings") + "#daily-push")

    @app.post("/admin/schedules/<int:schedule_id>/delete")
    def schedule_delete(schedule_id: int):
        return redirect(url_for("app_settings") + "#daily-push")

    @app.route("/admin/runs")
    def run_list():
        conn = _get_conn()
        try:
            page = max(1, int(request.args.get("page", "1") or 1))
        except (TypeError, ValueError):
            page = 1
        page_size = 50
        total = int(db.scalar(conn, "SELECT COUNT(*) FROM push_runs") or 0)
        rows = db.fetch_all(
            conn,
            "SELECT * FROM push_runs ORDER BY id DESC LIMIT %s OFFSET %s",
            (page_size, (page - 1) * page_size),
        )
        return render_template("runs.html", runs=rows, page=page, pages=max(1, math.ceil(total / page_size)), total=total)

    @app.route("/admin/runs/<int:run_id>")
    def run_detail(run_id: int):
        conn = _get_conn()
        run = db.fetch_one(conn, "SELECT * FROM push_runs WHERE id = %s", (run_id,))
        if not run:
            flash("运行记录不存在", "error")
            return redirect(url_for("run_list"))
        return render_template("run_detail.html", run=run)

    @app.route("/admin/settings", methods=["GET", "POST"])
    def app_settings():
        conn = _get_conn()
        if request.method == "POST":
            daily_push_enabled = 1 if request.form.get("daily_push_enabled") == "1" else 0
            daily_push_time_raw = request.form.get("daily_push_time", "09:00").strip() or "09:00"
            try:
                daily_push_time = schedule_logic.parse_time_of_day(daily_push_time_raw)
                _save_primary_daily_schedule(conn, daily_push_time, daily_push_enabled)
            except (TypeError, ValueError):
                flash("每日推送时间格式应为 HH:MM，每日推送计划未修改", "error")
            mode = request.form.get("feishu_send_mode", "auto").strip().lower()
            if mode not in settings.VALID_SEND_MODES:
                mode = "auto"
            settings.set_setting(conn, "feishu_send_mode", mode)
            for key in ("feishu_app_id", "feishu_chat_id", "feishu_at_open_id"):
                settings.set_setting(conn, key, request.form.get(key, "").strip())
            _set_secret_setting(conn, "feishu_app_secret", request.form.get("feishu_app_secret", ""))
            _set_secret_setting(conn, "feishu_webhook_url", request.form.get("feishu_webhook_url", ""))
            settings.set_setting(conn, "report_top_n", _clamp_int(request.form.get("report_top_n", "5"), 5, 1, 20))
            settings.set_setting(conn, "realtime_enabled", "1" if request.form.get("realtime_enabled") == "1" else "0")
            min_level = request.form.get("realtime_min_level", "low")
            settings.set_setting(
                conn,
                "realtime_min_level",
                min_level if min_level in {"low", "medium", "high", "severe"} else "low",
            )
            settings.set_setting(
                conn,
                "realtime_interval_seconds",
                settings.interval_to_seconds(
                    _clamp_int(
                        request.form.get("realtime_interval_value", "1"),
                        1,
                        1,
                        24 if request.form.get("realtime_interval_unit") == "hours" else 1440,
                    ),
                    request.form.get("realtime_interval_unit", "minutes"),
                ),
            )
            settings.set_setting(
                conn,
                "realtime_quiet_interval_seconds",
                settings.interval_to_seconds(
                    _clamp_int(
                        request.form.get("realtime_quiet_interval_value", "1"),
                        1,
                        1,
                        24 if request.form.get("realtime_quiet_interval_unit") == "hours" else 1440,
                    ),
                    request.form.get("realtime_quiet_interval_unit", "minutes"),
                ),
            )
            quiet_enabled = 1 if request.form.get("realtime_quiet_enabled") == "1" else 0
            quiet_start_raw = request.form.get("realtime_quiet_start", "22:00").strip() or "22:00"
            quiet_end_raw = request.form.get("realtime_quiet_end", "08:00").strip() or "08:00"
            try:
                quiet_start = schedule_logic.parse_time_of_day(quiet_start_raw).strftime("%H:%M:%S")
                quiet_end = schedule_logic.parse_time_of_day(quiet_end_raw).strftime("%H:%M:%S")
                if quiet_start == quiet_end:
                    raise ValueError("静默开始与结束时间不能相同")
            except (TypeError, ValueError) as exc:
                flash(f"静默时段设置无效（{exc}），已保留原静默时段配置", "error")
            else:
                settings.set_setting(conn, "realtime_quiet_enabled", str(quiet_enabled))
                settings.set_setting(conn, "realtime_quiet_start", quiet_start)
                settings.set_setting(conn, "realtime_quiet_end", quiet_end)
            settings.set_setting(conn, "agent_enabled", "1" if request.form.get("agent_enabled") == "1" else "0")
            settings.set_setting(
                conn,
                "agent_timeout_seconds",
                _clamp_int(request.form.get("agent_timeout_seconds", "180"), 180, 30, 900),
            )
            chat_archive_enabled = 1 if request.form.get("chat_archive_enabled") == "1" else 0
            settings.set_setting(conn, "chat_archive_enabled", str(chat_archive_enabled))
            archive_time_raw = request.form.get("chat_archive_time", "23:30").strip() or "23:30"
            try:
                archive_time = schedule_logic.parse_time_of_day(archive_time_raw).strftime("%H:%M:%S")
            except (TypeError, ValueError):
                archive_time = "23:30:00"
                flash("聊天归档时间格式应为 HH:MM，已恢复为 23:30", "error")
            settings.set_setting(conn, "chat_archive_time", archive_time)
            folder_raw = request.form.get("chat_archive_folder_token", "").strip()
            folder_token = chat_archive.normalize_folder_token(folder_raw)
            if folder_raw and not folder_token:
                flash(
                    "无法从归档文件夹链接中识别 Token，请粘贴飞书文件夹链接或直接填写 fldcn 开头的 Token；已保留原文件夹设置。",
                    "error",
                )
            else:
                settings.set_setting(conn, "chat_archive_folder_token", folder_token)
            settings.set_setting(
                conn,
                "chat_archive_bitable_name",
                request.form.get("chat_archive_bitable_name", "").strip() or "奶茶门店聊天归档",
            )
            template_file = request.files.get("chat_archive_template_file")
            if request.form.get("chat_archive_template_clear") == "1":
                chat_archive.clear_template(conn)
            elif template_file is not None and template_file.filename:
                try:
                    template_bytes = template_file.read(chat_archive.ARCHIVE_TEMPLATE_MAX_BYTES + 1)
                    char_count = chat_archive.save_template(
                        conn,
                        template_file.filename,
                        template_bytes,
                    )
                    flash(f"归档示例已保存：{template_file.filename}（{char_count} 字）", "success")
                except chat_archive.ChatArchiveError as exc:
                    flash(f"归档示例上传失败：{exc}", "error")
            conn.commit()
            agent.clear_cache()
            archive_app_id, archive_secret = settings.get_feishu_app_credentials(conn)
            archive_chat_id = str(settings.get_feishu_status(conn).get("chat_id") or "").strip()
            if chat_archive_enabled and not (archive_app_id and archive_secret and archive_chat_id):
                flash(
                    "设置已保存，但聊天归档缺少完整的飞书应用机器人配置（App ID、App Secret、chat_id），"
                    "定时归档会被跳过；群 Webhook 无法读取历史消息。",
                    "error",
                )
            else:
                flash("设置已保存，调度器将在几秒内读取新配置", "success")
            return redirect(url_for("app_settings"))
        values = settings.get_editable_values(conn)
        feishu_status = settings.get_feishu_status(conn)
        agent_status = settings.get_agent_status(conn)
        daily_schedule = _primary_daily_schedule(conn)
        daily_schedule_count = int(db.scalar(conn, "SELECT COUNT(*) FROM push_schedules") or 0)
        return render_template(
            "settings.html",
            values=values,
            feishu_status=feishu_status,
            agent_status=agent_status,
            archive_status=chat_archive.status(conn),
            archive_template=chat_archive.template_status(conn),
            daily_schedule=daily_schedule,
            daily_schedule_count=daily_schedule_count,
        )

    @app.post("/admin/chat-archive/run")
    def chat_archive_run_now():
        conn = _get_conn()
        now = datetime.now(APP_TIMEZONE)
        try:
            run_id, created = chat_archive.create_run(conn, now, "manual")
            if not created or not run_id:
                flash("归档任务创建失败，请稍后重试", "error")
                return redirect(url_for("app_settings"))
            result = chat_archive.execute_run(run_id)
            flash(
                f"聊天归档完成：{result['message_count']} 条消息，已生成云文档并写入多维表格",
                "success",
            )
        except Exception as exc:  # noqa: BLE001 - show user-facing error
            flash(f"聊天归档失败：{exc}", "error")
        return redirect(url_for("app_settings"))

    @app.post("/admin/settings/test")
    def settings_test():
        conn = _get_conn()
        feishu_status = settings.get_feishu_status(conn)
        if feishu_status["error"]:
            flash(f"测试发送失败：{feishu_status['error']}", "error")
            return redirect(url_for("app_settings"))
        try:
            target = settings.get_feishu_target(conn)
            if target is None:
                flash("尚未配置飞书应用机器人或群自定义机器人 Webhook", "error")
                return redirect(url_for("app_settings"))
            result = feishu.send_test_message_to_target(target)
            detail = result.get("msg") or result.get("StatusMessage") or result.get("message") or "ok"
            flash(f"测试消息已通过{target.label}发送：{detail}", "success")
        except Exception as exc:  # noqa: BLE001 - show user-facing error
            flash(f"测试发送失败：{exc}", "error")
        return redirect(url_for("app_settings"))

    @app.post("/admin/settings/agent-test")
    def settings_agent_test():
        conn = _get_conn()
        try:
            message = agent.test_connection(conn)
            flash(message, "success")
        except Exception as exc:  # noqa: BLE001 - show user-facing error
            flash(f"AI 分析服务检查失败：{exc}", "error")
        return redirect(url_for("app_settings"))

    @app.post("/admin/settings/feishu-chats")
    def settings_feishu_chats():
        conn = _get_conn()
        try:
            app_id, app_secret = settings.get_feishu_app_credentials(conn)
            if not app_id or not app_secret:
                flash("请先填写并保存飞书应用的 App ID 和 App Secret，再获取机器人所在群", "error")
                return redirect(url_for("app_settings"))
            chats = feishu.list_chats(app_id, app_secret)
            if not chats:
                flash("未获取到机器人所在群。请确认应用已开通 im:chat:readonly 权限，并把机器人加入目标群。", "error")
            else:
                shown = chats[:10]
                lines = [
                    f"{str(chat.get('name') or '(未命名群)')}：{chat.get('chat_id') or '-'}"
                    for chat in shown
                ]
                suffix = f"；另有 {len(chats) - len(shown)} 个群" if len(chats) > len(shown) else ""
                flash("机器人所在群：" + "；".join(lines) + suffix, "success")
        except Exception as exc:  # noqa: BLE001 - show user-facing error
            flash(f"获取机器人所在群失败：{exc}", "error")
        return redirect(url_for("app_settings"))

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("error.html", message="页面不存在"), 404

    @app.errorhandler(500)
    def server_error(_error):
        return render_template("error.html", message="服务内部错误，请查看容器日志"), 500

    app.extensions["table_labels"] = TABLE_LABELS
    app.extensions["scheduler_factory"] = scheduler_module.Scheduler
    return app
