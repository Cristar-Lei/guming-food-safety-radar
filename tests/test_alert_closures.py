from __future__ import annotations

import unittest
from unittest.mock import patch

from app import alert_closures


class AlertClosuresTest(unittest.TestCase):
    def test_store_filter_binds_every_placeholder(self) -> None:
        calls: list[tuple[str, tuple[object, ...]]] = []

        def fetch_all(_conn, sql: str, params=()):
            calls.append((sql, tuple(params)))
            self.assertEqual(sql.count("%s"), len(params))
            if "FROM stores" in sql:
                return [
                    {
                        "id": 3,
                        "store_code": "GM003",
                        "name": "奶茶门店杭州西湖店",
                        "region": "华东-浙江-杭州-西湖",
                        "city": "杭州",
                        "address": "杭州市西湖区人民路3号",
                    }
                ]
            if len(calls) == 2:
                return [
                    {
                        "alert_type": "cold_chain_temperature",
                        "alert_level": "high",
                        "closure_status": "closed",
                        "closure_duration_minutes": 86,
                    }
                ]
            return []

        with patch.object(alert_closures.db, "fetch_all", side_effect=fetch_all):
            result = alert_closures.fetch_alert_closures(
                object(),
                {
                    "store_ids": ["GM003"],
                    "days": 30,
                    "status": "closed",
                    "data_source": "mock",
                },
            )

        self.assertEqual(result["summary"]["count"], 1)
        self.assertEqual(result["summary"]["closed"], 1)
        self.assertEqual(result["summary"]["avg_closure_minutes"], 86)
        self.assertGreaterEqual(len(calls), 3)

    def test_store_names_and_administrative_scopes_resolve_to_stores(self) -> None:
        stores = [
            {
                "id": 7,
                "store_code": "GM007",
                "name": "奶茶门店上海陆家嘴店",
                "region": "华东-上海-上海-浦东",
                "city": "上海",
                "address": "上海市浦东新区人民路7号",
            },
            {
                "id": 8,
                "store_code": "GM008",
                "name": "奶茶门店上海张江店",
                "region": "华东-上海-上海-浦东",
                "city": "上海",
                "address": "上海市浦东新区人民路8号",
            },
            {
                "id": 11,
                "store_code": "GM011",
                "name": "奶茶门店杭州拱墅店",
                "region": "华东-浙江-杭州-拱墅",
                "city": "杭州",
                "address": "杭州市拱墅区人民路11号",
            },
        ]
        cases = {
            "奶茶门店上海陆家嘴店": [7],
            "上海陆家嘴店": [7],
            "陆家嘴店": [7],
            "上海陆家嘴": [7],
            "上海市陆家嘴": [7],
            "上海市浦东新区": [7, 8],
            "浦东": [7, 8],
            "上海": [7, 8],
            "杭州": [11],
            "浙江省": [11],
        }

        with patch.object(alert_closures.db, "fetch_all", return_value=stores):
            for query, expected in cases.items():
                with self.subTest(query=query):
                    self.assertEqual(
                        alert_closures._store_scope_ids(
                            object(),
                            {"store_query": query},
                        ),
                        expected,
                    )
            self.assertEqual(
                alert_closures._store_scope_ids(
                    object(),
                    {"store_ids": ["GM007"]},
                ),
                [7],
            )
            self.assertEqual(
                alert_closures._store_scope_ids(
                    object(),
                    {"province": "浙江省"},
                ),
                [11],
            )
            self.assertIsNone(
                alert_closures._store_scope_ids(
                    object(),
                    {"store_query": "今天所有门店异常"},
                )
            )


if __name__ == "__main__":
    unittest.main()
