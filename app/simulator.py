from __future__ import annotations

import logging
import math
import os
import threading
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any, Iterable

from . import db
from .config import APP_TIMEZONE, simulation_window


logger = logging.getLogger(__name__)

HIGH_WINDOW_SECONDS = 45 * 60
MEDIUM_WINDOW_SECONDS = 120 * 60
COMPLAINT_WINDOW_SECONDS = 15 * 60
CHECK_WINDOW_SECONDS = 30 * 60
CURRENT_DAY_STEP_MINUTES = 10

DAILY_PRODUCTS = (
    ("MILK", "鲜奶", "华东冷链", 12.0, "箱"),
    ("TEA", "茶汤基底", "奶茶中央仓", 8.0, "桶"),
    ("FRUIT", "鲜果", "鲜果供应链", 6.0, "箱"),
)
FOOD_SAFETY_COMPLAINTS = (
    ("发酸", 18.0, "顾客反馈饮品有明显酸味"),
    ("异味", 25.0, "顾客反馈原料有异味"),
    ("异物", 30.0, "顾客反馈饮品中存在异物"),
)


@dataclass(frozen=True)
class SimulationResult:
    tick_at: datetime
    stores: int
    readings: int
    alarms: int
    complaints: int
    checks: int


def simulator_enabled() -> bool:
    value = os.getenv("SIMULATOR_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def simulator_interval_seconds() -> int:
    try:
        value = int(os.getenv("SIMULATOR_INTERVAL_SECONDS", "600"))
    except ValueError:
        value = 600
    return max(10, min(value, 3600))


def in_simulation_window(moment: datetime) -> bool:
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=APP_TIMEZONE)
    window_start, window_end = simulation_window(aware)
    return window_start <= aware.date() <= window_end


def _fraction(seed: int) -> float:
    value = math.sin(seed * 12.9898 + 78.233) * 43758.5453
    return value - math.floor(value)


def _window_id(moment: datetime, seconds: int) -> int:
    return int(moment.timestamp() // max(1, seconds))


def _window_start(moment: datetime, seconds: int) -> datetime:
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=APP_TIMEZONE)
    return datetime.fromtimestamp(_window_id(moment, seconds) * seconds, tz=aware.tzinfo)


def _select_store(stores: list[dict[str, Any]], window_id: int, salt: int) -> dict[str, Any] | None:
    if not stores:
        return None
    return stores[(window_id * 37 + salt) % len(stores)]


def anomaly_store_ids(stores: list[dict[str, Any]], moment: datetime) -> tuple[int, int]:
    """选出当前高温和持续中温门店，保证两类样本始终各有一家。"""
    if not stores:
        return 0, 0
    high_store = _select_store(stores, _window_id(moment, HIGH_WINDOW_SECONDS), 11)
    medium_store = _select_store(stores, _window_id(moment, MEDIUM_WINDOW_SECONDS), 29)
    high_id = int(high_store["id"]) if high_store else 0
    medium_id = int(medium_store["id"]) if medium_store else 0
    if medium_id == high_id and len(stores) > 1:
        medium_id = int(stores[(stores.index(medium_store) + 1) % len(stores)]["id"])
    return high_id, medium_id


def temperature_for_store(
    store: dict[str, Any],
    store_index: int,
    moment: datetime,
    high_store_id: int,
    medium_store_id: int,
) -> tuple[float, str]:
    store_id = int(store["id"])
    minute_key = int(moment.timestamp() // 60)
    cycle = math.sin((moment.hour * 60 + moment.minute) / 1440 * 2 * math.pi + store_index * 0.67)
    noise = (_fraction(store_id * 1009 + minute_key) - 0.5) * 0.3
    if store_id == high_store_id:
        temperature = 8.7 + 0.6 * (0.5 + 0.5 * math.sin(minute_key / 7 + store_index))
        return round(temperature, 1), "alarm"
    if store_id == medium_store_id:
        temperature = 6.7 + 0.45 * (0.5 + 0.5 * math.sin(minute_key / 11 + store_index))
        return round(temperature, 1), "online"
    temperature = 4.0 + 0.55 * cycle + noise
    return round(max(1.5, min(5.2, temperature)), 1), "online"


def _reading_rows(
    stores: list[dict[str, Any]],
    moment: datetime,
    high_store_id: int,
    medium_store_id: int,
) -> list[tuple[Any, ...]]:
    recorded_at = moment.replace(tzinfo=None)
    rows: list[tuple[Any, ...]] = []
    for index, store in enumerate(stores):
        temperature, status = temperature_for_store(
            store,
            index,
            moment,
            high_store_id,
            medium_store_id,
        )
        rows.append((int(store["id"]), "FRIDGE-01", recorded_at, temperature, status))
    return rows


class Simulator:
    """按真实时间持续写入当天门店数据，所有记录使用当前时间戳。"""

    def __init__(
        self,
        interval_seconds: int | None = None,
        enabled: bool | None = None,
    ) -> None:
        self.interval_seconds = max(10, min(int(interval_seconds or simulator_interval_seconds()), 3600))
        self.enabled = simulator_enabled() if enabled is None else bool(enabled)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_complaint_window = -1
        self._last_check_window = -1
        self._daily_batches_date = None
        self._prepared = False
        self.last_tick_at: datetime | None = None
        self.last_error: str | None = None
        self.last_result: SimulationResult | None = None

    def start(self) -> None:
        if not self.enabled or (self._thread and self._thread.is_alive()):
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="data-simulator", daemon=True)
        self._thread.start()
        logger.info("data simulator started interval_seconds=%s", self.interval_seconds)

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def status(self) -> dict[str, Any]:
        window_start, window_end = simulation_window()
        return {
            "enabled": self.enabled,
            "running": bool(self._thread and self._thread.is_alive()),
            "interval_seconds": self.interval_seconds,
            "window_start": window_start.isoformat(),
            "window_end": window_end.isoformat(),
            "window_active": in_simulation_window(datetime.now(APP_TIMEZONE)),
            "last_tick_at": self.last_tick_at.isoformat() if self.last_tick_at else None,
            "last_error": self.last_error,
            "last_result": (
                {
                    "stores": self.last_result.stores,
                    "readings": self.last_result.readings,
                    "alarms": self.last_result.alarms,
                    "complaints": self.last_result.complaints,
                    "checks": self.last_result.checks,
                }
                if self.last_result
                else None
            ),
        }

    def _run(self) -> None:
        while not self._stop.is_set():
            if not self._prepared:
                try:
                    self.prepare()
                    self._prepared = True
                except Exception as exc:  # noqa: BLE001 - keep retrying without killing the app
                    self.last_error = f"{type(exc).__name__}: {exc}"
                    logger.warning("data simulator prepare failed error=%s", self.last_error)
                    self._stop.wait(min(10, self.interval_seconds))
                    continue
            try:
                self.tick()
                self.last_error = None
            except Exception as exc:  # noqa: BLE001 - simulator failure must not stop the app
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.exception("data simulator tick failed")
            self._stop.wait(self.interval_seconds)
            self._prepared = False

    def prepare(self, now: datetime | None = None) -> int:
        """按当前日期重建今天前后五天的十分钟粒度样本。"""
        moment = now or datetime.now(APP_TIMEZONE)
        conn = db.connect()
        try:
            window_start_date, window_end_date = simulation_window(moment)
            db.execute(
                conn,
                "DELETE FROM iot_readings",
            )
            if not in_simulation_window(moment):
                conn.commit()
                logger.info(
                    "data simulator outside window start=%s end=%s now=%s",
                    window_start_date,
                    window_end_date,
                    moment.date(),
                )
                return 0
            stores = db.fetch_all(conn, "SELECT * FROM stores WHERE status = 'active' ORDER BY id")
            if not stores:
                conn.commit()
                return 0
            rows: list[tuple[Any, ...]] = []
            step = timedelta(minutes=CURRENT_DAY_STEP_MINUTES)
            current_day = moment.date()
            day = window_start_date
            while day <= window_end_date:
                day_start = datetime.combine(day, time.min, tzinfo=moment.tzinfo)
                day_end = day_start + timedelta(days=1)
                slot = day_start
                while slot < day_end:
                    if day == current_day and slot > moment.replace(second=0, microsecond=0):
                        break
                    high_store_id, medium_store_id = anomaly_store_ids(stores, slot)
                    rows.extend(
                        _reading_rows(
                            stores,
                            slot,
                            high_store_id,
                            medium_store_id,
                        )
                    )
                    slot += step
                day += timedelta(days=1)
            inserted = db.insert_rows_ignore(
                conn,
                "iot_readings",
                ("store_id", "device_id", "recorded_at", "temperature_c", "status"),
                rows,
            )
            self._ensure_daily_batches(conn, stores, moment)
            conn.commit()
            self._daily_batches_date = moment.date()
            logger.info(
                "data simulator rebuilt stores=%s readings=%s start=%s end=%s",
                len(stores),
                inserted,
                window_start_date,
                window_end_date,
            )
            self._prepared = True
            return inserted
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def tick(self, now: datetime | None = None) -> SimulationResult:
        moment = now or datetime.now(APP_TIMEZONE)
        recorded_at = moment.replace(tzinfo=None)
        if not in_simulation_window(moment):
            return SimulationResult(recorded_at, 0, 0, 0, 0, 0)
        conn = db.connect()
        try:
            stores = db.fetch_all(conn, "SELECT * FROM stores WHERE status = 'active' ORDER BY id")
            if not stores:
                result = SimulationResult(recorded_at, 0, 0, 0, 0, 0)
                self._record_tick(conn, result)
                conn.commit()
                self.last_tick_at = recorded_at
                self.last_result = result
                return result

            high_store_id, medium_store_id = anomaly_store_ids(stores, moment)
            rows = _reading_rows(stores, moment, high_store_id, medium_store_id)
            inserted = db.insert_rows_ignore(
                conn,
                "iot_readings",
                ("store_id", "device_id", "recorded_at", "temperature_c", "status"),
                rows,
            )
            alarms = sum(1 for row in rows if str(row[4]) == "alarm")
            complaints = self._maybe_add_complaint(conn, stores, moment)
            checks = self._maybe_update_check(conn, stores, moment)
            self._ensure_daily_batches(conn, stores, moment)

            result = SimulationResult(
                tick_at=recorded_at,
                stores=len(stores),
                readings=inserted,
                alarms=alarms,
                complaints=complaints,
                checks=checks,
            )
            self._record_tick(conn, result)
            conn.commit()
            self._daily_batches_date = moment.date()
            self.last_tick_at = recorded_at
            self.last_result = result
            return result
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _record_tick(self, conn, result: SimulationResult) -> None:
        db.execute(
            conn,
            "INSERT INTO simulation_ticks "
            "(tick_at, stores_count, readings_count, alarm_count, complaint_count, check_count, status, message) "
            "VALUES (%s, %s, %s, %s, %s, %s, 'success', %s)",
            (
                result.tick_at,
                result.stores,
                result.readings,
                result.alarms,
                result.complaints,
                result.checks,
                "",
            ),
        )

    def _maybe_add_complaint(self, conn, stores: list[dict[str, Any]], moment: datetime) -> int:
        window = _window_id(moment, COMPLAINT_WINDOW_SECONDS)
        if window == self._last_complaint_window:
            return 0
        self._last_complaint_window = window
        if _fraction(window * 17 + 3) >= 0.62:
            return 0
        store = _select_store(stores, window, 41)
        if store is None:
            return 0
        is_food_safety = _fraction(window * 31 + 9) < 0.45
        if is_food_safety:
            complaint_type, refund, summary = FOOD_SAFETY_COMPLAINTS[window % len(FOOD_SAFETY_COMPLAINTS)]
            summary = f"顾客反馈 {_window_start(moment, COMPLAINT_WINDOW_SECONDS):%H:%M}：{summary}"
            batch_id = f"{store['store_code']}-{moment:%Y%m%d}-MILK"
        else:
            complaint_type = ("服务慢", "少冰", "排队久", "口味淡")[window % 4]
            refund = round(_fraction(window * 43 + 5) * 6, 2)
            summary = f"顾客反馈 {_window_start(moment, COMPLAINT_WINDOW_SECONDS):%H:%M}：普通服务反馈"
            batch_id = None
        exists = int(
            db.scalar(
                conn,
                "SELECT COUNT(*) FROM after_sales WHERE store_id = %s AND complaint_date = %s AND summary = %s",
                (int(store["id"]), moment.date(), summary),
            )
            or 0
        )
        if exists:
            return 0
        db.execute(
            conn,
            "INSERT INTO after_sales (store_id, complaint_date, complaint_type, count, refund_amount, batch_id, summary) "
            "VALUES (%s, %s, %s, 1, %s, %s, %s)",
            (int(store["id"]), moment.date(), complaint_type, refund, batch_id, summary),
        )
        return 1

    def _maybe_update_check(self, conn, stores: list[dict[str, Any]], moment: datetime) -> int:
        window = _window_id(moment, CHECK_WINDOW_SECONDS)
        if window == self._last_check_window:
            return 0
        self._last_check_window = window
        store = _select_store(stores, window, 53)
        if store is None:
            return 0
        db.execute(
            conn,
            "INSERT INTO store_checks (store_id, check_date, check_item, completed, checked_at, note) "
            "VALUES (%s, %s, '冰箱温度点检', 1, %s, %s) "
            "ON DUPLICATE KEY UPDATE completed = 1, checked_at = VALUES(checked_at), note = VALUES(note)",
            (
                int(store["id"]),
                moment.date(),
                moment.replace(tzinfo=None),
                f"自动点检 {moment:%H:%M}",
            ),
        )
        return 1

    def _ensure_daily_batches(self, conn, stores: Iterable[dict[str, Any]], moment: datetime) -> int:
        if self._daily_batches_date == moment.date():
            return 0
        rows: list[tuple[Any, ...]] = []
        for store in stores:
            for product_index, (sku, product_name, supplier, stock_qty, unit) in enumerate(DAILY_PRODUCTS):
                batch_id = f"{store['store_code']}-{moment:%Y%m%d}-{sku}"
                received_at = moment.replace(hour=8, minute=0, second=0, microsecond=0, tzinfo=None)
                expiry_at = (moment + timedelta(days=4 + product_index)).replace(
                    hour=18,
                    minute=0,
                    second=0,
                    microsecond=0,
                    tzinfo=None,
                )
                rows.append(
                    (
                        int(store["id"]),
                        batch_id,
                        sku,
                        product_name,
                        supplier,
                        received_at,
                        expiry_at,
                        stock_qty,
                        unit,
                        "in_stock",
                    )
                )
        inserted = db.insert_rows_ignore(
            conn,
            "inventory_batches",
            (
                "store_id",
                "batch_id",
                "sku",
                "product_name",
                "supplier",
                "received_at",
                "expiry_at",
                "stock_qty",
                "unit",
                "status",
            ),
            rows,
        )
        return inserted
