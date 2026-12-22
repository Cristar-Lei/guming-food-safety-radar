from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

from app.config import APP_TIMEZONE, simulation_window
from app.rules import Batch, Check, Reading, analyze_store_data
from app.simulator import (
    Simulator,
    anomaly_store_ids,
    in_simulation_window,
    simulator_interval_seconds,
    temperature_for_store,
)


STORES = [
    {"id": 1, "store_code": "GM001", "name": "门店一"},
    {"id": 2, "store_code": "GM002", "name": "门店二"},
    {"id": 3, "store_code": "GM003", "name": "门店三"},
]
NOW = datetime(2026, 12, 6, 20, 30, 15, tzinfo=APP_TIMEZONE)


class SimulatorProfileTest(unittest.TestCase):
    def test_simulation_window_is_inclusive(self) -> None:
        start, end = simulation_window(NOW)
        self.assertTrue(in_simulation_window(datetime.combine(start, datetime.min.time(), tzinfo=APP_TIMEZONE)))
        self.assertTrue(in_simulation_window(datetime.combine(end, datetime.max.time(), tzinfo=APP_TIMEZONE)))
        self.assertFalse(
            in_simulation_window(
                datetime.combine(start - timedelta(days=1), datetime.max.time(), tzinfo=APP_TIMEZONE)
            )
        )
        self.assertFalse(
            in_simulation_window(
                datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=APP_TIMEZONE)
            )
        )

    def test_high_medium_and_normal_temperature_profiles(self) -> None:
        high, high_status = temperature_for_store(STORES[0], 0, NOW, 1, 2)
        medium, medium_status = temperature_for_store(STORES[1], 1, NOW, 1, 2)
        normal, normal_status = temperature_for_store(STORES[2], 2, NOW, 1, 2)

        self.assertGreaterEqual(high, 8.5)
        self.assertEqual(high_status, "alarm")
        self.assertGreater(medium, 6.0)
        self.assertLess(medium, 8.0)
        self.assertEqual(medium_status, "online")
        self.assertLessEqual(normal, 5.2)
        self.assertEqual(normal_status, "online")

    def test_anomaly_store_ids_are_distinct(self) -> None:
        high_id, medium_id = anomaly_store_ids(STORES, NOW)
        self.assertNotEqual(high_id, medium_id)
        self.assertIn(high_id, {1, 2, 3})
        self.assertIn(medium_id, {1, 2, 3})

    def test_interval_is_clamped(self) -> None:
        with patch.dict("os.environ", {"SIMULATOR_INTERVAL_SECONDS": ""}):
            self.assertEqual(simulator_interval_seconds(), 600)
        with patch.dict("os.environ", {"SIMULATOR_INTERVAL_SECONDS": "1"}):
            self.assertEqual(simulator_interval_seconds(), 10)
        with patch.dict("os.environ", {"SIMULATOR_INTERVAL_SECONDS": "999999"}):
            self.assertEqual(simulator_interval_seconds(), 3600)

    def test_warmup_readings_produce_expected_dynamic_risk_levels(self) -> None:
        report_date = NOW.date()
        batches = [Batch("B1", "MILK", "鲜奶", NOW.replace(tzinfo=None) + timedelta(days=4), 12)]
        checks = [Check(report_date, "冰箱温度点检", True)]

        def risk_for(store: dict, index: int, high_id: int, medium_id: int):
            readings = []
            start = NOW.replace(second=0, microsecond=0) - timedelta(minutes=120)
            for offset in range(0, 121, 10):
                moment = start + timedelta(minutes=offset)
                temperature, status = temperature_for_store(store, index, moment, high_id, medium_id)
                readings.append(Reading(moment.replace(tzinfo=None), temperature, status))
            return analyze_store_data(store, readings, batches, checks, [], report_date)

        high = risk_for(STORES[0], 0, 1, 2)
        medium = risk_for(STORES[1], 1, 1, 2)
        normal = risk_for(STORES[2], 2, 1, 2)

        self.assertEqual(high.level, "high")
        self.assertEqual(medium.level, "medium")
        self.assertEqual(normal.level, "normal")


class SimulatorWriteTest(unittest.TestCase):
    def test_prepare_rebuilds_current_date_plus_or_minus_five_days(self) -> None:
        conn = Mock()
        simulator = Simulator(interval_seconds=60, enabled=True)
        with (
            patch("app.simulator.db.connect", return_value=conn),
            patch("app.simulator.db.fetch_all", return_value=STORES),
            patch("app.simulator.db.execute") as execute,
            patch(
                "app.simulator.db.insert_rows_ignore",
                return_value=4692,
            ) as insert_rows,
        ):
            inserted = simulator.prepare(NOW)

        self.assertEqual(inserted, 4692)
        delete_call = execute.call_args_list[0]
        self.assertIn("DELETE FROM iot_readings", delete_call.args[1])
        first_rows = insert_rows.call_args_list[0].args[3]
        self.assertEqual(len(first_rows), 1564 * 3)
        self.assertEqual(first_rows[0][2], datetime(2026, 12, 1, 0, 0))
        self.assertEqual(first_rows[-1][2], datetime(2026, 12, 11, 23, 50))
        conn.commit.assert_called()

    def test_prepare_backfill_is_aligned_to_ten_minute_grid(self) -> None:
        conn = Mock()
        simulator = Simulator(interval_seconds=600, enabled=True)
        moment = datetime(2026, 12, 6, 20, 35, tzinfo=APP_TIMEZONE)
        with (
            patch("app.simulator.db.connect", return_value=conn),
            patch("app.simulator.db.fetch_all", return_value=STORES),
            patch("app.simulator.db.execute"),
            patch("app.simulator.db.insert_rows_ignore", return_value=39) as insert_rows,
        ):
            simulator.prepare(moment)

        rows = insert_rows.call_args_list[0].args[3]
        scheduled = {row[2] for row in rows}
        for slot in scheduled:
            self.assertEqual(slot.minute % 10, 0)
        self.assertIn(datetime(2026, 12, 6, 20, 30), scheduled)
        self.assertNotIn(datetime(2026, 12, 6, 20, 40), scheduled)

    def test_run_rebuilds_and_ticks_every_ten_minutes(self) -> None:
        simulator = Simulator(interval_seconds=600, enabled=True)
        simulator._stop = Mock()
        simulator._stop.is_set.side_effect = [False, False, True]
        with (
            patch.object(simulator, "prepare") as prepare,
            patch.object(simulator, "tick") as tick,
        ):
            simulator._run()

        self.assertEqual(prepare.call_count, 2)
        self.assertEqual(tick.call_count, 2)
        self.assertEqual(
            [call.args for call in simulator._stop.wait.call_args_list],
            [(600,), (600,)],
        )

    def test_tick_inserts_timestamped_readings_and_heartbeat(self) -> None:
        conn = Mock()
        simulator = Simulator(interval_seconds=60, enabled=True)
        high_id, medium_id = anomaly_store_ids(STORES, NOW)
        with (
            patch("app.simulator.db.connect", return_value=conn),
            patch("app.simulator.db.fetch_all", return_value=STORES),
            patch("app.simulator.db.insert_rows_ignore", return_value=len(STORES)) as insert_rows,
            patch.object(simulator, "_maybe_add_complaint", return_value=0),
            patch.object(simulator, "_maybe_update_check", return_value=1),
            patch.object(simulator, "_ensure_daily_batches", return_value=0),
            patch("app.simulator.db.execute") as execute,
        ):
            result = simulator.tick(NOW)

        self.assertEqual(result.stores, 3)
        self.assertEqual(result.readings, 3)
        self.assertEqual(result.alarms, 1)
        self.assertEqual(result.checks, 1)
        self.assertEqual(result.tick_at, NOW.replace(tzinfo=None))
        reading_rows = insert_rows.call_args.args[3]
        self.assertEqual({row[0] for row in reading_rows}, {1, 2, 3})
        self.assertTrue(all(row[2] == NOW.replace(tzinfo=None) for row in reading_rows))
        alarms = [row for row in reading_rows if row[4] == "alarm"]
        self.assertEqual(alarms[0][0], high_id)
        self.assertTrue(any(row[0] == medium_id and row[3] > 6 for row in reading_rows))
        heartbeat = execute.call_args.args
        self.assertIn("INSERT INTO simulation_ticks", heartbeat[1])
        self.assertEqual(heartbeat[2][0], NOW.replace(tzinfo=None))
        conn.commit.assert_called_once()

    def test_tick_skips_writes_outside_simulation_window(self) -> None:
        simulator = Simulator(interval_seconds=60, enabled=True)
        with (
            patch.dict(
                "os.environ",
                {
                    "SIMULATION_START_DATE": "2026-12-01",
                    "SIMULATION_END_DATE": "2026-12-10",
                },
            ),
            patch("app.simulator.db.connect") as connect,
        ):
            result = simulator.tick(datetime(2026, 12, 11, 0, 0, tzinfo=APP_TIMEZONE))

        self.assertEqual(result.readings, 0)
        self.assertEqual(result.stores, 0)
        connect.assert_not_called()

    def test_status_exposes_last_write_time(self) -> None:
        simulator = Simulator(interval_seconds=60, enabled=True)
        simulator.last_tick_at = NOW.replace(tzinfo=None)
        status = simulator.status()
        self.assertTrue(status["enabled"])
        self.assertEqual(status["interval_seconds"], 60)
        self.assertEqual(status["last_tick_at"], NOW.replace(tzinfo=None).isoformat())


if __name__ == "__main__":
    unittest.main()
