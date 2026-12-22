from __future__ import annotations

import unittest
from pathlib import Path


class SchemaTest(unittest.TestCase):
    def test_schema_contains_all_demo_tables(self) -> None:
        schema = (Path(__file__).resolve().parent.parent / "schema.sql").read_text(encoding="utf-8")
        for table in (
            "stores",
            "iot_readings",
            "inventory_batches",
            "store_checks",
            "after_sales",
            "risk_handling",
            "risk_scores",
            "push_schedules",
            "push_runs",
            "push_recipients",
            "feishu_group_members",
            "realtime_alerts",
            "realtime_quiet_alerts",
            "chat_archive_runs",
            "app_settings",
            "simulation_ticks",
        ):
            with self.subTest(table=table):
                self.assertIn(f"CREATE TABLE IF NOT EXISTS {table}", schema)
        for column in ("ai_suggestions", "ai_analysis", "ai_summary", "ai_source", "ai_kind", "ai_level", "ai_score", "ai_updated_at"):
            with self.subTest(column=column):
                self.assertIn(column, schema)
        self.assertIn("ENUM('low', 'medium', 'high', 'severe')", schema)


if __name__ == "__main__":
    unittest.main()
