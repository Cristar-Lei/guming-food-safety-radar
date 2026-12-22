from __future__ import annotations

import unittest
from datetime import date
from unittest.mock import patch

from app import risk_agent
from app.rules import Finding, StoreRisk


class RiskInsightPersistenceTest(unittest.TestCase):
    def test_upsert_risk_invalidates_ai_when_findings_change(self) -> None:
        risk = StoreRisk(
            7,
            "奶茶门店杭州拱墅店",
            date(2026, 12, 6),
            70,
            "high",
            [
                Finding(
                    rule="temperature_high",
                    level="high",
                    title="冰箱温度持续超过 8°C",
                    detail="连续 55 分钟最高 9.8°C",
                    evidence={"max_temperature_c": 9.8},
                )
            ],
            ["2 小时内核查冰箱"],
        )
        with patch("app.risk_agent.db.execute") as execute:
            risk_agent._upsert_risk(object(), risk)

        sql = execute.call_args.args[1]
        for field in (
            "ai_suggestions",
            "ai_analysis",
            "ai_summary",
            "ai_source",
            "ai_kind",
            "ai_level",
            "ai_score",
            "ai_updated_at",
        ):
            self.assertIn(f"{field} = IF(", sql)
        self.assertLess(sql.index("ai_updated_at = IF("), sql.index("reasons = VALUES(reasons)"))

    def test_save_ai_insight_updates_risk_score_record(self) -> None:
        with patch("app.risk_agent.db.execute") as execute:
            risk_agent.save_ai_insight(
                object(),
                7,
                date(2026, 12, 6),
                ["立即停用并封存相关原料", "复查冰箱温度"],
                "冰箱温度连续超标，并出现发酸投诉，需立即停用相关原料。",
                "高温与投诉叠加",
                "ai",
                "realtime",
                "severe",
                95,
            )

        args = execute.call_args.args
        self.assertIn("ai_suggestions", args[1])
        self.assertIn("ai_analysis", args[1])
        self.assertEqual(args[2][0], '["立即停用并封存相关原料", "复查冰箱温度"]')
        self.assertEqual(args[2][1], "冰箱温度连续超标，并出现发酸投诉，需立即停用相关原料。")
        self.assertEqual(args[2][2], "高温与投诉叠加")
        self.assertEqual(args[2][3], "ai")
        self.assertEqual(args[2][4], "realtime")
        self.assertEqual(args[2][5], "severe")
        self.assertEqual(args[2][6], 95)
        self.assertEqual(args[2][8], 7)
        self.assertEqual(args[2][9], date(2026, 12, 6))


if __name__ == "__main__":
    unittest.main()
