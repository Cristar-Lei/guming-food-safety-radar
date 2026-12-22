from __future__ import annotations

import math
import random
from datetime import date, datetime, time, timedelta
from typing import Any

from . import db
from .config import APP_TIMEZONE, simulation_window
from .regions import display_part, short_region_name, split_region_label


REGION_STORES: list[tuple[str, str, list[str], str]] = [
    ("华东-江苏-南京-鼓楼", "南京", ["鼓楼店", "新街口店", "湖南路店", "山西路店", "中央门店"], "李强"),
    ("华东-江苏-苏州-姑苏", "苏州", ["姑苏店", "观前街店", "平江路店", "石路店", "山塘街店"], "王敏"),
    ("华东-浙江-杭州-拱墅", "杭州", ["拱墅店", "大关店", "湖墅店", "祥符店", "半山店"], "陈晨"),
    ("华东-浙江-杭州-西湖", "杭州", ["西湖店", "文三店", "黄龙店", "转塘店", "留下店"], "赵磊"),
    ("华东-浙江-宁波-海曙", "宁波", ["天一店", "月湖店", "望春店", "段塘店", "南站店"], "周婷"),
    ("华东-浙江-宁波-鄞州", "宁波", ["鄞州店", "南部商务区店", "中河店", "首南店", "姜山店"], "刘洋"),
    ("华东-上海-上海-浦东", "上海", ["陆家嘴店", "张江店", "金桥店", "世纪公园店", "前滩店"], "何静"),
    ("西北-陕西-西安-雁塔", "西安", ["小寨店", "高新店", "曲江店", "大雁塔店", "电子城店"], "孙浩"),
    ("华南-广东-深圳-南山", "深圳", ["科技园店", "后海店", "海岸城店", "蛇口店", "华侨城店"], "吴倩"),
    ("华北-北京-北京-朝阳", "北京", ["朝阳店", "国贸店", "三里屯店", "望京店", "双井店"], "郑凯"),
]

STORE_MANAGER_NAMES = [
    "张店长", "李店长", "王店长", "赵店长", "陈店长", "刘店长", "周店长", "吴店长", "徐店长", "孙店长",
    "马店长", "朱店长", "胡店长", "郭店长", "何店长", "高店长", "林店长", "罗店长", "郑店长", "梁店长",
]

PRODUCTS = [
    ("MILK", "鲜奶", "华东冷链", 12.0, "箱"),
    ("TEA", "茶汤基底", "奶茶中央仓", 8.0, "桶"),
    ("FRUIT", "鲜果", "鲜果供应链", 6.0, "箱"),
]


def simulation_dates(
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[date]:
    """返回数据的固定闭区间日期，首尾两天都包含在内。"""
    window_start, window_end = simulation_window()
    start = start_date or window_start
    end = end_date or window_end
    if end < start:
        raise ValueError("数据结束日期不能早于开始日期")
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


def historical_dates(
    today: date | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[date]:
    """返回启动时需要预生成的历史日期，严格排除当天及未来日期。"""
    current = today or datetime.now(APP_TIMEZONE).date()
    return [day for day in simulation_dates(start_date, end_date) if day < current]


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _store_plan(index: int, day: date) -> dict[str, Any]:
    """每个区取第一家门店注入固定异常，保证多个区同时出现不同风险等级。"""
    if index % 5 != 0:
        return {}
    district_index = index // 5
    if district_index == 0:
        return {
            "temp_window": (time(2, 10), time(3, 5), 9.8),
            "batch_expiry": datetime.combine(day, time(18, 0)),
            "complaints": [("发酸", 1, 18.0, "顾客反馈饮品有明显酸味"), ("变质", 1, 25.0, "顾客反馈原料变质")],
        }
    if district_index == 1:
        return {"temp_window": (time(2, 10), time(2, 50), 9.2)}
    if district_index == 2:
        return {"batch_expiry": datetime.combine(day, time(20, 0))}
    if district_index == 3:
        return {"complaints": [("异物", 1, 30.0, "顾客反馈杯中存在异物")]}
    if district_index == 4:
        return {"temp_window": (time(1, 0), time(2, 0), 6.8)}
    if district_index == 5:
        return {"check_missing": True}
    if district_index == 6:
        return {"batch_expiry": datetime.combine(day + timedelta(days=2), time(6, 0))}
    return {}


def _daily_store_plan(index: int, day: date) -> dict[str, Any]:
    """昨日日报样本：每个区第一家门店有异常，避免把当天异常带入昨日复盘。"""
    if index % 5 != 0:
        return {}
    variant = (index // 5) % 5
    if variant == 0:
        return {
            "temp_window": (time(2, 10), time(3, 5), 9.8),
            "complaints": [("发酸", 1, 18.0, "顾客反馈饮品有明显酸味")],
        }
    if variant == 1:
        return {"temp_window": (time(2, 10), time(2, 50), 9.2)}
    if variant == 2:
        return {"check_missing": True}
    if variant == 3:
        return {"complaints": [("异物", 1, 30.0, "顾客反馈杯中存在异物")]}
    return {"temp_window": (time(1, 0), time(2, 0), 6.8)}


def _realtime_store_plan(index: int, day: date) -> dict[str, Any]:
    """当日实时告警样本：每个区第二家门店有异常，供间隔扫描和风险门槛使用。"""
    if index % 5 != 1:
        return {}
    variant = (index // 5) % 5
    if variant == 0:
        return {"temp_window": (time(1, 30), time(2, 20), 9.0)}
    if variant == 1:
        return {"batch_expiry": datetime.combine(day, time(20, 0))}
    if variant == 2:
        return {"complaints": [("变质", 1, 25.0, "顾客反馈原料有异味")]}
    if variant == 3:
        return {"temp_window": (time(1, 0), time(3, 20), 6.6)}
    return {"check_missing": True}


def _daily_handling(plan: dict[str, Any], store: dict[str, Any], day: date) -> dict[str, Any]:
    district_index = int(store["index"]) // 5
    statuses = ("verified", "resolved", "processing", "pending", "resolved")
    status = statuses[district_index % len(statuses)]
    actions: list[str] = []
    if plan.get("temp_window"):
        actions.append("已检查制冷设备并完成温度复测")
    if plan.get("complaints"):
        actions.append("已回访投诉顾客并封存关联批次")
    if plan.get("check_missing"):
        actions.append("已补做冰箱温度点检并补充责任签字")
    action_text = "；".join(actions) or "已完成现场核查"
    if status == "pending":
        return {
            "status": status,
            "handler_name": "",
            "note": "门店尚未反馈处理结果",
            "handled_at": None,
            "verified_at": None,
        }
    if status == "processing":
        return {
            "status": status,
            "handler_name": store["supervisor_name"],
            "note": f"{action_text}；等待区域经理复核",
            "handled_at": datetime.combine(day, time(11, 30)),
            "verified_at": None,
        }
    note = f"{action_text}，当前已恢复正常"
    if status == "verified":
        note += "，区域经理已复核闭环"
    return {
        "status": status,
        "handler_name": store["supervisor_name"],
        "note": note,
        "handled_at": datetime.combine(day, time(16, 0)),
        "verified_at": datetime.combine(day, time(17, 30)) if status == "verified" else None,
    }


def _temperature_override(plan: dict[str, Any], moment: time) -> float | None:
    window = plan.get("temp_window")
    if not window:
        return None
    start, end, value = window
    if start <= moment <= end:
        return float(value)
    return None


def _delete_demo_rows(conn) -> None:
    for table in ("risk_handling", "risk_scores", "after_sales", "store_checks", "inventory_batches", "iot_readings"):
        db.execute(conn, f"DELETE FROM `{table}`")
    db.execute(conn, "DELETE FROM stores")


def repair_region_labels(conn) -> dict[str, Any]:
    """把旧版“大区-市-区”标签迁移为事实上的“大区-省-市-区”。

    只改写可由行政区划表确定的标签；缺区数据保持原样，由后台提示重建或手工修正。
    """
    store_rows = db.fetch_all(conn, "SELECT id, region, city FROM stores")
    stores_changed = 0
    mapping: dict[str, str] = {}
    for row in store_rows:
        old = str(row.get("region") or "").strip()
        if not old:
            continue
        parts = split_region_label(old)
        new = parts.label
        if not new or new == old:
            if parts.city and parts.city != str(row.get("city") or ""):
                db.execute(conn, "UPDATE stores SET city = %s WHERE id = %s", (parts.city, row["id"]))
            continue
        db.execute(
            conn,
            "UPDATE stores SET region = %s, city = %s WHERE id = %s",
            (new, parts.city or row.get("city") or "", row["id"]),
        )
        mapping[old] = new
        stores_changed += 1

    recipient_rows = db.fetch_all(
        conn,
        "SELECT id, prefix, display_name, match_field, open_id "
        "FROM push_recipients WHERE match_field = 'region' ORDER BY id",
    )
    by_prefix = {str(row.get("prefix") or ""): row for row in recipient_rows}
    recipients_changed = 0
    for row in recipient_rows:
        old = str(row.get("prefix") or "").strip()
        if not old:
            continue
        parts = split_region_label(old)
        new = parts.label
        if not new or new == old:
            continue

        existing = by_prefix.get(new)
        if existing is not None and int(existing["id"]) != int(row["id"]):
            if not str(existing.get("open_id") or "") and str(row.get("open_id") or ""):
                db.execute(
                    conn,
                    "UPDATE push_recipients SET open_id = %s WHERE id = %s",
                    (row["open_id"], existing["id"]),
                )
                existing["open_id"] = row["open_id"]
            db.execute(conn, "DELETE FROM push_recipients WHERE id = %s", (row["id"],))
            by_prefix.pop(old, None)
            recipients_changed += 1
            continue

        new_short = short_region_name(new)
        old_short = short_region_name(old)
        current_display = str(row.get("display_name") or "").strip()
        update_display = not current_display or current_display in {old, old_short}
        if update_display:
            db.execute(
                conn,
                "UPDATE push_recipients SET prefix = %s, display_name = %s WHERE id = %s",
                (new, new_short, row["id"]),
            )
        else:
            db.execute(
                conn,
                "UPDATE push_recipients SET prefix = %s WHERE id = %s",
                (new, row["id"]),
            )
        by_prefix.pop(old, None)
        by_prefix[new] = {
            **row,
            "prefix": new,
            "display_name": new_short if update_display else current_display,
        }
        recipients_changed += 1

    return {
        "stores": stores_changed,
        "recipients": recipients_changed,
        "mapping": mapping,
    }


def repair_demo_branding(conn) -> dict[str, int]:
    """把旧版数据中的品牌文案替换为中性“奶茶门店”。"""
    _, stores_changed = db.execute(
        conn,
        "UPDATE stores SET name = REPLACE(name, %s, %s) WHERE name LIKE %s",
        ("古茗", "奶茶门店", "%古茗%"),
    )
    _, suppliers_changed = db.execute(
        conn,
        "UPDATE inventory_batches SET supplier = REPLACE(supplier, %s, %s) WHERE supplier LIKE %s",
        ("古茗", "奶茶", "%古茗%"),
    )
    return {"stores": int(stores_changed), "suppliers": int(suppliers_changed)}


def repair_runtime_wording(conn) -> dict[str, int]:
    """清理旧数据中不适合生产界面的演示措辞。"""
    _, addresses = db.execute(
        conn,
        "UPDATE stores SET address = REPLACE(address, %s, %s) WHERE address LIKE %s",
        ("演示路", "人民路", "%演示路%"),
    )
    _, complaints = db.execute(
        conn,
        "UPDATE after_sales SET summary = REPLACE(summary, %s, %s) WHERE summary LIKE %s",
        ("实时模拟 ", "顾客反馈 ", "实时模拟 %"),
    )
    _, checks = db.execute(
        conn,
        "UPDATE store_checks SET note = REPLACE(note, %s, %s) WHERE note LIKE %s",
        ("模拟器自动点检", "自动点检", "%模拟器自动点检%"),
    )
    _, risk_sources = db.execute(
        conn,
        "UPDATE risk_scores SET ai_source = %s WHERE ai_source = %s",
        ("ai", "codex"),
    )
    _, run_payloads = db.execute(
        conn,
        "UPDATE push_runs SET payload_json = REPLACE(payload_json, %s, %s) WHERE payload_json LIKE %s",
        ('"agent_source": "codex"', '"agent_source": "ai"', '%"agent_source": "codex"%'),
    )
    _, alert_payloads = db.execute(
        conn,
        "UPDATE realtime_alerts SET payload_json = REPLACE(payload_json, %s, %s) WHERE payload_json LIKE %s",
        ('"agent_source": "codex"', '"agent_source": "ai"', '%"agent_source": "codex"%'),
    )
    return {
        "addresses": int(addresses),
        "complaints": int(complaints),
        "checks": int(checks),
        "risk_sources": int(risk_sources),
        "run_payloads": int(run_payloads),
        "alert_payloads": int(alert_payloads),
    }


def prune_future_data(conn, now: datetime | None = None) -> dict[str, int]:
    """删除未来日期和当前时刻之后的数据，避免提前生成未发生的数据。"""
    current = now or datetime.now(APP_TIMEZONE)
    tomorrow = datetime.combine(current.date() + timedelta(days=1), time.min)
    _, readings = db.execute(
        conn,
        "DELETE FROM iot_readings WHERE recorded_at > %s",
        (current.replace(tzinfo=None),),
    )
    _, batches = db.execute(
        conn,
        "DELETE FROM inventory_batches WHERE received_at >= %s",
        (tomorrow,),
    )
    _, checks = db.execute(
        conn,
        "DELETE FROM store_checks WHERE check_date >= %s",
        (current.date() + timedelta(days=1),),
    )
    _, complaints = db.execute(
        conn,
        "DELETE FROM after_sales WHERE complaint_date >= %s",
        (current.date() + timedelta(days=1),),
    )
    _, handling = db.execute(
        conn,
        "DELETE FROM risk_handling WHERE handling_date >= %s",
        (current.date() + timedelta(days=1),),
    )
    _, scores = db.execute(
        conn,
        "DELETE FROM risk_scores WHERE score_date >= %s",
        (current.date() + timedelta(days=1),),
    )
    return {
        "readings": int(readings),
        "batches": int(batches),
        "checks": int(checks),
        "complaints": int(complaints),
        "handling": int(handling),
        "scores": int(scores),
    }


def _ensure_recipient_seed(conn) -> int:
    """为当前数据库中实际存在的区补齐默认区域负责人，并清理失效的默认区配置。"""
    created = 0
    regions = db.fetch_all(
        conn,
        "SELECT DISTINCT region FROM stores WHERE status = 'active' AND region <> '' ORDER BY region",
    )
    parents = db.fetch_all(
        conn,
        "SELECT prefix, open_id FROM push_recipients "
        "WHERE match_field = 'region' AND enabled = 1 AND open_id <> '' "
        "ORDER BY LENGTH(prefix) DESC, id",
    )
    for row in regions:
        region = str(row["region"])
        inherited_open_id = ""
        for parent in parents:
            parent_prefix = str(parent.get("prefix") or "")
            if parent_prefix and parent_prefix != region and region.startswith(parent_prefix):
                inherited_open_id = str(parent.get("open_id") or "")
                break
        _, rowcount = db.execute(
            conn,
            "INSERT IGNORE INTO push_recipients (prefix, display_name, match_field, open_id, enabled) "
            "VALUES (%s, %s, 'region', '', 1)",
            (region, short_region_name(region)),
        )
        created += rowcount
        if inherited_open_id:
            db.execute(
                conn,
                "UPDATE push_recipients SET open_id = %s "
                "WHERE match_field = 'region' AND prefix = %s AND open_id = ''",
                (inherited_open_id, region),
            )
    db.execute(
        conn,
        "DELETE pr FROM push_recipients pr LEFT JOIN stores s ON s.region = pr.prefix "
        "WHERE pr.match_field = 'region' AND pr.open_id = '' AND s.id IS NULL",
    )
    return created


def seed_data(
    force: bool = False,
    random_seed: int = 20261206,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, Any]:
    conn = db.connect()
    try:
        existing = int(db.scalar(conn, "SELECT COUNT(*) FROM stores") or 0)
        if existing and not force:
            recipients_created = _ensure_recipient_seed(conn)
            conn.commit()
            return {
                "status": "skipped",
                "reason": "stores already exist",
                "stores": existing,
                "recipients_created": recipients_created,
            }
        if force:
            _delete_demo_rows(conn)

        rng = random.Random(random_seed)
        today = datetime.now(APP_TIMEZONE).date()
        dates = historical_dates(today, start_date, end_date)
        daily_anomaly_date = dates[-1] if dates else None

        stores: list[dict[str, Any]] = []
        store_index = 0
        for region, city, suffixes, region_manager in REGION_STORES:
            for suffix in suffixes:
                store_code = f"GM{store_index + 1:03d}"
                manager_name = STORE_MANAGER_NAMES[store_index % len(STORE_MANAGER_NAMES)]
                store = {
                    "store_code": store_code,
                    "name": f"奶茶门店{city}{suffix}",
                    "region": region,
                    "city": city,
                    "address": f"{city}{display_part(region.rsplit('-', 1)[-1], 3, city)}人民路{store_index + 1}号",
                    "manager_name": region_manager,
                    "manager_open_id": "",
                    "supervisor_name": manager_name,
                    "supervisor_open_id": "",
                    "status": "active",
                    "index": store_index,
                }
                store_id, _ = db.execute(
                    conn,
                    "INSERT INTO stores (store_code, name, region, city, address, manager_name, manager_open_id, "
                    "supervisor_name, supervisor_open_id, status) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        store["store_code"], store["name"], store["region"], store["city"], store["address"],
                        store["manager_name"], store["manager_open_id"], store["supervisor_name"],
                        store["supervisor_open_id"], store["status"],
                    ),
                )
                store["id"] = store_id
                stores.append(store)
                store_index += 1

        iot_rows: list[tuple[Any, ...]] = []
        batch_rows: list[tuple[Any, ...]] = []
        check_rows: list[tuple[Any, ...]] = []
        after_sales_rows: list[tuple[Any, ...]] = []
        handling_rows: list[tuple[Any, ...]] = []

        for store in stores:
            index = int(store["index"])
            plan = _daily_store_plan(index, daily_anomaly_date) if daily_anomaly_date else {}
            base_temperature = 4.0 + rng.uniform(-0.6, 0.6)
            for day_index, day in enumerate(dates):
                if daily_anomaly_date is not None and day == daily_anomaly_date:
                    day_plan = _daily_store_plan(index, day)
                else:
                    day_plan = {}
                day_start = datetime.combine(day, time.min)
                for minute in range(0, 24 * 60, 5):
                    moment = time(minute // 60, minute % 60)
                    override = _temperature_override(day_plan, moment)
                    if override is not None:
                        temperature = override
                    else:
                        temperature = (
                            base_temperature
                            + 0.25 * math.sin((minute / 1440.0) * 2 * math.pi + index)
                            + rng.uniform(-0.15, 0.15)
                        )
                    temperature = round(max(1.5, min(12.0, temperature)), 1)
                    status = "alarm" if temperature > 8.0 else "online"
                    iot_rows.append(
                        (
                            store["id"],
                            "FRIDGE-01",
                            day_start + timedelta(minutes=minute),
                            temperature,
                            status,
                        )
                    )

                for product_index, (sku, product_name, supplier, stock_qty, unit) in enumerate(PRODUCTS):
                    batch_id = f"{store['store_code']}-{day.strftime('%Y%m%d')}-{sku}"
                    expiry_at = datetime.combine(day + timedelta(days=4 + product_index), time(18, 0))
                    batch_status = "consumed"
                    batch_rows.append(
                        (
                            store["id"],
                            batch_id,
                            sku,
                            product_name,
                            supplier,
                            datetime.combine(day, time(8, 0)),
                            expiry_at,
                            stock_qty,
                            unit,
                            batch_status,
                        )
                    )

                if not (day == daily_anomaly_date and day_plan.get("check_missing")):
                    check_rows.append(
                        (
                            store["id"],
                            day,
                            "冰箱温度点检",
                            1,
                            datetime.combine(day, time(6, 30)),
                            "已完成",
                        )
                    )

                if day == daily_anomaly_date and day_plan.get("complaints"):
                    for complaint_type, count, refund, summary in day_plan["complaints"]:
                        batch_id = f"{store['store_code']}-{day.strftime('%Y%m%d')}-MILK"
                        after_sales_rows.append(
                            (store["id"], day, complaint_type, count, refund, batch_id, summary)
                        )
                elif day == daily_anomaly_date and index in (0, 15):
                    after_sales_rows.append(
                        (store["id"], day, "服务慢", 1, 0.0, None, "顾客反馈出杯等待时间较长")
                    )
                elif rng.random() < 0.22:
                    complaint_type = rng.choice(["服务慢", "少冰", "排队久", "口味淡"])
                    after_sales_rows.append(
                        (store["id"], day, complaint_type, 1, round(rng.uniform(0, 6), 2), None, "普通服务反馈")
                    )

            if plan and daily_anomaly_date is not None:
                handling = _daily_handling(plan, store, daily_anomaly_date)
                handling_rows.append(
                    (
                        store["id"],
                        daily_anomaly_date,
                        handling["status"],
                        handling["handler_name"],
                        "",
                        handling["note"],
                        handling["handled_at"],
                        handling["verified_at"],
                    )
                )

        db.insert_rows(
            conn,
            "iot_readings",
            ("store_id", "device_id", "recorded_at", "temperature_c", "status"),
            iot_rows,
        )
        db.insert_rows(
            conn,
            "inventory_batches",
            ("store_id", "batch_id", "sku", "product_name", "supplier", "received_at", "expiry_at", "stock_qty", "unit", "status"),
            batch_rows,
        )
        db.insert_rows(
            conn,
            "store_checks",
            ("store_id", "check_date", "check_item", "completed", "checked_at", "note"),
            check_rows,
        )
        db.insert_rows(
            conn,
            "after_sales",
            ("store_id", "complaint_date", "complaint_type", "count", "refund_amount", "batch_id", "summary"),
            after_sales_rows,
        )
        db.insert_rows(
            conn,
            "risk_handling",
            ("store_id", "handling_date", "status", "handler_name", "handler_open_id", "note", "handled_at", "verified_at"),
            handling_rows,
        )
        recipients_created = _ensure_recipient_seed(conn)
        conn.commit()

        counts = {
            "stores": len(stores),
            "iot_readings": len(iot_rows),
            "inventory_batches": len(batch_rows),
            "store_checks": len(check_rows),
            "after_sales": len(after_sales_rows),
            "risk_handling": len(handling_rows),
            "push_recipients": recipients_created,
        }
        return {
            "status": "created",
            "simulation_start_date": dates[0].isoformat() if dates else "",
            "simulation_end_date": dates[-1].isoformat() if dates else "",
            "dates": [day.isoformat() for day in dates],
            "daily_anomaly_date": daily_anomaly_date.isoformat() if daily_anomaly_date else "",
            "realtime_anomaly_date": "",
            "counts": counts,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_seed() -> dict[str, Any]:
    conn = db.connect()
    try:
        existing = int(db.scalar(conn, "SELECT COUNT(*) FROM stores") or 0)
        handling_count = int(db.scalar(conn, "SELECT COUNT(*) FROM risk_handling") or 0)
        expected_history = historical_dates()
        today_start = datetime.combine(datetime.now(APP_TIMEZONE).date(), time.min)
        history_rows = db.fetch_all(
            conn,
            "SELECT DISTINCT DATE(recorded_at) AS day FROM iot_readings WHERE recorded_at < %s",
            (today_start,),
        )
        actual_history = {
            day
            for row in history_rows
            if (day := _as_date(row.get("day"))) is not None
        }
        needs_refresh = existing > 0 and (
            (bool(expected_history) and not set(expected_history).issubset(actual_history))
            or (bool(expected_history) and handling_count == 0)
        )
        branding_repaired = repair_demo_branding(conn)
        repaired = repair_region_labels(conn)
        wording_repaired = repair_runtime_wording(conn)
        pruned = prune_future_data(conn)
        conn.commit()
    finally:
        conn.close()
    if needs_refresh:
        result = seed_data(force=True)
        result["refresh_reason"] = "数据日期过期或缺少处理记录"
    else:
        result = seed_data(force=False)
    if branding_repaired["stores"] or branding_repaired["suppliers"]:
        result["branding_repaired"] = branding_repaired
    if repaired["stores"] or repaired["recipients"]:
        result["repaired"] = repaired
    if any(wording_repaired.values()):
        result["wording_repaired"] = wording_repaired
    if any(pruned.values()):
        result["pruned"] = pruned
    return result


def force_seed() -> dict[str, Any]:
    return seed_data(force=True)


def data_stats() -> dict[str, Any]:
    conn = db.connect()
    try:
        store_count = int(db.scalar(conn, "SELECT COUNT(*) FROM stores") or 0)
        latest = db.scalar(conn, "SELECT MAX(recorded_at) FROM iot_readings")
        return {"stores": store_count, "latest_reading_at": latest}
    finally:
        conn.close()
