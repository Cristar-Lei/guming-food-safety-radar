from __future__ import annotations

import unittest
from datetime import date, datetime

from app.card import (
    build_card,
    build_quiet_card,
    build_quiet_text,
    build_text,
    build_todo_card,
    build_todo_text,
)
from app.agent import PushInsight
from app.rules import Finding, Report, StoreRisk


class CardTest(unittest.TestCase):
    def _report(self, level: str = "severe") -> Report:
        risk = StoreRisk(
            store_id=1,
            store_name="奶茶门店杭州西湖店",
            report_date=date(2026, 12, 5),
            score=100 if level == "severe" else 0,
            level=level,
            findings=[
                Finding("temperature_high", "high", "冰箱温度持续超过 8°C", "02:10–03:05 连续 55 分钟最高 9.8°C", {})
            ]
            if level not in {"normal", "low"}
            else [],
            suggestions=["立即停用相关批次"] if level not in {"normal", "low"} else [],
            store_code="GM001",
            manager_name="王敏",
            manager_open_id="ou_region_1",
            supervisor_name="张店长",
            supervisor_open_id="ou_store_1",
            handling_status="verified",
            handling_note="已检查制冷设备并完成温度复测，区域经理已复核闭环",
            handler_name="张店长",
            handled_at=datetime(2026, 12, 5, 16, 0),
        )
        if level == "severe":
            counts = {"severe": 1, "high": 0, "medium": 0, "low": 0, "normal": 49}
        elif level == "normal":
            counts = {"severe": 0, "high": 0, "medium": 0, "low": 0, "normal": 50}
        else:
            counts = {"severe": 0, "high": 0, "medium": 0, "low": 1, "normal": 49}
        return Report(
            report_date=date(2026, 12, 5),
            total_stores=50,
            counts=counts,
            top_risks=[risk] if level != "normal" else [],
            generated_at=datetime(2026, 12, 6, 9, 0),
        )

    def test_card_contains_risk_evidence_and_mentions(self) -> None:
        card = build_card(self._report())
        self.assertEqual(card["header"]["template"], "red")
        content = "\n".join(str(element) for element in card["elements"])
        self.assertIn("奶茶门店杭州西湖店", content)
        self.assertIn("ou_region_1", content)
        self.assertNotIn("生成时间", content)
        self.assertNotIn("数据为模拟数据", content)

    def test_single_store_card_does_not_use_numbering(self) -> None:
        card = build_card(self._report())
        content = "\n".join(str(element) for element in card["elements"])

        self.assertIn("**奶茶门店杭州西湖店（严重风险 · 100 分）**", content)
        self.assertNotIn("**1. 奶茶门店杭州西湖店", content)

    def test_text_fallback_contains_store(self) -> None:
        text = build_text(self._report())
        self.assertIn("奶茶门店杭州西湖店", text)
        self.assertIn("严重", text)

    def test_no_risk_card_is_green(self) -> None:
        card = build_card(self._report("normal"))
        self.assertEqual(card["header"]["template"], "green")
        self.assertIn("未发现低风险及以上", str(card["elements"]))

    def test_daily_card_contains_handling_and_recipient(self) -> None:
        report = self._report()
        risk = report.top_risks[0]
        card = build_todo_card("王敏", [risk], report.report_date, report.generated_at, "ou_region_1")
        content = "\n".join(str(element) for element in card["elements"])
        self.assertIn("城市食安日报", card["header"]["title"]["content"])
        self.assertIn("王敏", card["header"]["title"]["content"])
        self.assertIn("处理：已复核", content)
        self.assertIn("区域经理已复核闭环", content)
        self.assertNotIn("建议：", content)
        self.assertNotIn("待办", content)
        self.assertNotIn("立即停用相关批次", content)
        self.assertIn("ou_region_1", content)
        self.assertIn("<at id=ou_region_1></at>", content)

    def test_daily_region_card_includes_normal_stores(self) -> None:
        normal = StoreRisk(
            store_id=2,
            store_name="奶茶门店杭州拱墅大关店",
            report_date=date(2026, 12, 5),
            score=0,
            level="normal",
            findings=[],
            suggestions=[],
            store_code="GM006",
            region="杭州拱墅区",
            manager_name="李强",
            supervisor_name="徐店长",
        )
        card = build_todo_card(
            "杭州拱墅区",
            [normal],
            normal.report_date,
            datetime(2026, 12, 6, 9, 0),
            "ou_gongshu",
            region="杭州拱墅区",
        )
        content = "\n".join(str(element) for element in card["elements"])
        self.assertIn("城市食安日报", card["header"]["title"]["content"])
        self.assertIn("杭州拱墅区", card["header"]["title"]["content"])
        self.assertEqual(card["header"]["template"], "green")
        self.assertIn("正常门店（1 家）", content)
        self.assertIn("奶茶门店杭州拱墅大关店", content)
        self.assertIn("GM006 · 正常 · 风险 0 分", content)
        self.assertNotIn("状态：正常", content)
        self.assertIn("ou_gongshu", content)

    def test_daily_card_compacts_normal_store_list(self) -> None:
        abnormal = self._report().top_risks[0]
        normal_stores = [
            StoreRisk(
                store_id=index,
                store_name=f"奶茶门店正常{index}店",
                report_date=date(2026, 12, 5),
                score=0,
                level="normal",
                findings=[],
                suggestions=["保持现有温控和效期检查"],
                store_code=f"GM00{index}",
                region="杭州西湖区",
            )
            for index in range(2, 6)
        ]
        card = build_todo_card(
            "杭州西湖区",
            [abnormal, *normal_stores],
            date(2026, 12, 5),
            datetime(2026, 12, 6, 9, 0),
            "ou_region_1",
            region="杭州西湖区",
        )
        content = "\n".join(str(element) for element in card["elements"])

        self.assertEqual(card["header"]["template"], "blue")
        self.assertIn("需关注 **1** 家", content)
        self.assertIn("需关注门店（1 家）", content)
        self.assertIn("**奶茶门店杭州西湖店（严重风险 · 100 分）**", content)
        self.assertNotIn("**1. 奶茶门店杭州西湖店", content)
        self.assertIn("正常门店（4 家）", content)
        for store in normal_stores:
            self.assertIn(store.store_name, content)
        self.assertIn("正常 · 风险 0 分", content)
        self.assertEqual(content.count("保持现有温控和效期检查"), 0)

    def test_realtime_card_mentions_only_region_manager(self) -> None:
        report = self._report()
        risk = report.top_risks[0]
        card = build_todo_card(
            "杭州西湖区",
            [risk],
            report.report_date,
            report.generated_at,
            "ou_region_1",
            kind="realtime",
            region="杭州西湖区",
        )
        content = "\n".join(str(element) for element in card["elements"])
        self.assertIn("食安紧急告警", card["header"]["title"]["content"])
        self.assertIn("杭州西湖区", card["header"]["title"]["content"])
        self.assertIn("ou_region_1", content)
        self.assertIn("<at id=ou_region_1></at>", content)
        self.assertNotIn("ou_store_1", content)

    def test_daily_city_card_mentions_all_city_managers(self) -> None:
        report = self._report()
        risk = report.top_risks[0]
        card = build_todo_card(
            "杭州市",
            [risk],
            report.report_date,
            report.generated_at,
            fallback_open_ids=["ou_gongshu", "ou_xihu"],
            fallback_names=["杭州钱塘区（未绑定）"],
            region="华东-浙江-杭州",
        )
        text = build_todo_text(
            "杭州市",
            [risk],
            report.report_date,
            report.generated_at,
            fallback_open_ids=["ou_gongshu", "ou_xihu"],
            fallback_names=["杭州钱塘区（未绑定）"],
            region="华东-浙江-杭州",
        )
        content = "\n".join(str(element) for element in card["elements"])

        self.assertIn("城市食安日报", card["header"]["title"]["content"])
        self.assertIn("<at id=ou_gongshu></at>", content)
        self.assertIn("<at id=ou_xihu></at>", content)
        self.assertIn("杭州钱塘区（未绑定）", content)
        self.assertIn('<at user_id="ou_gongshu"></at>', text)
        self.assertIn('<at user_id="ou_xihu"></at>', text)

    def test_unbound_manager_is_not_rendered_as_fake_mention(self) -> None:
        report = self._report()
        risk = report.top_risks[0]
        risk.manager_open_id = ""
        card = build_todo_card(
            "杭州西湖区",
            [risk],
            report.report_date,
            report.generated_at,
            "",
            region="杭州西湖区",
        )
        content = "\n".join(str(element) for element in card["elements"])
        self.assertIn("未绑定 Open ID", content)
        self.assertNotIn("<at id=", content)

    def test_realtime_todo_text_marks_urgent(self) -> None:
        report = self._report()
        risk = report.top_risks[0]
        text = build_todo_text(
            "王敏",
            [risk],
            report.report_date,
            report.generated_at,
            "ou_region_1",
            kind="realtime",
        )
        self.assertIn("食安紧急告警", text)
        self.assertIn("立即处理", text)
        self.assertIn("奶茶门店杭州西湖店", text)
        self.assertIn('<at user_id="ou_region_1"></at>', text)
        self.assertNotIn("<at id=", text)


    def test_agent_insight_adds_summary_and_overrides_advice(self) -> None:
        report = self._report()
        risk = report.top_risks[0]
        insight = PushInsight(
            region_summary="本区整体风险偏高，建议优先处理冷链异常门店。",
            complaint_summary="今日投诉 3 条，主要为饮品发酸，退款合计 ¥88.00。",
            complaint_count=3,
            advice_by_store={risk.store_id: ["AI 建议：立即封存可疑批次并回访投诉顾客"]},
            source="ai",
        )
        card = build_todo_card(
            "杭州西湖区",
            [risk],
            report.report_date,
            report.generated_at,
            "ou_region_1",
            region="华东-浙江-杭州-西湖",
            insight=insight,
        )
        text = build_todo_text(
            "杭州西湖区",
            [risk],
            report.report_date,
            report.generated_at,
            "ou_region_1",
            region="华东-浙江-杭州-西湖",
            insight=insight,
        )
        card_content = "\n".join(str(element) for element in card["elements"])
        for content in (card_content, text):
            self.assertIn("本区整体风险偏高", content)
            self.assertIn("投诉总结", content)
            self.assertIn("饮品发酸", content)
            self.assertNotIn("AI 建议：立即封存可疑批次并回访投诉顾客", content)
            self.assertNotIn("立即停用相关批次", content)
            self.assertNotIn("待办", content)
            self.assertNotIn("生成时间", content)
            self.assertNotIn("数据为模拟数据", content)
            self.assertNotIn("实时告警已按", content)

    def test_realtime_card_keeps_advice(self) -> None:
        report = self._report()
        insight = PushInsight(
            advice_by_store={report.top_risks[0].store_id: ["立即封存可疑批次并回访投诉顾客"]},
            source="ai",
        )
        card = build_todo_card(
            "杭州西湖区",
            report.top_risks,
            report.report_date,
            report.generated_at,
            "ou_region_1",
            kind="realtime",
            insight=insight,
        )
        content = "\n".join(str(element) for element in card["elements"])
        self.assertIn("建议：", content)
        self.assertIn("立即封存可疑批次并回访投诉顾客", content)

    def test_quiet_digest_card_uses_region_summary_and_advice(self) -> None:
        report = self._report()
        risk = report.top_risks[0]
        insight = PushInsight(
            region_summary="静默期间冷链异常集中，请在营业前完成复核。",
            advice_by_store={risk.store_id: ["营业前完成温度复测并留存照片"]},
            source="ai",
        )
        card = build_quiet_card(
            "杭州西湖区",
            [risk],
            report.report_date,
            report.generated_at,
            "ou_region_1",
            region="华东-浙江-杭州-西湖",
            insight=insight,
        )
        text = build_quiet_text(
            "杭州西湖区",
            [risk],
            report.report_date,
            report.generated_at,
            "ou_region_1",
            region="华东-浙江-杭州-西湖",
            insight=insight,
        )
        content = "\n".join(str(element) for element in card["elements"])
        self.assertIn("静默时段异常汇总", card["header"]["title"]["content"])
        for value in (content, text):
            self.assertIn("静默时段共 1 家门店触发异常", value)
            self.assertIn("静默期间冷链异常集中", value)
            self.assertIn("营业前完成温度复测并留存照片", value)

    def test_single_realtime_store_and_advice_do_not_use_numbering(self) -> None:
        report = self._report()
        risk = report.top_risks[0]
        insight = PushInsight(
            advice_by_store={risk.store_id: ["立即封存可疑批次并回访投诉顾客"]},
            source="ai",
        )
        card = build_todo_card(
            "杭州西湖区",
            [risk],
            report.report_date,
            report.generated_at,
            "ou_region_1",
            kind="realtime",
            insight=insight,
        )
        text = build_todo_text(
            "杭州西湖区",
            [risk],
            report.report_date,
            report.generated_at,
            "ou_region_1",
            kind="realtime",
            insight=insight,
        )
        content = "\n".join(str(element) for element in card["elements"])

        self.assertIn("**奶茶门店杭州西湖店（GM001 · 严重风险 · 100 分）**", content)
        self.assertNotIn("**1. 奶茶门店杭州西湖店", content)
        self.assertIn("**建议：**", content)
        self.assertIn("立即封存可疑批次并回访投诉顾客", content)
        self.assertNotIn("1. 立即封存可疑批次并回访投诉顾客", content)
        self.assertNotIn("1. 奶茶门店杭州西湖店", text)
        self.assertIn("建议：立即封存可疑批次并回访投诉顾客", text)
        self.assertNotIn("建议 1：", text)

    def test_multiple_stores_and_advice_keep_numbering(self) -> None:
        report = self._report()
        first = report.top_risks[0]
        second = StoreRisk(
            store_id=2,
            store_name="奶茶门店杭州拱墅店",
            report_date=date(2026, 12, 5),
            score=80,
            level="high",
            findings=[Finding("expiry_high", "high", "批次临期", "鲜奶批次剩余 2 小时", {})],
            suggestions=["今日闭店前完成核查"],
            store_code="GM002",
            region="杭州拱墅区",
        )
        insight = PushInsight(
            advice_by_store={
                first.store_id: ["封存相关批次", "回访投诉顾客"],
                second.store_id: ["今日闭店前完成核查"],
            },
            source="ai",
        )
        card = build_todo_card(
            "杭州市",
            [first, second],
            report.report_date,
            report.generated_at,
            "ou_region_1",
            kind="realtime",
            insight=insight,
        )
        content = "\n".join(str(element) for element in card["elements"])

        self.assertIn("**1. 奶茶门店杭州西湖店", content)
        self.assertIn("**2. 奶茶门店杭州拱墅店", content)
        self.assertIn("1. 封存相关批次", content)
        self.assertIn("2. 回访投诉顾客", content)
        self.assertIn("**建议：**", content)
        self.assertIn("今日闭店前完成核查", content)
        self.assertNotIn("1. 今日闭店前完成核查", content)


if __name__ == "__main__":
    unittest.main()
