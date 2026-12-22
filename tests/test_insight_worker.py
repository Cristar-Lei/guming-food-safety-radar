from __future__ import annotations

import unittest
from datetime import date
from unittest.mock import Mock, patch

from app.agent import PushInsight
from app.insight_worker import InsightWorker, _group_rows, _missing_rows
from app.rules import StoreRisk


class InsightWorkerTest(unittest.TestCase):
    def test_missing_rows_group_by_date_and_city(self) -> None:
        rows = [
            {"id": 1, "score_date": date(2026, 12, 6), "region": "华东-浙江-杭州-拱墅"},
            {"id": 2, "score_date": date(2026, 12, 6), "region": "华东-浙江-杭州-西湖"},
            {"id": 3, "score_date": date(2026, 12, 5), "region": "华东-江苏-南京-鼓楼"},
        ]

        groups = _group_rows(rows)

        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0]["region_label"], "杭州市")
        self.assertEqual(groups[0]["risk_ids"], [1, 2])
        self.assertEqual(groups[1]["region_label"], "南京市")

    def test_tick_skips_when_agent_disabled(self) -> None:
        conn = Mock()
        worker = InsightWorker(interval_seconds=5)
        with (
            patch("app.insight_worker.db.connect", return_value=conn),
            patch(
                "app.insight_worker.settings.get_agent_config",
                return_value={"enabled": False, "configured": False},
            ),
            patch("app.insight_worker._missing_rows", return_value=[]),
        ):
            generated = worker.tick()

        self.assertEqual(generated, 0)
        self.assertEqual(worker.status()["pending"], 0)
        conn.close.assert_called_once()

    def test_tick_generates_and_saves_each_abnormal_store(self) -> None:
        conn = Mock()
        day = date(2026, 12, 6)
        risks = [
            StoreRisk(1, "奶茶门店杭州拱墅店", day, 70, "high", [], []),
            StoreRisk(2, "奶茶门店杭州西湖店", day, 40, "medium", [], []),
        ]
        insight = PushInsight(
            region_summary="杭州市门店风险偏高",
            analysis_by_store={1: "拱墅店温度持续超标", 2: "西湖店存在临期批次"},
            advice_by_store={1: ["2 小时内核查"], 2: ["今日闭环"]},
            source="ai",
        )
        worker = InsightWorker(interval_seconds=5, max_groups_per_tick=2)
        with (
            patch("app.insight_worker.db.connect", return_value=conn),
            patch(
                "app.insight_worker.settings.get_agent_config",
                return_value={"enabled": True, "configured": True},
            ),
            patch(
                "app.insight_worker._missing_rows",
                return_value=[
                    {"id": 10, "score_date": day, "region": "华东-浙江-杭州-拱墅"},
                    {"id": 11, "score_date": day, "region": "华东-浙江-杭州-西湖"},
                ],
            ),
            patch("app.insight_worker.risk_agent.load_risks_by_ids", return_value=risks),
            patch("app.insight_worker.agent.enrich", return_value=insight) as enrich,
            patch("app.insight_worker.risk_agent.save_ai_insight") as save,
        ):
            generated = worker.tick()

        self.assertEqual(generated, 2)
        enrich.assert_called_once()
        self.assertEqual(save.call_count, 2)
        self.assertEqual(save.call_args_list[0].args[4], "拱墅店温度持续超标")
        self.assertEqual(save.call_args_list[1].args[4], "西湖店存在临期批次")
        self.assertEqual(worker.status()["pending"], 2)
        conn.commit.assert_called_once()

    def test_tick_saves_rule_fallback_when_agent_disabled(self) -> None:
        conn = Mock()
        day = date(2026, 12, 6)
        risk = StoreRisk(1, "奶茶门店杭州拱墅店", day, 70, "high", [], ["2 小时内核查"])
        insight = PushInsight(
            region_summary="拱墅区门店风险偏高",
            analysis_by_store={1: "拱墅店温度持续超标，需要立即核查。"},
            advice_by_store={1: ["2 小时内核查冰箱和原料"]},
            source="fallback",
        )
        worker = InsightWorker(interval_seconds=5, max_groups_per_tick=2)
        with (
            patch("app.insight_worker.db.connect", return_value=conn),
            patch(
                "app.insight_worker.settings.get_agent_config",
                return_value={"enabled": False, "configured": False},
            ),
            patch(
                "app.insight_worker._missing_rows",
                return_value=[{"id": 10, "score_date": day, "region": "华东-浙江-杭州-拱墅"}],
            ) as missing,
            patch("app.insight_worker.risk_agent.load_risks_by_ids", return_value=[risk]),
            patch("app.insight_worker.agent.enrich", return_value=insight),
            patch("app.insight_worker.risk_agent.save_ai_insight") as save,
        ):
            generated = worker.tick()

        missing.assert_called_once_with(conn, retry_fallback=False)
        self.assertEqual(generated, 1)
        self.assertEqual(save.call_args.args[4], "拱墅店温度持续超标，需要立即核查。")
        self.assertEqual(save.call_args.args[6], "fallback")

    @patch("app.insight_worker.db.fetch_all", return_value=[])
    def test_missing_rows_retry_clause_depends_on_agent_state(self, fetch_all) -> None:
        _missing_rows(object(), retry_fallback=False)
        self.assertNotIn("INTERVAL 10 MINUTE", fetch_all.call_args.args[1])

        _missing_rows(object(), retry_fallback=True)
        self.assertIn("INTERVAL 10 MINUTE", fetch_all.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
