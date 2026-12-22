from __future__ import annotations

import unittest

from app import regions
from app.seed import REGION_STORES


class RegionTest(unittest.TestCase):
    def test_split_four_level_label(self) -> None:
        parts = regions.split_region_label("华东-浙江-杭州-拱墅")
        self.assertEqual(parts.values(), ("华东", "浙江", "杭州", "拱墅"))
        self.assertEqual(regions.display_path(parts), "华东 / 浙江省 / 杭州市 / 拱墅区")
        self.assertEqual(regions.region_issues("华东-浙江-杭州-拱墅"), [])

    def test_display_municipality_as_province(self) -> None:
        parts = regions.split_region_label("华东-上海-上海-浦东")
        self.assertEqual(regions.display_path(parts), "华东 / 上海市 / 上海市 / 浦东新区")

    def test_city_name_in_province_slot_is_still_a_city(self) -> None:
        for city in ("南京", "苏州", "宁波"):
            with self.subTest(city=city):
                self.assertEqual(regions.display_part(city, 1), f"{city}市")
                self.assertNotIn("省", regions.display_part(city, 1))

    def test_legacy_city_level_labels_get_province_and_district(self) -> None:
        cases = {
            "华东-南京-鼓楼": ("华东", "江苏", "南京", "鼓楼"),
            "华东-苏州-姑苏": ("华东", "江苏", "苏州", "姑苏"),
            "华东-宁波-海曙": ("华东", "浙江", "宁波", "海曙"),
            "华东-上海-浦东": ("华东", "上海", "上海", "浦东"),
            "华东-浙江-南京-鼓楼": ("华东", "江苏", "南京", "鼓楼"),
        }
        for label, expected in cases.items():
            with self.subTest(label=label):
                self.assertEqual(regions.split_region_label(label).values(), expected)
                self.assertEqual(regions.region_issues(label), [])

    def test_old_label_without_district_is_reported(self) -> None:
        parts = regions.split_region_label("华东-南京")
        self.assertEqual(parts.values(), ("华东", "江苏", "南京", ""))
        self.assertIn("缺少区/县", regions.region_issues("华东-南京"))

    def test_build_hierarchy(self) -> None:
        tree = regions.build_hierarchy(
            [
                "华东-江苏-南京-鼓楼",
                "华东-江苏-苏州-姑苏",
                "华东-浙江-杭州-拱墅",
                "华东-浙江-杭州-西湖",
                "华东-浙江-宁波-海曙",
                "华东-上海-上海-浦东",
                "西北-陕西-西安-雁塔",
            ]
        )
        by_macro = {item["value"]: item for item in tree}
        self.assertEqual(set(by_macro), {"华东", "西北"})
        provinces = {item["value"]: item for item in by_macro["华东"]["provinces"]}
        self.assertEqual(set(provinces), {"江苏", "浙江", "上海"})
        jiangsu_cities = {item["value"] for item in provinces["江苏"]["cities"]}
        self.assertEqual(jiangsu_cities, {"南京", "苏州"})
        cities = {item["value"]: item for item in provinces["浙江"]["cities"]}
        self.assertEqual(set(cities), {"杭州", "宁波"})
        self.assertEqual([item["value"] for item in cities["杭州"]["districts"]], ["拱墅", "西湖"])

    def test_seed_hierarchy_supports_expected_drilldown(self) -> None:
        tree = regions.build_hierarchy(label for label, _city, _stores, _manager in REGION_STORES)
        by_macro = {item["value"]: item for item in tree}
        east = {item["value"]: item for item in by_macro["华东"]["provinces"]}
        self.assertEqual(set(east), {"江苏", "上海", "浙江"})
        jiangsu = {item["value"]: item for item in east["江苏"]["cities"]}
        self.assertEqual(set(jiangsu), {"南京", "苏州"})
        zhejiang = {item["value"]: item for item in east["浙江"]["cities"]}
        self.assertEqual(set(zhejiang), {"宁波", "杭州"})
        hangzhou_districts = {item["value"] for item in zhejiang["杭州"]["districts"]}
        self.assertEqual(hangzhou_districts, {"拱墅", "西湖"})
        self.assertIn("西北", by_macro)
        self.assertIn("陕西", {item["value"] for item in by_macro["西北"]["provinces"]})

    def test_region_aliases_support_group_nickname(self) -> None:
        aliases = regions.region_aliases("华东-浙江-杭州-拱墅")
        self.assertIn("华东浙江杭州拱墅", aliases)
        self.assertIn("杭州拱墅", aliases)
        self.assertIn("杭州拱墅区", aliases)
        self.assertIn("拱墅", aliases)

    def test_city_scope_label_drops_district(self) -> None:
        self.assertEqual(
            regions.city_scope_label("华东-浙江-杭州-拱墅"),
            "华东-浙江-杭州",
        )
        self.assertEqual(regions.city_scope("华东-浙江-杭州-拱墅"), ("华东", "浙江", "杭州"))
        self.assertEqual(regions.city_display_name("华东-浙江-杭州-拱墅"), "杭州市")

    def test_in_scope_filters_by_macro_and_city(self) -> None:
        label = "华东-浙江-杭州-拱墅"
        self.assertTrue(regions.in_scope(label, "华东", ""))
        self.assertTrue(regions.in_scope(label, "华东", "杭州"))
        self.assertFalse(regions.in_scope(label, "西北", ""))
        self.assertFalse(regions.in_scope(label, "华东", "宁波"))
        self.assertTrue(regions.in_scope(label, "", ""))

    def test_scope_options_builds_macro_and_city_buttons(self) -> None:
        labels = [
            "华东-浙江-杭州-拱墅",
            "华东-浙江-杭州-西湖",
            "华东-浙江-宁波-海曙",
            "西北-陕西-西安-雁塔",
        ]

        options = regions.scope_options(labels, "华东")

        macros = {item["value"]: item for item in options["macros"]}
        self.assertEqual(macros[""]["count"], 4)
        self.assertEqual(macros["华东"]["count"], 3)
        self.assertEqual(macros["西北"]["count"], 1)
        cities = {item["value"]: item for item in options["cities"]}
        self.assertEqual(cities[""]["count"], 3)
        self.assertEqual(cities["杭州"]["label"], "杭州市")
        self.assertEqual(cities["杭州"]["province"], "浙江")
        self.assertEqual(cities["杭州"]["province_label"], "浙江省")
        self.assertEqual(cities["杭州"]["count"], 2)
        self.assertEqual(cities["宁波"]["count"], 1)
        self.assertNotIn("西安", cities)

    def test_scope_districts_builds_buttons_for_selected_city(self) -> None:
        labels = [
            "华东-浙江-杭州-拱墅",
            "华东-浙江-杭州-拱墅",
            "华东-浙江-杭州-西湖",
            "华东-浙江-宁波-海曙",
        ]

        options = regions.scope_districts(labels, "华东", "浙江", "杭州")

        by_value = {item["value"]: item for item in options}
        self.assertEqual(by_value[""]["count"], 3)
        self.assertEqual(by_value["拱墅"]["label"], "拱墅区")
        self.assertEqual(by_value["拱墅"]["count"], 2)
        self.assertEqual(by_value["西湖"]["count"], 1)
        self.assertNotIn("海曙", by_value)


if __name__ == "__main__":
    unittest.main()
