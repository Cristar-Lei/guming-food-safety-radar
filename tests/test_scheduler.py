from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import scheduler
from app.feishu import FeishuTarget
from app.config import APP_TIMEZONE


class SchedulerDeliveryTest(unittest.TestCase):
    def test_delivery_target_always_uses_configured_group(self) -> None:
        group_target = FeishuTarget(
            mode="app",
            app_id="cli_demo",
            app_secret="secret",
            chat_id="oc_demo_group",
        )
        with patch("app.scheduler.settings.get_feishu_target", return_value=group_target) as get_target:
            target = scheduler.Scheduler()._delivery_target(object())

        self.assertIs(target, group_target)
        self.assertEqual(target.chat_id, "oc_demo_group")
        self.assertEqual(target.open_id, "")
        get_target.assert_called_once()


class SchedulerRecipientSyncTest(unittest.TestCase):
    def test_syncs_region_open_id_from_group_nickname(self) -> None:
        conn = Mock()
        with (
            patch("app.scheduler.db.scalar", return_value=1),
            patch(
                "app.scheduler.settings.get_feishu_status",
                return_value={"chat_id": "oc_group"},
            ),
            patch(
                "app.scheduler.settings.get_feishu_app_credentials",
                return_value=("cli_test", "secret"),
            ),
            patch(
                "app.scheduler.feishu.list_chat_members",
                return_value=[{"member_id": "ou_liuning", "name": "西安雁塔区刘宁"}],
            ) as list_members,
            patch(
                "app.scheduler.recipients.sync_group_members",
                return_value={"matched": 1, "members": 1},
            ) as sync_members,
        ):
            synced = scheduler.Scheduler()._sync_recipient_open_ids(conn)

        self.assertEqual(synced, 1)
        list_members.assert_called_once_with("cli_test", "secret", "oc_group")
        sync_members.assert_called_once_with(
            conn,
            "oc_group",
            [{"member_id": "ou_liuning", "name": "西安雁塔区刘宁"}],
        )
        conn.commit.assert_called_once()


class SchedulerWindowTest(unittest.TestCase):
    def test_realtime_scan_uses_current_day_explicitly(self) -> None:
        conn = Mock()
        target = date(2026, 12, 6)
        with (
            patch("app.scheduler.settings.get_int_setting", return_value=1),
            patch("app.scheduler.settings.get_realtime_interval_seconds", return_value=60),
            patch("app.scheduler.settings.get_setting", return_value="medium"),
            patch("app.scheduler.risk_agent.realtime_report_date", return_value=target),
            patch("app.scheduler.risk_agent.latest_data_date", return_value=date(2026, 12, 13)),
            patch("app.scheduler.risk_agent.has_data_for_date", return_value=True),
            patch("app.scheduler.risk_agent.analyze_all", return_value=(target, [])) as analyze,
            patch("app.scheduler.realtime.pending_quiet_alerts", return_value=[]),
            patch("app.scheduler.settings.set_setting") as set_setting,
        ):
            now = datetime(2026, 12, 6, 10, 0, tzinfo=APP_TIMEZONE)
            sent = scheduler.Scheduler()._maybe_run_realtime(
                conn,
                now,
            )

        self.assertEqual(sent, [])
        analyze.assert_called_once_with(conn, target)
        set_setting.assert_called_once_with(conn, "realtime_last_scan_at", now.isoformat())

    def test_realtime_scan_waits_for_configured_interval(self) -> None:
        conn = Mock()
        now = datetime(2026, 12, 6, 10, 4, 59, tzinfo=APP_TIMEZONE)
        values = {
            "realtime_last_scan_at": "2026-12-06T10:00:00+08:00",
            "realtime_min_level": "medium",
        }
        with (
            patch("app.scheduler.settings.get_int_setting", return_value=1),
            patch("app.scheduler.settings.get_realtime_interval_seconds", return_value=300),
            patch(
                "app.scheduler.settings.get_setting",
                side_effect=lambda _conn, key, default="": values.get(key, default),
            ),
            patch("app.scheduler.realtime.has_pending_quiet", return_value=False),
            patch("app.scheduler.risk_agent.has_data_for_date") as has_data,
        ):
            sent = scheduler.Scheduler()._maybe_run_realtime(conn, now)

        self.assertEqual(sent, [])
        has_data.assert_not_called()

    def test_effective_realtime_interval_uses_quiet_and_pending_rules(self) -> None:
        self.assertEqual(scheduler._effective_realtime_interval(600, 60, False, False), 600)
        self.assertEqual(scheduler._effective_realtime_interval(600, 60, True, False), 60)
        self.assertEqual(scheduler._effective_realtime_interval(600, 60, False, True), 60)
        self.assertEqual(scheduler._effective_realtime_interval(30, 600, False, True), 30)

    def test_quiet_window_uses_quiet_scan_interval(self) -> None:
        conn = Mock()
        now = datetime(2026, 12, 6, 23, 5, tzinfo=APP_TIMEZONE)
        values = {
            "realtime_last_scan_at": "2026-12-06T23:00:00+08:00",
            "realtime_min_level": "low",
            "realtime_quiet_enabled": "1",
            "realtime_quiet_start": "22:00",
            "realtime_quiet_end": "08:00",
        }
        with (
            patch("app.scheduler.settings.get_int_setting", return_value=1),
            patch("app.scheduler.settings.get_realtime_interval_seconds", return_value=60),
            patch("app.scheduler.settings.get_realtime_quiet_interval_seconds", return_value=600),
            patch(
                "app.scheduler.settings.get_setting",
                side_effect=lambda _conn, key, default="": values.get(key, default),
            ),
            patch("app.scheduler.risk_agent.analyze_all") as analyze,
        ):
            sent = scheduler.Scheduler()._maybe_run_realtime(conn, now)

        self.assertEqual(sent, [])
        analyze.assert_not_called()

    def test_pending_quiet_alerts_bypass_long_normal_interval(self) -> None:
        conn = Mock()
        now = datetime(2026, 12, 7, 8, 5, tzinfo=APP_TIMEZONE)
        values = {
            "realtime_last_scan_at": "2026-12-07T08:00:00+08:00",
            "realtime_min_level": "low",
            "realtime_quiet_enabled": "0",
        }
        with (
            patch("app.scheduler.settings.get_int_setting", return_value=1),
            patch("app.scheduler.settings.get_realtime_interval_seconds", return_value=3600),
            patch("app.scheduler.settings.get_realtime_quiet_interval_seconds", return_value=300),
            patch(
                "app.scheduler.settings.get_setting",
                side_effect=lambda _conn, key, default="": values.get(key, default),
            ),
            patch("app.scheduler.settings.set_setting"),
            patch("app.scheduler.realtime.has_pending_quiet", return_value=True) as has_pending,
            patch("app.scheduler.realtime.pending_quiet_alerts", return_value=[]),
            patch("app.scheduler.risk_agent.latest_data_date", return_value=now.date()),
            patch("app.scheduler.risk_agent.has_data_for_date", return_value=True),
            patch("app.scheduler.risk_agent.analyze_all", return_value=(now.date(), [])) as analyze,
        ):
            sent = scheduler.Scheduler()._maybe_run_realtime(conn, now)

        self.assertEqual(sent, [])
        has_pending.assert_called_once_with(conn, now)
        analyze.assert_called_once()

    def test_realtime_scan_runs_at_interval_boundary(self) -> None:
        conn = Mock()
        now = datetime(2026, 12, 6, 10, 5, tzinfo=APP_TIMEZONE)
        values = {
            "realtime_last_scan_at": "2026-12-06T10:00:00+08:00",
            "realtime_min_level": "medium",
        }
        with (
            patch("app.scheduler.settings.get_int_setting", return_value=1),
            patch("app.scheduler.settings.get_realtime_interval_seconds", return_value=300),
            patch(
                "app.scheduler.settings.get_setting",
                side_effect=lambda _conn, key, default="": values.get(key, default),
            ),
            patch("app.scheduler.settings.set_setting"),
            patch("app.scheduler.realtime.pending_quiet_alerts", return_value=[]),
            patch("app.scheduler.risk_agent.latest_data_date", return_value=date(2026, 12, 6)),
            patch("app.scheduler.risk_agent.has_data_for_date", return_value=False) as has_data,
        ):
            sent = scheduler.Scheduler()._maybe_run_realtime(conn, now)

        self.assertEqual(sent, [])
        has_data.assert_called_once()

    def test_realtime_candidates_only_include_configured_level_and_above(self) -> None:
        risks = [
            Mock(level="normal", score=0),
            Mock(level="low", score=20),
            Mock(level="medium", score=40),
            Mock(level="high", score=70),
            Mock(level="severe", score=95),
        ]

        high = scheduler._realtime_candidates(risks, "high")
        low = scheduler._realtime_candidates(risks, "low")

        self.assertEqual([risk.level for risk in high], ["high", "severe"])
        self.assertEqual([risk.level for risk in low], ["low", "medium", "high", "severe"])


class SchedulerDailyPushTest(unittest.TestCase):
    def test_configured_time_creates_one_scheduled_run(self) -> None:
        conn = Mock()
        instance = scheduler.Scheduler()
        instance._executor = Mock()
        schedule = {"id": 3, "name": "每日城市食安日报", "time_of_day": timedelta(hours=9), "enabled": 1}
        with (
            patch("app.scheduler.db.connect", return_value=conn),
            patch("app.scheduler.settings.get_int_setting", return_value=600),
            patch("app.scheduler.db.fetch_all", return_value=[schedule]),
            patch("app.scheduler.db.execute", return_value=(41, 1)) as execute,
            patch.object(instance, "_maybe_run_chat_archive", return_value=None),
            patch.object(instance, "_maybe_run_realtime", return_value=[]),
        ):
            started = instance.tick(datetime(2026, 12, 6, 9, 0, 30, tzinfo=APP_TIMEZONE))

        self.assertEqual(started, [41])
        self.assertIn("INSERT IGNORE INTO push_runs", execute.call_args.args[1])
        instance._executor.submit.assert_called_once_with(instance._execute_run, 41)
        conn.close.assert_called_once()

    def test_late_tick_still_creates_the_daily_run_once(self) -> None:
        conn = Mock()
        instance = scheduler.Scheduler()
        instance._executor = Mock()
        schedule = {"id": 3, "name": "每日城市食安日报", "time_of_day": timedelta(hours=9), "enabled": 1}
        with (
            patch("app.scheduler.db.connect", return_value=conn),
            patch("app.scheduler.db.fetch_all", return_value=[schedule]),
            patch("app.scheduler.db.execute", return_value=(42, 1)),
            patch.object(instance, "_maybe_run_chat_archive", return_value=None),
            patch.object(instance, "_maybe_run_realtime", return_value=[]),
        ):
            started = instance.tick(datetime(2026, 12, 6, 22, 50, tzinfo=APP_TIMEZONE))

        self.assertEqual(started, [42])
        instance._executor.submit.assert_called_once_with(instance._execute_run, 42)

    def test_scheduled_run_reviews_yesterday(self) -> None:
        conn = Mock()
        instance = scheduler.Scheduler()
        run = {"id": 8, "status": "running"}
        with (
            patch("app.scheduler.db.connect", return_value=conn),
            patch("app.scheduler.db.fetch_one", return_value=run),
            patch("app.scheduler.db.execute"),
            patch("app.scheduler.risk_agent.daily_report_date", return_value=date(2026, 12, 5)) as report_date,
            patch("app.scheduler.risk_agent.analyze_all", return_value=(date(2026, 12, 5), [])) as analyze,
            patch("app.scheduler.recipients.group_risks", return_value=[]),
        ):
            instance._execute_run(8)

        report_date.assert_called_once()
        analyze.assert_called_once_with(conn, date(2026, 12, 5))
        conn.close.assert_called_once()


class SchedulerDailyRetryTest(unittest.TestCase):
    def _schedule(self) -> dict:
        return {"id": 3, "name": "每日城市食安日报", "time_of_day": timedelta(hours=9), "enabled": 1}

    def test_failed_run_without_delivery_retries_after_cooldown(self) -> None:
        conn = Mock()
        instance = scheduler.Scheduler()
        existing = {
            "id": 55,
            "status": "failed",
            "attempts": 1,
            "payload_json": None,
            "finished_at": datetime(2026, 12, 6, 9, 50),
        }
        with (
            patch("app.scheduler.db.execute", side_effect=[(0, 0), (0, 1)]) as execute,
            patch("app.scheduler.db.fetch_one", return_value=existing),
        ):
            run_id = instance._claim_daily_run(
                conn,
                self._schedule(),
                datetime(2026, 12, 6, 10, 10, tzinfo=APP_TIMEZONE),
            )

        self.assertEqual(run_id, 55)
        self.assertIn("UPDATE push_runs", execute.call_args_list[1].args[1])
        self.assertIn("attempts + 1", execute.call_args_list[1].args[1])

    def test_failed_run_with_delivered_cards_is_not_retried(self) -> None:
        conn = Mock()
        instance = scheduler.Scheduler()
        existing = {
            "id": 56,
            "status": "failed",
            "attempts": 1,
            "payload_json": '[{"target": "飞书应用机器人"}]',
            "finished_at": datetime(2026, 12, 6, 9, 50),
        }
        with (
            patch("app.scheduler.db.execute", return_value=(0, 0)) as execute,
            patch("app.scheduler.db.fetch_one", return_value=existing),
        ):
            run_id = instance._claim_daily_run(
                conn,
                self._schedule(),
                datetime(2026, 12, 6, 10, 10, tzinfo=APP_TIMEZONE),
            )

        self.assertIsNone(run_id)
        self.assertEqual(execute.call_count, 1)

    def test_failed_run_respects_retry_limit_and_cooldown(self) -> None:
        conn = Mock()
        instance = scheduler.Scheduler()
        now = datetime(2026, 12, 6, 10, 10, tzinfo=APP_TIMEZONE)
        for existing in (
            {"id": 57, "status": "failed", "attempts": 3, "payload_json": None, "finished_at": datetime(2026, 12, 6, 9, 0)},
            {"id": 58, "status": "failed", "attempts": 1, "payload_json": None, "finished_at": datetime(2026, 12, 6, 10, 5)},
        ):
            with self.subTest(existing=existing):
                with (
                    patch("app.scheduler.db.execute", return_value=(0, 0)) as execute,
                    patch("app.scheduler.db.fetch_one", return_value=existing),
                ):
                    run_id = instance._claim_daily_run(conn, self._schedule(), now)
                self.assertIsNone(run_id)
                self.assertEqual(execute.call_count, 1)


class SchedulerDailyDeliveryTest(unittest.TestCase):
    def test_daily_push_uses_stored_insight_and_sends_without_ai_blocking(self) -> None:
        conn = Mock()
        instance = scheduler.Scheduler()
        report_date = date(2026, 12, 5)
        risk = SimpleNamespace(store_id=1, store_name="奶茶门店杭州西湖店", store_code="GM001", level="high", score=70)
        group = SimpleNamespace(
            display_name="杭州市",
            region="华东-浙江-杭州",
            open_id="ou_manager",
            open_ids=["ou_manager"],
            manager_names=[],
            risks=[risk],
        )
        insight = scheduler.agent.PushInsight(
            region_summary="昨日区域总结",
            complaint_summary="昨日投诉总结",
            advice_by_store={1: ["复核温控记录"]},
            analysis_by_store={1: "温控异常分析"},
            source="ai",
        )
        run = {"id": 9, "status": "running"}
        with (
            patch("app.scheduler.db.connect", return_value=conn),
            patch("app.scheduler.db.fetch_one", return_value=run),
            patch("app.scheduler.db.execute"),
            patch("app.scheduler.risk_agent.daily_report_date", return_value=report_date),
            patch("app.scheduler.risk_agent.analyze_all", return_value=(report_date, [risk])),
            patch.object(instance, "_sync_recipient_open_ids"),
            patch("app.scheduler.recipients.group_risks", return_value=[group]) as group_risks,
            patch("app.scheduler.agent.stored_insight", return_value=insight) as stored_insight,
            patch("app.scheduler.agent.enrich") as enrich,
            patch("app.scheduler.risk_agent.save_ai_insight"),
            patch("app.scheduler.build_todo_card", return_value={"header": {}}),
            patch("app.scheduler.build_todo_text", return_value="文本"),
            patch(
                "app.scheduler.Scheduler._delivery_target",
                return_value=FeishuTarget(mode="webhook", webhook_url="https://example.test/hook"),
            ),
            patch(
                "app.scheduler.feishu.send_card_to_target",
                return_value={"mode": "interactive", "message": "ok"},
            ) as send_card,
        ):
            instance._execute_run(9)

        stored_insight.assert_called_once()
        enrich.assert_not_called()
        group_risks.assert_called_once_with(conn, [risk], include_normal=True)
        send_card.assert_called_once()


class SchedulerRealtimeDeliveryTest(unittest.TestCase):
    def test_realtime_push_respects_interval_and_minimum_level(self) -> None:
        conn = Mock()
        instance = scheduler.Scheduler()
        now = datetime(2026, 12, 6, 10, 10, tzinfo=APP_TIMEZONE)
        risks = [
            SimpleNamespace(level="low", score=20, store_id=1, report_date=now.date(), region="华东-浙江-杭州-西湖"),
            SimpleNamespace(level="medium", score=40, store_id=2, report_date=now.date(), region="华东-浙江-杭州-拱墅"),
            SimpleNamespace(level="high", score=70, store_id=3, report_date=now.date(), region="华东-浙江-杭州-西湖"),
            SimpleNamespace(level="severe", score=95, store_id=4, report_date=now.date(), region="西北-陕西-西安-雁塔"),
        ]
        group = SimpleNamespace(
            display_name="城市区域",
            region="华东-浙江-杭州-西湖",
            open_id="ou_manager",
            open_ids=["ou_manager"],
            manager_names=[],
        )
        insight = scheduler.agent.PushInsight(
            region_summary="区域总结",
            advice_by_store={3: ["立即处置"], 4: ["立即停用"]},
            analysis_by_store={3: "高风险分析", 4: "严重风险分析"},
            source="ai",
        )
        values = {
            "realtime_last_scan_at": "2026-12-06T10:00:00+08:00",
            "realtime_min_level": "high",
        }
        with (
            patch("app.scheduler.settings.get_int_setting", return_value=1),
            patch("app.scheduler.settings.get_realtime_interval_seconds", return_value=600),
            patch(
                "app.scheduler.settings.get_setting",
                side_effect=lambda _conn, key, default="": values.get(key, default),
            ),
            patch("app.scheduler.settings.set_setting") as set_setting,
            patch("app.scheduler.risk_agent.latest_data_date", return_value=now.date()),
            patch("app.scheduler.risk_agent.has_data_for_date", return_value=True),
            patch("app.scheduler.risk_agent.analyze_all", return_value=(now.date(), risks)),
            patch.object(instance, "_sync_recipient_open_ids"),
            patch("app.scheduler.recipients.load_recipients", return_value=[]),
            patch("app.scheduler.recipients.group_for_single_risk", return_value=group),
            patch("app.scheduler.agent.stored_insight", return_value=insight) as stored_insight,
            patch("app.scheduler.agent.enrich") as enrich,
            patch("app.scheduler.risk_agent.save_ai_insight"),
            patch("app.scheduler.build_realtime_card", return_value={"header": {}}),
            patch("app.scheduler.build_realtime_text", return_value="纯文本"),
            patch("app.scheduler.realtime.claim_alert", side_effect=[101, 102]) as claim,
            patch("app.scheduler.realtime.finish_alert") as finish,
            patch("app.scheduler.realtime.pending_quiet_alerts", return_value=[]),
            patch(
                "app.scheduler.Scheduler._delivery_target",
                return_value=FeishuTarget(mode="webhook", webhook_url="https://example.test/hook"),
            ),
            patch(
                "app.scheduler.feishu.send_card_to_target",
                return_value={"mode": "interactive", "message": "ok"},
            ) as send_card,
        ):
            sent = instance._maybe_run_realtime(conn, now)

        self.assertEqual(sent, [101, 102])
        self.assertEqual(stored_insight.call_count, 2)
        enrich.assert_not_called()
        self.assertEqual(claim.call_count, 2)
        self.assertEqual(send_card.call_count, 2)
        self.assertEqual(finish.call_count, 2)
        set_setting.assert_called_once_with(conn, "realtime_last_scan_at", now.isoformat())


class SchedulerQuietHoursTest(unittest.TestCase):
    def test_quiet_window_records_without_sending(self) -> None:
        conn = Mock()
        instance = scheduler.Scheduler()
        now = datetime(2026, 12, 6, 23, 0, tzinfo=APP_TIMEZONE)
        risk = SimpleNamespace(
            level="severe",
            score=95,
            store_id=4,
            report_date=now.date(),
            region="西北-陕西-西安-雁塔",
        )
        values = {
            "realtime_min_level": "low",
            "realtime_quiet_enabled": "1",
            "realtime_quiet_start": "22:00",
            "realtime_quiet_end": "08:00",
        }
        with (
            patch("app.scheduler.settings.get_int_setting", return_value=1),
            patch("app.scheduler.settings.get_realtime_interval_seconds", return_value=60),
            patch(
                "app.scheduler.settings.get_setting",
                side_effect=lambda _conn, key, default="": values.get(key, default),
            ),
            patch("app.scheduler.settings.set_setting"),
            patch("app.scheduler.risk_agent.latest_data_date", return_value=now.date()),
            patch("app.scheduler.risk_agent.has_data_for_date", return_value=True),
            patch("app.scheduler.risk_agent.analyze_all", return_value=(now.date(), [risk])),
            patch("app.scheduler.realtime.record_quiet_alerts", return_value=1) as record,
            patch("app.scheduler.realtime.pending_quiet_alerts") as pending,
            patch("app.scheduler.feishu.send_card_to_target") as send_card,
        ):
            sent = instance._maybe_run_realtime(conn, now)

        self.assertEqual(sent, [])
        record.assert_called_once()
        self.assertEqual(record.call_args.args[1], "20261206T2200")
        pending.assert_not_called()
        send_card.assert_not_called()

    def test_quiet_window_flushes_city_digest_before_normal_alerts(self) -> None:
        conn = Mock()
        instance = scheduler.Scheduler()
        now = datetime(2026, 12, 7, 8, 5, tzinfo=APP_TIMEZONE)
        risk = SimpleNamespace(
            store_id=3,
            store_name="奶茶门店",
            store_code="GM003",
            report_date=now.date(),
            score=70,
            level="high",
            region="华东-浙江-杭州-西湖",
            findings=[],
            suggestions=[],
        )
        group = SimpleNamespace(
            display_name="杭州",
            region="华东-浙江-杭州",
            city="杭州",
            open_id="ou_manager",
            open_ids=["ou_manager"],
            manager_names=[],
            risks=[risk],
        )
        insight = scheduler.agent.PushInsight(
            region_summary="静默期间异常集中",
            advice_by_store={3: ["立即核查"]},
            analysis_by_store={3: "高风险分析"},
            source="ai",
        )
        values = {
            "realtime_min_level": "low",
            "realtime_quiet_enabled": "0",
        }
        with (
            patch("app.scheduler.settings.get_int_setting", return_value=1),
            patch("app.scheduler.settings.get_realtime_interval_seconds", return_value=60),
            patch(
                "app.scheduler.settings.get_setting",
                side_effect=lambda _conn, key, default="": values.get(key, default),
            ),
            patch("app.scheduler.settings.set_setting"),
            patch("app.scheduler.risk_agent.latest_data_date", return_value=now.date()),
            patch("app.scheduler.risk_agent.has_data_for_date", return_value=False),
            patch("app.scheduler.risk_agent.analyze_all") as analyze,
            patch("app.scheduler.realtime.pending_quiet_alerts", return_value=[{"id": 10}]) as pending,
            patch("app.scheduler.realtime.mark_quiet_sending") as mark_sending,
            patch("app.scheduler.realtime.risk_from_quiet_row", return_value=risk),
            patch("app.scheduler.realtime.finish_quiet_alerts") as finish_quiet,
            patch.object(instance, "_sync_recipient_open_ids"),
            patch("app.scheduler.recipients.group_quiet_risks", return_value=[group]) as group_risks,
            patch("app.scheduler.agent.stored_insight", return_value=insight),
            patch("app.scheduler.risk_agent.save_ai_insight"),
            patch("app.scheduler.build_quiet_card", return_value={"header": {}}),
            patch("app.scheduler.build_quiet_text", return_value="静默汇总"),
            patch(
                "app.scheduler.Scheduler._delivery_target",
                return_value=FeishuTarget(mode="webhook", webhook_url="https://example.test/hook"),
            ),
            patch(
                "app.scheduler.feishu.send_card_to_target",
                return_value={"mode": "interactive", "message": "ok"},
            ) as send_card,
            patch("app.scheduler.realtime.claim_alert") as claim,
        ):
            sent = instance._maybe_run_realtime(conn, now)

        self.assertEqual(sent, [])
        pending.assert_called_once()
        analyze.assert_not_called()
        mark_sending.assert_called_once_with(conn, [10], now)
        group_risks.assert_called_once()
        send_card.assert_called_once()
        claim.assert_not_called()
        finish_quiet.assert_called_once()
        self.assertEqual(finish_quiet.call_args.args[2], "success")


class ChatArchiveScheduleTest(unittest.TestCase):
    def test_disabled_archive_does_not_create_run(self) -> None:
        conn = Mock()
        instance = scheduler.Scheduler()
        with (
            patch("app.scheduler.settings.get_int_setting", return_value=0),
            patch("app.scheduler.chat_archive.create_run") as create_run,
        ):
            result = instance._maybe_run_chat_archive(
                conn,
                datetime(2026, 12, 6, 23, 30, tzinfo=APP_TIMEZONE),
            )

        self.assertIsNone(result)
        create_run.assert_not_called()

    def test_due_archive_submits_background_run_once(self) -> None:
        conn = Mock()
        instance = scheduler.Scheduler()
        instance._executor = Mock()
        values = {"chat_archive_enabled": 1}
        with (
            patch(
                "app.scheduler.settings.get_int_setting",
                side_effect=lambda _conn, key, default=0: values.get(key, default),
            ),
            patch("app.scheduler.settings.get_setting", return_value="23:30"),
            patch(
                "app.scheduler.settings.get_feishu_app_credentials",
                return_value=("cli_test", "secret"),
            ),
            patch("app.scheduler.settings.get_feishu_status", return_value={"chat_id": "oc_group"}),
            patch("app.scheduler.chat_archive.create_run", return_value=(21, True)) as create_run,
        ):
            now = datetime(2026, 12, 6, 23, 35, tzinfo=APP_TIMEZONE)
            result = instance._maybe_run_chat_archive(conn, now)

        self.assertEqual(result, 21)
        create_run.assert_called_once_with(conn, now, "scheduled")
        instance._executor.submit.assert_called_once()

    def test_archive_runs_late_in_the_day_without_duplicate_same_day(self) -> None:
        conn = Mock()
        instance = scheduler.Scheduler()
        instance._executor = Mock()
        values = {"chat_archive_enabled": 1}
        with (
            patch(
                "app.scheduler.settings.get_int_setting",
                side_effect=lambda _conn, key, default=0: values.get(key, default),
            ),
            patch("app.scheduler.settings.get_setting", return_value="23:30"),
            patch(
                "app.scheduler.settings.get_feishu_app_credentials",
                return_value=("cli_test", "secret"),
            ),
            patch("app.scheduler.settings.get_feishu_status", return_value={"chat_id": "oc_group"}),
            patch("app.scheduler.chat_archive.create_run", return_value=(22, True)) as create_run,
        ):
            result = instance._maybe_run_chat_archive(
                conn,
                datetime(2026, 12, 6, 23, 55, tzinfo=APP_TIMEZONE),
            )

        self.assertEqual(result, 22)
        create_run.assert_called_once()

    def test_archive_is_skipped_when_feishu_is_not_configured(self) -> None:
        conn = Mock()
        instance = scheduler.Scheduler()
        values = {"chat_archive_enabled": 1}
        with (
            patch(
                "app.scheduler.settings.get_int_setting",
                side_effect=lambda _conn, key, default=0: values.get(key, default),
            ),
            patch("app.scheduler.settings.get_setting", return_value="23:30"),
            patch("app.scheduler.settings.get_feishu_app_credentials", return_value=("", "")),
            patch("app.scheduler.settings.get_feishu_status", return_value={"chat_id": ""}),
            patch("app.scheduler.chat_archive.create_run") as create_run,
        ):
            result = instance._maybe_run_chat_archive(
                conn,
                datetime(2026, 12, 6, 23, 35, tzinfo=APP_TIMEZONE),
            )

        self.assertIsNone(result)
        create_run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
