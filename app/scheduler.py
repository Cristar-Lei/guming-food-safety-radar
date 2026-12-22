from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

from . import agent, chat_archive, db, feishu, quiet_hours, realtime, recipients, risk_agent, schedule_logic, settings
from .card import (
    build_quiet_card,
    build_quiet_text,
    build_realtime_card,
    build_realtime_text,
    build_todo_card,
    build_todo_text,
)
from .config import APP_TIMEZONE


logger = logging.getLogger(__name__)

DAILY_RUN_MAX_ATTEMPTS = 3
DAILY_RUN_RETRY_COOLDOWN_SECONDS = 600


def _parse_scan_time(raw: str) -> datetime | None:
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=APP_TIMEZONE)


def _payload_has_delivery(payload_json: str | None) -> bool:
    """日报至少有一张卡片成功投递后，不在当天自动重试，避免重复打扰。"""
    if not payload_json:
        return False
    try:
        items = json.loads(payload_json)
    except (TypeError, ValueError):
        return False
    if not isinstance(items, list):
        return False
    for item in items:
        if not isinstance(item, dict):
            continue
        target = str(item.get("target") or "").strip()
        if target and target != "preview":
            return True
    return False


def _realtime_candidates(risks: list[Any], min_level: str) -> list[Any]:
    return [
        risk
        for risk in risks
        if risk.level in {"low", "medium", "high", "severe"}
        and risk.score > 0
        and realtime.meets_min_level(risk.level, min_level)
    ]


def _effective_realtime_interval(
    normal_seconds: int,
    quiet_seconds: int,
    quiet_active: bool,
    has_pending_quiet: bool,
) -> int:
    """静默期用静默间隔；静默结束后有待推送记录时用两者中更短的间隔尽快补发。"""
    if quiet_active:
        return quiet_seconds
    if has_pending_quiet:
        return min(normal_seconds, quiet_seconds)
    return normal_seconds


class Scheduler:
    def __init__(self, interval_seconds: int = 5) -> None:
        self.interval_seconds = max(1, int(interval_seconds))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="risk-push")
        self.last_tick_at: datetime | None = None
        self.last_error: str | None = None
        self._last_realtime_check: datetime | None = None
        self._last_pending_quiet_probe_at: datetime | None = None
        self._last_recipient_sync_at: float | None = None
        self._last_archive_skip_reason = ""

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="risk-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._executor.shutdown(wait=False, cancel_futures=True)
        if self._thread:
            self._thread.join(timeout=3)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
                self.last_error = None
            except Exception as exc:  # noqa: BLE001 - scheduler must keep running
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.exception("scheduler_tick_failed")
            self._stop.wait(self.interval_seconds)

    def tick(self, now: datetime | None = None) -> list[int]:
        now = now or datetime.now(APP_TIMEZONE)
        started: list[int] = []
        conn = db.connect()
        try:
            schedules = db.fetch_all(
                conn,
                "SELECT id, name, time_of_day, enabled FROM push_schedules "
                "WHERE enabled = 1 ORDER BY id ASC LIMIT 1",
            )
            for schedule in schedules:
                if not schedule_logic.is_schedule_reached(now, schedule["time_of_day"]):
                    continue
                run_id = self._claim_daily_run(conn, schedule, now)
                if run_id:
                    started.append(run_id)
                    self._executor.submit(self._execute_run, run_id)
            self._maybe_run_chat_archive(conn, now)
            self._maybe_run_realtime(conn, now)
            return started
        finally:
            conn.close()
            self.last_tick_at = now

    def _claim_daily_run(self, conn, schedule: dict[str, Any], now: datetime) -> int | None:
        """领取当天的日报任务；失败且未成功投递时按冷却时间自动补试。

        通过 (schedule_id, run_date, slot) 唯一键保证同一计划时段只有一条任务；
        失败任务复用原记录重试，后台仍能看到完整历史。
        """
        slot = schedule_logic.parse_time_of_day(schedule["time_of_day"])
        run_id, rowcount = db.execute(
            conn,
            "INSERT IGNORE INTO push_runs "
            "(schedule_id, run_date, slot, trigger_type, status, attempts, started_at) "
            "VALUES (%s, %s, %s, 'scheduled', 'running', 1, %s)",
            (schedule["id"], now.date(), slot, now.replace(tzinfo=None)),
        )
        conn.commit()
        if rowcount == 1 and run_id:
            return int(run_id)

        existing = db.fetch_one(
            conn,
            "SELECT id, status, attempts, payload_json, finished_at FROM push_runs "
            "WHERE schedule_id = %s AND run_date = %s AND slot = %s",
            (schedule["id"], now.date(), slot),
        )
        if not existing or str(existing.get("status")) != "failed":
            return None
        attempts = int(existing.get("attempts") or 1)
        if attempts >= DAILY_RUN_MAX_ATTEMPTS:
            return None
        if _payload_has_delivery(existing.get("payload_json")):
            return None
        finished_at = existing.get("finished_at")
        if isinstance(finished_at, datetime):
            elapsed = (now.replace(tzinfo=None) - finished_at).total_seconds()
            if elapsed < DAILY_RUN_RETRY_COOLDOWN_SECONDS:
                return None

        retry_id, updated = db.execute(
            conn,
            "UPDATE push_runs SET status = 'running', attempts = attempts + 1, "
            "started_at = %s, finished_at = NULL, report_date = NULL, message = NULL, "
            "payload_json = NULL, error = NULL "
            "WHERE id = %s AND status = 'failed' AND attempts = %s",
            (now.replace(tzinfo=None), int(existing["id"]), attempts),
        )
        conn.commit()
        if updated != 1:
            return None
        logger.info(
            "daily_run_retry run_id=%s attempt=%s schedule_id=%s",
            int(existing["id"]),
            attempts + 1,
            schedule["id"],
        )
        return int(existing["id"])

    def run_now(self, trigger_type: str = "manual") -> int:
        now = datetime.now(APP_TIMEZONE)
        conn = db.connect()
        try:
            run_id, _ = db.execute(
                conn,
                "INSERT INTO push_runs (schedule_id, run_date, slot, trigger_type, status, started_at) "
                "VALUES (NULL, %s, NULL, %s, 'running', %s)",
                (now.date(), trigger_type, now.replace(tzinfo=None)),
            )
            conn.commit()
        finally:
            conn.close()
        self._execute_run(run_id)
        return run_id

    def _delivery_target(self, conn) -> feishu.FeishuTarget | None:
        """日报和实时告警统一发到配置群；区域 Open ID 只用于卡片内 @ 提醒。"""
        return settings.get_feishu_target(conn)

    def _sync_recipient_open_ids(self, conn, force: bool = False) -> int:
        """群昵称匹配到区域负责人后自动补齐 Open ID，避免卡片只显示纯文本 @。"""
        missing = int(
            db.scalar(
                conn,
                "SELECT COUNT(*) FROM push_recipients "
                "WHERE enabled = 1 AND match_field = 'region' AND open_id = ''",
            )
            or 0
        )
        if missing <= 0:
            return 0
        now = time.monotonic()
        if not force and self._last_recipient_sync_at is not None and now - self._last_recipient_sync_at < 300:
            return 0
        self._last_recipient_sync_at = now

        status = settings.get_feishu_status(conn)
        app_id, app_secret = settings.get_feishu_app_credentials(conn)
        chat_id = str(status.get("chat_id") or "").strip()
        if not app_id or not app_secret or not chat_id:
            return 0
        try:
            members = feishu.list_chat_members(app_id, app_secret, chat_id)
            result = recipients.sync_group_members(conn, chat_id, members)
            conn.commit()
        except Exception as exc:  # noqa: BLE001 - member sync must not block delivery
            conn.rollback()
            logger.warning("recipient_open_id_sync_failed error=%s: %s", type(exc).__name__, exc)
            return 0
        if result["matched"]:
            logger.info(
                "recipient_open_id_synced matches=%s members=%s missing=%s",
                result["matched"],
                result["members"],
                missing,
            )
        return int(result["matched"])

    def _execute_run(self, run_id: int) -> None:
        conn = db.connect()
        status = "failed"
        report_date = None
        message = ""
        payload_json = None
        error: str | None = None
        try:
            run = db.fetch_one(conn, "SELECT * FROM push_runs WHERE id = %s", (run_id,))
            if not run or run["status"] != "running":
                return
            report_date = risk_agent.daily_report_date()
            report_date, all_risks = risk_agent.analyze_all(conn, report_date)
            self._sync_recipient_open_ids(conn)
            groups = recipients.group_risks(conn, all_risks, include_normal=True)
            payload_items: list[dict[str, Any]] = []
            results: list[str] = []
            errors: list[str] = []
            sent_count = 0
            preview_count = 0
            failed_count = 0

            if not groups:
                status = "preview"
                message = "昨日没有可发送的门店食安日报。"
            else:
                for group in groups:
                    generated_at = datetime.now(APP_TIMEZONE)
                    insight = agent.stored_insight(
                        conn,
                        group.risks,
                        report_date,
                        kind="daily",
                        region=group.display_name,
                    )
                    for risk in group.risks:
                        risk_agent.save_ai_insight(
                            conn,
                            risk.store_id,
                            report_date,
                            insight.advice_by_store.get(risk.store_id),
                            insight.analysis_by_store.get(risk.store_id, ""),
                            insight.region_summary,
                            insight.source,
                            "daily",
                            risk.level,
                            risk.score,
                        )
                    card = build_todo_card(
                        group.display_name,
                        group.risks,
                        report_date,
                        generated_at,
                        group.open_id,
                        region=group.region,
                        insight=insight,
                        fallback_open_ids=group.open_ids,
                        fallback_names=group.manager_names,
                    )
                    text = build_todo_text(
                        group.display_name,
                        group.risks,
                        report_date,
                        generated_at,
                        group.open_id,
                        region=group.region,
                        insight=insight,
                        fallback_open_ids=group.open_ids,
                        fallback_names=group.manager_names,
                    )
                    try:
                        target = self._delivery_target(conn)
                        if target is None:
                            preview_count += 1
                            results.append(f"{group.display_name}：预览（未配置投递目标）")
                            payload_items.append(
                                {
                                    "recipient": group.display_name,
                                    "target": "preview",
                                    "card": card,
                                    "agent_source": insight.source,
                                    "agent_error": insight.error,
                                }
                            )
                            continue
                        result = feishu.send_card_to_target(target, card, text)
                        sent_count += 1
                        results.append(
                            f"{group.display_name}：已发送（{target.label} / {result.get('mode', 'interactive')}）"
                        )
                        payload_items.append(
                            {
                                "recipient": group.display_name,
                                "target": target.label,
                                "mode": result.get("mode", "interactive"),
                                "message": result.get("message", "ok"),
                                "card": card,
                                "agent_source": insight.source,
                                "agent_error": insight.error,
                            }
                        )
                    except Exception as exc:  # noqa: BLE001 - keep other recipients running
                        failed_count += 1
                        error_text = f"{type(exc).__name__}: {exc}"
                        errors.append(f"{group.display_name}：{error_text}")
                        results.append(f"{group.display_name}：失败（{error_text}）")
                        logger.exception("todo_push_failed recipient=%s", group.display_name)

                payload_json = json.dumps(payload_items, ensure_ascii=False)
                message = (
                    f"已生成 {len(groups)} 张城市日报卡片：成功 {sent_count}，预览 {preview_count}，失败 {failed_count}。\n"
                    + "\n".join(results)
                )
                if failed_count:
                    status = "failed"
                    error = "\n".join(errors)
                elif sent_count:
                    status = "success"
                else:
                    status = "preview"
        except Exception as exc:  # noqa: BLE001 - run state must record failure
            status = "failed"
            error = f"{type(exc).__name__}: {exc}"
            if not message:
                message = "本次推送失败，请查看错误信息和运行详情。"
        finally:
            try:
                db.execute(
                    conn,
                    "UPDATE push_runs SET status = %s, report_date = %s, message = %s, payload_json = %s, "
                    "error = %s, finished_at = %s WHERE id = %s",
                    (status, report_date, message, payload_json, error, datetime.now(APP_TIMEZONE).replace(tzinfo=None), run_id),
                )
                conn.commit()
            finally:
                conn.close()
        logger.info(
            "push_run_finished run_id=%s status=%s report_date=%s error=%s",
            run_id,
            status,
            report_date,
            error,
        )

    def _maybe_run_realtime(self, conn, now: datetime) -> list[int]:
        if not settings.get_int_setting(conn, "realtime_enabled", 1):
            return []
        quiet_enabled = settings.get_setting(conn, "realtime_quiet_enabled", "0") == "1"
        quiet_window = (
            quiet_hours.active_window(
                now,
                settings.get_setting(conn, "realtime_quiet_start", "22:00"),
                settings.get_setting(conn, "realtime_quiet_end", "08:00"),
            )
            if quiet_enabled
            else None
        )
        normal_interval = settings.get_realtime_interval_seconds(conn)
        quiet_interval = settings.get_realtime_quiet_interval_seconds(conn)
        saved_scan_at = _parse_scan_time(settings.get_setting(conn, "realtime_last_scan_at", ""))
        last_scan_at = saved_scan_at or self._last_realtime_check
        if saved_scan_at is not None:
            self._last_realtime_check = saved_scan_at
        pending_quiet = False
        if quiet_window is None and last_scan_at is not None:
            elapsed = (now - last_scan_at).total_seconds()
            if 0 <= elapsed < normal_interval and elapsed >= quiet_interval:
                probe_interval = min(60, quiet_interval)
                last_probe = self._last_pending_quiet_probe_at
                if last_probe is None or (now - last_probe).total_seconds() >= probe_interval:
                    self._last_pending_quiet_probe_at = now
                    pending_quiet = realtime.has_pending_quiet(conn, now)
        interval = _effective_realtime_interval(
            normal_interval,
            quiet_interval,
            quiet_window is not None,
            pending_quiet,
        )
        if last_scan_at and 0 <= (now - last_scan_at).total_seconds() < interval:
            return []
        self._last_realtime_check = now
        settings.set_setting(conn, "realtime_last_scan_at", now.isoformat())
        conn.commit()
        min_level = settings.get_setting(conn, "realtime_min_level", "low")
        if min_level not in realtime.LEVEL_RANK:
            min_level = "low"
        if quiet_window is None:
            flushed = self._flush_quiet_alerts(conn, now)
            if flushed:
                logger.info("realtime_quiet_flushed records=%s", flushed)
                return []

        report_date = risk_agent.realtime_report_date(now)
        latest_date = risk_agent.latest_data_date(conn)
        if not risk_agent.has_data_for_date(conn, report_date):
            logger.info(
                "realtime_scan_skipped reason=no_current_day_data report_date=%s latest_data_date=%s",
                report_date,
                latest_date,
            )
            return []
        report_date, all_risks = risk_agent.analyze_all(conn, report_date)
        candidates = _realtime_candidates(all_risks, min_level)

        if quiet_window is not None:
            recorded = realtime.record_quiet_alerts(conn, quiet_window.key, candidates, now)
            logger.info(
                "realtime_quiet_recorded window=%s records=%s candidates=%s",
                quiet_window.label,
                recorded,
                len(candidates),
            )
            return []
        if not candidates:
            return []

        self._sync_recipient_open_ids(conn)
        recipient_rows = recipients.load_recipients(conn)
        cycle_id = now.astimezone(APP_TIMEZONE).strftime("%Y%m%dT%H%M%S")
        sent: list[int] = []
        for risk in candidates:
            group = recipients.group_for_single_risk(risk, recipient_rows)
            try:
                target = self._delivery_target(conn)
            except Exception as exc:  # noqa: BLE001 - do not consume alert attempts on config errors
                logger.warning("realtime_target_unavailable store_id=%s error=%s", risk.store_id, exc)
                continue
            if target is None:
                continue
            alert_id = realtime.claim_alert(conn, risk, now, cycle_id)
            if alert_id is None:
                continue
            payload_json = None
            try:
                insight = agent.stored_insight(
                    conn,
                    [risk],
                    risk.report_date,
                    kind="realtime",
                    region=group.display_name,
                )
                risk_agent.save_ai_insight(
                    conn,
                    risk.store_id,
                    risk.report_date,
                    insight.advice_by_store.get(risk.store_id),
                    insight.analysis_by_store.get(risk.store_id, ""),
                    insight.region_summary,
                    insight.source,
                    "realtime",
                    risk.level,
                    risk.score,
                )
                card = build_realtime_card(
                    group.display_name,
                    risk,
                    now,
                    group.open_id,
                    group.region,
                    insight=insight,
                    fallback_open_ids=group.open_ids,
                    fallback_names=group.manager_names,
                )
                text = build_realtime_text(
                    group.display_name,
                    risk,
                    now,
                    group.open_id,
                    group.region,
                    insight=insight,
                    fallback_open_ids=group.open_ids,
                    fallback_names=group.manager_names,
                )
                payload_json = json.dumps(
                    {
                        "recipient": group.display_name,
                        "target": target.label,
                        "card": card,
                        "agent_source": insight.source,
                        "agent_error": insight.error,
                    },
                    ensure_ascii=False,
                )
                result = feishu.send_card_to_target(target, card, text)
                realtime.finish_alert(
                    conn,
                    alert_id,
                    "success",
                    f"实时推送成功（{target.label} / {result.get('mode', 'interactive')}）",
                    payload_json,
                    None,
                    now,
                )
                sent.append(alert_id)
            except Exception as exc:  # noqa: BLE001 - one alert must not stop the scheduler
                error_text = f"{type(exc).__name__}: {exc}"
                realtime.finish_alert(conn, alert_id, "failed", "实时推送失败", payload_json, error_text, now)
                logger.exception("realtime_push_failed store_id=%s", risk.store_id)
        return sent

    def _flush_quiet_alerts(self, conn, now: datetime) -> int:
        rows = realtime.pending_quiet_alerts(conn, now)
        if not rows:
            return 0
        alert_ids = [int(row["id"]) for row in rows]
        realtime.mark_quiet_sending(conn, alert_ids, now)
        try:
            target = self._delivery_target(conn)
        except Exception as exc:  # noqa: BLE001 - keep quiet records for retry
            error_text = f"{type(exc).__name__}: {exc}"
            realtime.finish_quiet_alerts(
                conn, alert_ids, "pending", "静默时段汇总等待重试", None, error_text, now
            )
            logger.warning("realtime_quiet_target_unavailable error=%s", error_text)
            return len(alert_ids)
        if target is None:
            realtime.finish_quiet_alerts(
                conn, alert_ids, "pending", "静默时段汇总等待飞书推送配置", None, "飞书推送未配置", now
            )
            return len(alert_ids)

        try:
            self._sync_recipient_open_ids(conn)
        except Exception as exc:  # noqa: BLE001 - keep quiet records for retry
            error_text = f"{type(exc).__name__}: {exc}"
            realtime.finish_quiet_alerts(
                conn, alert_ids, "pending", "静默时段汇总等待区域经理同步", None, error_text, now
            )
            logger.warning("realtime_quiet_recipient_sync_failed error=%s", error_text)
            return len(alert_ids)
        risks: list[Any] = []
        row_by_risk: dict[int, dict[str, Any]] = {}
        for row in rows:
            try:
                risk = realtime.risk_from_quiet_row(row)
            except Exception as exc:  # noqa: BLE001 - corrupt snapshot must not block the batch
                error_text = f"{type(exc).__name__}: {exc}"
                realtime.finish_quiet_alerts(
                    conn, [int(row["id"])], "pending", "静默时段汇总读取失败", None, error_text, now
                )
                logger.exception("realtime_quiet_snapshot_invalid alert_id=%s", row["id"])
                continue
            risks.append(risk)
            row_by_risk[id(risk)] = row

        by_date: dict[Any, list[Any]] = {}
        for risk in risks:
            by_date.setdefault(risk.report_date, []).append(risk)

        handled: set[int] = set()
        for report_date in sorted(by_date):
            date_risks = by_date[report_date]
            try:
                groups = recipients.group_quiet_risks(conn, date_risks)
            except Exception as exc:  # noqa: BLE001 - one date must not leave rows stuck
                error_text = f"{type(exc).__name__}: {exc}"
                date_ids = [int(row_by_risk[id(risk)]["id"]) for risk in date_risks]
                realtime.finish_quiet_alerts(
                    conn, date_ids, "pending", "静默时段汇总分组失败，等待重试", None, error_text, now
                )
                handled.update(date_ids)
                logger.exception("realtime_quiet_group_failed report_date=%s", report_date)
                continue
            for group in groups:
                group_risks = list(group.risks)
                group_ids = [int(row_by_risk[id(risk)]["id"]) for risk in group_risks]
                if not group_ids:
                    continue
                payload_json = None
                try:
                    insight = agent.stored_insight(
                        conn,
                        group_risks,
                        report_date,
                        kind="realtime",
                        region=group.display_name,
                    )
                    for risk in group_risks:
                        risk_agent.save_ai_insight(
                            conn,
                            risk.store_id,
                            risk.report_date,
                            insight.advice_by_store.get(risk.store_id),
                            insight.analysis_by_store.get(risk.store_id, ""),
                            insight.region_summary,
                            insight.source,
                            "realtime",
                            risk.level,
                            risk.score,
                        )
                    card = build_quiet_card(
                        group.display_name,
                        group_risks,
                        report_date,
                        now,
                        group.open_id,
                        group.region,
                        insight=insight,
                        fallback_open_ids=group.open_ids,
                        fallback_names=group.manager_names,
                    )
                    text = build_quiet_text(
                        group.display_name,
                        group_risks,
                        report_date,
                        now,
                        group.open_id,
                        group.region,
                        insight=insight,
                        fallback_open_ids=group.open_ids,
                        fallback_names=group.manager_names,
                    )
                    payload_json = json.dumps(
                        {
                            "recipient": group.display_name,
                            "target": target.label,
                            "quiet_window": True,
                            "card": card,
                            "agent_source": insight.source,
                            "agent_error": insight.error,
                        },
                        ensure_ascii=False,
                    )
                    result = feishu.send_card_to_target(target, card, text)
                    realtime.finish_quiet_alerts(
                        conn,
                        group_ids,
                        "success",
                        f"静默时段汇总推送成功（{target.label} / {result.get('mode', 'interactive')}）",
                        payload_json,
                        None,
                        now,
                    )
                    handled.update(group_ids)
                except Exception as exc:  # noqa: BLE001 - one city must not stop the batch
                    error_text = f"{type(exc).__name__}: {exc}"
                    realtime.finish_quiet_alerts(
                        conn, group_ids, "pending", "静默时段汇总推送失败，等待重试", payload_json, error_text, now
                    )
                    handled.update(group_ids)
                    logger.exception("realtime_quiet_push_failed region=%s", group.display_name)

        remaining = [alert_id for alert_id in alert_ids if alert_id not in handled]
        if remaining:
            realtime.finish_quiet_alerts(
                conn, remaining, "pending", "静默时段汇总未匹配到区域分组", None, "未匹配到区域分组", now
            )
        return len(alert_ids)

    def _note_archive_skip(self, reason: str, message: str, *args: Any) -> None:
        if reason == self._last_archive_skip_reason:
            return
        self._last_archive_skip_reason = reason
        logger.info(message, *args)

    def _maybe_run_chat_archive(self, conn, now: datetime) -> int | None:
        if not settings.get_int_setting(conn, "chat_archive_enabled", 1):
            self._note_archive_skip("disabled", "chat_archive_skipped reason=disabled")
            return None
        archive_time = settings.get_setting(conn, "chat_archive_time", "23:30")
        try:
            reached = schedule_logic.is_schedule_reached(now, archive_time)
        except (TypeError, ValueError):
            self._note_archive_skip(
                "invalid_schedule",
                "chat_archive_skipped reason=invalid_schedule time=%s",
                archive_time,
            )
            return None
        if not reached:
            self._last_archive_skip_reason = ""
            logger.debug("chat_archive_waiting now=%s scheduled=%s", now.isoformat(), archive_time)
            return None
        app_id, app_secret = settings.get_feishu_app_credentials(conn)
        chat_id = str(settings.get_feishu_status(conn).get("chat_id") or "").strip()
        if not app_id or not app_secret or not chat_id:
            self._note_archive_skip(
                "feishu_not_configured",
                "chat_archive_skipped reason=feishu_not_configured app_id=%s app_secret=%s chat_id=%s",
                bool(app_id),
                bool(app_secret),
                bool(chat_id),
            )
            return None
        run_id, created = chat_archive.create_run(conn, now, "scheduled")
        if not created or not run_id:
            self._note_archive_skip(
                f"existing_or_retry_wait:{run_id}",
                "chat_archive_skipped reason=existing_or_retry_wait run_id=%s",
                run_id,
            )
            return None
        self._last_archive_skip_reason = ""
        self._executor.submit(self._execute_chat_archive, run_id)
        logger.info("chat_archive_started run_id=%s scheduled=%s", run_id, archive_time)
        return run_id

    def _execute_chat_archive(self, run_id: int) -> None:
        try:
            result = chat_archive.execute_run(run_id)
            logger.info(
                "chat_archive_finished run_id=%s messages=%s doc_url=%s bitable_url=%s",
                run_id,
                result.get("message_count"),
                result.get("doc_url"),
                result.get("bitable_url"),
            )
        except Exception:  # noqa: BLE001 - archive failure must not stop the scheduler
            logger.exception("chat_archive_failed run_id=%s", run_id)

    def status(self) -> dict[str, Any]:
        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "interval_seconds": self.interval_seconds,
            "last_tick_at": self.last_tick_at.isoformat() if self.last_tick_at else None,
            "last_error": self.last_error,
            "last_realtime_check": self._last_realtime_check.isoformat() if self._last_realtime_check else None,
        }


def ensure_default_schedule(conn) -> None:
    count = int(db.scalar(conn, "SELECT COUNT(*) FROM push_schedules") or 0)
    if count == 0:
        db.execute(
            conn,
            "INSERT INTO push_schedules (name, time_of_day, enabled) VALUES (%s, %s, 1)",
            ("每日 09:00 昨日门店食安日报", "09:00:00"),
        )
        conn.commit()
