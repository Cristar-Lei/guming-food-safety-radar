from __future__ import annotations

import unittest
from datetime import date
from unittest.mock import patch

from app import recipients
from app.rules import Finding, StoreRisk


def _risk(store_id: int, region: str, manager_name: str, level: str = "high") -> StoreRisk:
    findings = [Finding("temperature_high", "high", "温度异常", "温度异常", {})] if level not in {"normal", "low"} else []
    return StoreRisk(
        store_id=store_id,
        store_name=f"奶茶门店{region}店",
        report_date=date(2026, 12, 6),
        score=0 if level == "normal" else (20 if level == "low" else 60),
        level=level,
        findings=findings,
        suggestions=["检查冰箱"] if level not in {"normal", "low"} else [],
        store_code=f"GM{store_id:03d}",
        region=region,
        manager_name=manager_name,
        manager_open_id=f"ou_manager_{store_id}",
        supervisor_name=f"店长{store_id}",
        supervisor_open_id=f"ou_supervisor_{store_id}",
    )


class RecipientTest(unittest.TestCase):
    def test_longest_prefix_wins(self) -> None:
        items = [
            recipients.Recipient(1, "华东-浙江-杭州", "杭州大区", "region"),
            recipients.Recipient(2, "华东-浙江-杭州-拱墅", "杭州拱墅区", "region"),
        ]
        matched = recipients.match_recipient(_risk(1, "华东-浙江-杭州-拱墅", "李强"), items)
        self.assertIsNotNone(matched)
        self.assertEqual(matched.display_name, "杭州拱墅区")

    def test_store_code_prefix_matches(self) -> None:
        items = [recipients.Recipient(1, "GM001", "一店负责人", "store_code")]
        matched = recipients.match_recipient(_risk(1, "华东-浙江-杭州-拱墅", "李强"), items)
        self.assertIsNotNone(matched)
        self.assertEqual(matched.display_name, "一店负责人")

    def test_group_risks_excludes_normal_and_includes_low_risk(self) -> None:
        items = [
            recipients.Recipient(1, "华东-浙江-杭州-拱墅", "杭州拱墅区", "region", "ou_gongshu"),
            recipients.Recipient(2, "华东-浙江-杭州-西湖", "杭州西湖区", "region", "ou_xihu"),
        ]
        risks = [
            _risk(1, "华东-浙江-杭州-拱墅", "李强", "high"),
            _risk(2, "华东-浙江-杭州-拱墅", "李强", "normal"),
            _risk(3, "华东-浙江-杭州-西湖", "王敏", "low"),
            _risk(5, "华东-浙江-宁波-海曙", "赵磊", "high"),
        ]
        with patch("app.recipients.load_recipients", return_value=items):
            groups = recipients.group_risks(object(), risks)

        by_city = {group.region: group for group in groups}
        self.assertEqual(
            set(by_city),
            {"华东-浙江-杭州", "华东-浙江-宁波"},
        )
        self.assertEqual(len(by_city["华东-浙江-杭州"].risks), 2)
        self.assertEqual(
            [risk.level for risk in by_city["华东-浙江-杭州"].risks],
            ["high", "low"],
        )
        self.assertEqual(by_city["华东-浙江-杭州"].display_name, "杭州市")
        self.assertEqual(by_city["华东-浙江-杭州"].open_ids, ["ou_gongshu", "ou_xihu"])
        self.assertEqual(by_city["华东-浙江-宁波"].display_name, "宁波市")
        self.assertEqual(by_city["华东-浙江-宁波"].open_id, "ou_manager_5")

    def test_daily_group_can_include_all_cities_and_normal_stores(self) -> None:
        items = [
            recipients.Recipient(1, "华东-浙江-杭州-拱墅", "杭州拱墅区", "region", "ou_gongshu"),
            recipients.Recipient(2, "华东-浙江-宁波-海曙", "宁波海曙区", "region", "ou_haishu"),
        ]
        risks = [
            _risk(1, "华东-浙江-杭州-拱墅", "李强", "high"),
            _risk(2, "华东-浙江-杭州-拱墅", "李强", "normal"),
            _risk(3, "华东-浙江-宁波-海曙", "王敏", "normal"),
        ]
        with patch("app.recipients.load_recipients", return_value=items):
            groups = recipients.group_risks(object(), risks, include_normal=True)

        by_city = {group.region: group for group in groups}
        self.assertEqual(set(by_city), {"华东-浙江-杭州", "华东-浙江-宁波"})
        self.assertEqual(len(by_city["华东-浙江-杭州"].risks), 2)
        self.assertEqual(len(by_city["华东-浙江-宁波"].risks), 1)
        self.assertEqual(by_city["华东-浙江-宁波"].risks[0].level, "normal")

    def test_match_group_members_to_region_recipients(self) -> None:
        rows = [
            {"id": 1, "prefix": "华东-浙江-杭州-拱墅", "match_field": "region", "open_id": ""},
            {"id": 2, "prefix": "华东-浙江-杭州-西湖", "match_field": "region", "open_id": ""},
            {"id": 3, "prefix": "GM001", "match_field": "store_code", "open_id": ""},
        ]
        members = [
            {"member_id": "ou_gongshu", "name": "杭州拱墅区"},
            {"member_id": "ou_xihu", "name": "奶茶门店 杭州西湖区 区域经理"},
        ]
        matches = recipients.match_group_members_to_recipients(rows, members)
        by_id = {item[0]: (item[1], item[2]) for item in matches}
        self.assertEqual(by_id[1], ("杭州拱墅区", "ou_gongshu"))
        self.assertEqual(by_id[2], ("奶茶门店 杭州西湖区 区域经理", "ou_xihu"))
        self.assertNotIn(3, by_id)

    def test_group_nickname_with_person_name_matches_region(self) -> None:
        rows = [
            {"id": 7, "prefix": "西北-陕西-西安-雁塔", "match_field": "region", "open_id": ""},
        ]
        members = [{"member_id": "ou_liuning", "name": "西安雁塔区刘宁"}]

        matches = recipients.match_group_members_to_recipients(rows, members)

        self.assertEqual(matches, [(7, "西安雁塔区刘宁", "ou_liuning")])

    def test_single_risk_group_uses_region_manager_open_id(self) -> None:
        items = [recipients.Recipient(1, "华东-浙江-杭州-拱墅", "杭州拱墅区", "region", "ou_gongshu")]
        group = recipients.group_for_single_risk(_risk(1, "华东-浙江-杭州-拱墅", "李强"), items)
        self.assertEqual(group.region, "华东-浙江-杭州-拱墅")
        self.assertEqual(group.display_name, "杭州拱墅区")
        self.assertEqual(group.open_id, "ou_gongshu")

    def test_quiet_groups_use_district_and_exclude_normal(self) -> None:
        items = [
            recipients.Recipient(1, "华东-浙江-杭州-拱墅", "杭州拱墅区", "region", "ou_gongshu"),
            recipients.Recipient(2, "华东-浙江-杭州-西湖", "杭州西湖区", "region", "ou_xihu"),
        ]
        risks = [
            _risk(1, "华东-浙江-杭州-拱墅", "李强", "high"),
            _risk(2, "华东-浙江-杭州-拱墅", "李强", "low"),
            _risk(3, "华东-浙江-杭州-西湖", "王敏", "normal"),
        ]
        with patch("app.recipients.load_recipients", return_value=items):
            groups = recipients.group_quiet_risks(object(), risks)

        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].region, "华东-浙江-杭州-拱墅")
        self.assertEqual(groups[0].display_name, "杭州拱墅区")
        self.assertEqual(groups[0].open_ids, ["ou_gongshu"])
        self.assertEqual([risk.store_id for risk in groups[0].risks], [1, 2])

    @patch("app.recipients.db.insert_rows", return_value=1)
    @patch("app.recipients.db.execute")
    @patch("app.recipients.db.fetch_all")
    def test_sync_group_members_stores_directory_and_updates_region(
        self,
        fetch_all,
        execute,
        insert_rows,
    ) -> None:
        fetch_all.return_value = [
            {
                "id": 7,
                "prefix": "西北-陕西-西安-雁塔",
                "display_name": "西安雁塔区",
                "match_field": "region",
                "open_id": "",
                "enabled": 1,
            }
        ]
        members = [
            {
                "member_id": "ou_liuning",
                "open_id": "ou_liuning",
                "user_id": "",
                "id_type": "open_id",
                "name": "西安雁塔区刘宁",
            }
        ]

        conn = object()
        result = recipients.sync_group_members(conn, "oc_group", members)

        self.assertEqual(result["matched"], 1)
        self.assertEqual(result["members_with_open_id"], 1)
        self.assertEqual(result["missing_regions"], [])
        execute.assert_any_call(
            conn,
            "UPDATE push_recipients SET open_id = %s WHERE id = %s",
            ("ou_liuning", 7),
        )
        self.assertEqual(insert_rows.call_args.args[1], "feishu_group_members")

    @patch("app.recipients.db.insert_rows", return_value=1)
    @patch("app.recipients.db.execute")
    @patch("app.recipients.db.fetch_all")
    def test_sync_group_members_keeps_existing_manual_binding(
        self,
        fetch_all,
        execute,
        _insert_rows,
    ) -> None:
        fetch_all.return_value = [
            {
                "id": 7,
                "prefix": "西北-陕西-西安-雁塔",
                "display_name": "西安雁塔区",
                "match_field": "region",
                "open_id": "ou_manual_choice",
                "enabled": 1,
            }
        ]
        members = [
            {
                "member_id": "ou_auto_match",
                "open_id": "ou_auto_match",
                "user_id": "",
                "id_type": "open_id",
                "name": "西安雁塔区刘宁",
            }
        ]

        result = recipients.sync_group_members(object(), "oc_group", members)

        self.assertEqual(result["matched"], 1)
        self.assertEqual(result["updated"], 0)
        update_calls = [
            call for call in execute.call_args_list
            if "UPDATE push_recipients" in str(call.args[1])
        ]
        self.assertEqual(update_calls, [])


if __name__ == "__main__":
    unittest.main()
