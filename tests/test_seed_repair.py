from __future__ import annotations

import unittest
from datetime import datetime
from unittest.mock import patch

from app import seed
from app.config import APP_TIMEZONE


class SeedRepairTest(unittest.TestCase):
    @patch("app.seed.db.fetch_all")
    @patch("app.seed.db.execute", return_value=(0, 1))
    def test_repair_legacy_region_labels_and_recipient_prefixes(self, execute, fetch_all) -> None:
        fetch_all.side_effect = [
            [
                {"id": 1, "region": "华东-南京-鼓楼", "city": "南京"},
                {"id": 2, "region": "华东-宁波-海曙", "city": "宁波"},
            ],
            [
                {
                    "id": 10,
                    "prefix": "华东-南京-鼓楼",
                    "display_name": "南京鼓楼区",
                    "match_field": "region",
                    "open_id": "ou_nanjing",
                }
            ],
        ]

        result = seed.repair_region_labels(object())

        self.assertEqual(result["stores"], 2)
        self.assertEqual(result["recipients"], 1)
        self.assertEqual(result["mapping"]["华东-南京-鼓楼"], "华东-江苏-南京-鼓楼")
        calls = execute.call_args_list
        self.assertTrue(
            any(
                "UPDATE stores SET region" in call.args[1]
                and call.args[2] == ("华东-江苏-南京-鼓楼", "南京", 1)
                for call in calls
            )
        )
        self.assertTrue(
            any(
                "UPDATE stores SET region" in call.args[1]
                and call.args[2] == ("华东-浙江-宁波-海曙", "宁波", 2)
                for call in calls
            )
        )
        self.assertTrue(
            any(
                "UPDATE push_recipients SET prefix" in call.args[1]
                and call.args[2] == ("华东-江苏-南京-鼓楼", "南京鼓楼区", 10)
                for call in calls
            )
        )

    @patch("app.seed.db.fetch_all")
    @patch("app.seed.db.execute", return_value=(0, 1))
    def test_default_district_recipient_inherits_city_open_id(self, execute, fetch_all) -> None:
        fetch_all.side_effect = [
            [
                {"region": "华东-江苏-南京-鼓楼"},
                {"region": "华东-浙江-杭州-拱墅"},
            ],
            [
                {"prefix": "华东-江苏-南京", "open_id": "ou_nanjing"},
                {"prefix": "华东-浙江", "open_id": "ou_zhejiang"},
            ],
        ]

        created = seed._ensure_recipient_seed(object())

        self.assertEqual(created, 2)
        update_params = [
            call.args[2]
            for call in execute.call_args_list
            if len(call.args) > 2 and "UPDATE push_recipients SET open_id" in call.args[1]
        ]
        self.assertIn(("ou_nanjing", "华东-江苏-南京-鼓楼"), update_params)
        self.assertIn(("ou_zhejiang", "华东-浙江-杭州-拱墅"), update_params)

    @patch("app.seed.db.execute", side_effect=[(0, 3), (0, 2)])
    def test_repair_demo_branding_replaces_legacy_names(self, execute) -> None:
        result = seed.repair_demo_branding(object())

        self.assertEqual(result, {"stores": 3, "suppliers": 2})
        self.assertIn("UPDATE stores SET name = REPLACE", execute.call_args_list[0].args[1])
        self.assertEqual(execute.call_args_list[0].args[2], ("古茗", "奶茶门店", "%古茗%"))
        self.assertIn("UPDATE inventory_batches SET supplier = REPLACE", execute.call_args_list[1].args[1])

    @patch("app.seed.db.execute", side_effect=[(0, 4), (0, 3), (0, 2), (0, 5), (0, 1), (0, 1)])
    def test_repair_runtime_wording_removes_demo_terms(self, execute) -> None:
        result = seed.repair_runtime_wording(object())

        self.assertEqual(
            result,
            {"addresses": 4, "complaints": 3, "checks": 2, "risk_sources": 5, "run_payloads": 1, "alert_payloads": 1},
        )
        self.assertIn("UPDATE stores SET address = REPLACE", execute.call_args_list[0].args[1])
        self.assertEqual(execute.call_args_list[0].args[2], ("演示路", "人民路", "%演示路%"))
        self.assertIn("UPDATE after_sales SET summary = REPLACE", execute.call_args_list[1].args[1])
        self.assertEqual(execute.call_args_list[1].args[2], ("实时模拟 ", "顾客反馈 ", "实时模拟 %"))
        self.assertIn("UPDATE store_checks SET note = REPLACE", execute.call_args_list[2].args[1])
        self.assertIn("UPDATE risk_scores SET ai_source", execute.call_args_list[3].args[1])
        self.assertIn("UPDATE push_runs SET payload_json", execute.call_args_list[4].args[1])
        self.assertIn("UPDATE realtime_alerts SET payload_json", execute.call_args_list[5].args[1])

    @patch("app.seed.db.execute", side_effect=[(0, 9), (0, 3), (0, 2), (0, 4), (0, 1), (0, 5)])
    def test_prune_future_data_removes_unrealized_rows(self, execute) -> None:
        result = seed.prune_future_data(object())

        self.assertEqual(
            result,
            {"readings": 9, "batches": 3, "checks": 2, "complaints": 4, "handling": 1, "scores": 5},
        )
        self.assertIn("DELETE FROM iot_readings WHERE recorded_at > %s", execute.call_args_list[0].args[1])
        self.assertIn("DELETE FROM inventory_batches", execute.call_args_list[1].args[1])
        self.assertIn("DELETE FROM risk_scores", execute.call_args_list[5].args[1])

    @patch("app.seed._ensure_recipient_seed", return_value=0)
    @patch("app.seed.db.insert_rows", return_value=0)
    @patch("app.seed.db.execute", return_value=(1, 1))
    @patch("app.seed.db.scalar", return_value=0)
    @patch("app.seed.db.connect")
    def test_seed_data_generates_only_dates_before_today(self, connect, scalar, execute, insert_rows, recipients) -> None:
        today = datetime.now(APP_TIMEZONE).date()
        expected_dates = seed.historical_dates(today)

        result = seed.seed_data(force=True)

        self.assertEqual(result["dates"], [day.isoformat() for day in expected_dates])
        iot_rows = next(
            call.args[3]
            for call in insert_rows.call_args_list
            if call.args[1] == "iot_readings"
        )
        self.assertTrue(iot_rows)
        self.assertTrue(all(row[2].date() < today for row in iot_rows))


if __name__ == "__main__":
    unittest.main()
