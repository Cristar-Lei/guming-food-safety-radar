from __future__ import annotations

import unittest
from datetime import date, datetime
from unittest.mock import patch

from app import charts
from app.rules import Batch, Reading


class ChartRenderTest(unittest.TestCase):
    def test_risk_level_chart_renders_donut_svg(self) -> None:
        card = charts.build_risk_level_chart(
            {"severe": 1, "high": 2, "medium": 3, "low": 4, "normal": 40}
        )

        self.assertIsNotNone(card)
        assert card is not None
        self.assertIn("<svg", card.svg)
        self.assertIn("当前分析日共 50 家门店", card.hint)

    def test_risk_trend_chart_uses_seven_day_window(self) -> None:
        rows = [
            {"score_date": date(2026, 12, 5), "level": "high", "count": 2},
            {"score_date": date(2026, 12, 6), "level": "severe", "count": 1},
        ]
        with patch("app.charts.db.fetch_all", return_value=rows) as fetch_all:
            card = charts.build_risk_trend_chart(object(), date(2026, 12, 6))

        self.assertIsNotNone(card)
        self.assertIn("score_date >= %s", fetch_all.call_args.args[1])
        assert card is not None
        self.assertIn("12-05", card.svg)
        self.assertIn("12-06", card.svg)

    def test_dimension_chart_counts_rule_prefixes(self) -> None:
        rows = [
            {"reasons": '[{"rule":"temperature_high"},{"rule":"expiry_high"}]'},
            {"reasons": '[{"rule":"temperature_low"},{"rule":"cross_signal"}]'},
        ]
        with patch("app.charts.db.fetch_all", return_value=rows):
            card = charts.build_dimension_chart(object(), date(2026, 12, 6))

        self.assertIsNotNone(card)
        assert card is not None
        self.assertIn("温控与冷链", card.svg)
        self.assertIn("效期与库存", card.svg)
        self.assertIn("3", card.svg)

    def test_temperature_detail_chart_includes_thresholds(self) -> None:
        readings = [
            Reading(datetime(2026, 12, 6, 1, 0), 9.8),
            Reading(datetime(2026, 12, 6, 1, 10), 9.6),
            Reading(datetime(2026, 12, 6, 2, 0), 9.2),
        ]

        card = charts.build_temperature_detail_chart(readings, date(2026, 12, 6))

        self.assertIsNotNone(card)
        assert card is not None
        self.assertIn("8°C 冷藏上限", card.svg)
        self.assertIn("12°C 高风险线", card.svg)
        self.assertIn("当日峰值 9.8°C", card.hint)

    def test_expiry_chart_sorts_soonest_batches(self) -> None:
        batches = [
            Batch("GM001-20261206-TEA", "TEA", "茶汤基底", datetime(2026, 12, 9, 18, 0), 8),
            Batch("GM001-20261206-MILK", "MILK", "鲜奶", datetime(2026, 12, 7, 18, 0), 12),
        ]

        card = charts.build_expiry_chart(batches, date(2026, 12, 6))

        self.assertIsNotNone(card)
        assert card is not None
        self.assertLess(card.svg.index("鲜奶"), card.svg.index("茶汤基底"))

    def test_expiry_chart_uses_compact_labels_that_fit_the_card(self) -> None:
        batches = [
            Batch(
                "GM001-20261206-MILK",
                "GM001-20261206-MILK",
                "鲜奶",
                datetime(2026, 12, 7, 18, 0),
                12,
            )
        ]

        card = charts.build_expiry_chart(batches, date(2026, 12, 6))

        self.assertIsNotNone(card)
        assert card is not None
        self.assertIn("鲜奶 · MILK · 12-07 18:00", card.svg)
        self.assertNotIn("鲜奶 · GM001-20261206-MILK", card.svg)

    def test_check_chart_renders_completed_and_missing(self) -> None:
        rows = [
            {"check_date": date(2026, 12, 5), "completed_count": 1, "missing_count": 0},
            {"check_date": date(2026, 12, 6), "completed_count": 0, "missing_count": 1},
        ]
        with patch("app.charts.db.fetch_all", return_value=rows):
            card = charts.build_check_chart(object(), 1, date(2026, 12, 6))

        self.assertIsNotNone(card)
        assert card is not None
        self.assertIn("已完成", card.svg)
        self.assertIn("未完成", card.svg)

    def test_dashboard_charts_composes_four_operational_metrics(self) -> None:
        day = date(2026, 12, 6)

        def fetch_all(_conn, sql, _params=None):
            if "SELECT reasons" in sql:
                return [{"reasons": '[{"rule":"temperature_high"}]'}]
            if "HOUR(recorded_at)" in sql:
                return [{"hour_no": 1, "avg_temp": 4.2, "max_temp": 9.8}]
            if "risk_scores" in sql:
                return [{"score_date": day, "level": "high", "count": 1}]
            return []

        with patch("app.charts.db.fetch_all", side_effect=fetch_all):
            cards = charts.dashboard_charts(
                object(),
                day,
                {"severe": 0, "high": 1, "medium": 0, "low": 0, "normal": 49},
            )

        self.assertEqual(
            [card.title for card in cards],
            ["今日风险等级分布", "近 7 日风险趋势", "今日异常维度分布", "今日冷链温度监控"],
        )

    def test_risk_detail_charts_composes_objective_cards(self) -> None:
        day = date(2026, 12, 6)
        data = {
            "readings": [Reading(datetime(2026, 12, 6, 1, 0), 9.8)],
            "batches": [
                Batch("GM001-20261206-MILK", "MILK", "鲜奶", datetime(2026, 12, 7, 18, 0), 12)
            ],
            "checks": [],
            "complaints": [],
        }

        with patch(
            "app.charts.db.fetch_all",
            return_value=[{"check_date": day, "completed_count": 1, "missing_count": 0}],
        ):
            cards = charts.risk_detail_charts(object(), 1, day, data)

        self.assertEqual(
            [card.title for card in cards],
            ["当日传感器温度曲线", "批次剩余效期", "近 7 日点检完成情况"],
        )

    def test_empty_inputs_do_not_render_charts(self) -> None:
        self.assertIsNone(charts.build_risk_level_chart({}))
        self.assertIsNone(charts.build_temperature_detail_chart([], date(2026, 12, 6)))
        self.assertIsNone(charts.build_expiry_chart([], date(2026, 12, 6)))


if __name__ == "__main__":
    unittest.main()
