from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable

from .divisions import CITY_DISPLAY, CITY_DISTRICTS, CITY_PROVINCE, PROVINCE_DISPLAY


@dataclass(frozen=True)
class RegionParts:
    macro: str = ""
    province: str = ""
    city: str = ""
    district: str = ""

    @property
    def label(self) -> str:
        return "-".join(part for part in (self.macro, self.province, self.city, self.district) if part)

    def values(self) -> tuple[str, str, str, str]:
        return self.macro, self.province, self.city, self.district


_NAME_SUFFIXES = (
    "特别行政区",
    "自治区",
    "自治州",
    "地区",
    "新区",
    "省",
    "市",
    "区",
    "县",
    "旗",
    "盟",
)
_ETHNIC_SUFFIXES = ("壮族", "回族", "维吾尔")
_DISTRICT_SUFFIXES = ("区", "县", "市", "旗")
_DISTRICT_ALIASES = {
    ("苏州", "工业园"): "苏州工业园",
}


def division_key(value: Any) -> str:
    """把行政区划名称归一化为短名称：浙江省 -> 浙江，浦东新区 -> 浦东。"""
    text = str(value or "").strip()
    if not text:
        return ""
    for suffix in _NAME_SUFFIXES:
        if text.endswith(suffix):
            text = text[: -len(suffix)]
            break
    for ethnic in _ETHNIC_SUFFIXES:
        if text.endswith(ethnic):
            text = text[: -len(ethnic)]
            break
    return text


def is_province(value: Any) -> bool:
    return division_key(value) in PROVINCE_DISPLAY


def is_city(value: Any) -> bool:
    return division_key(value) in CITY_PROVINCE


def province_for_city(value: Any) -> str:
    return CITY_PROVINCE.get(division_key(value), "")


def _canonical_city(value: Any) -> str:
    key = division_key(value)
    return key if key in CITY_PROVINCE else str(value or "").strip()


def _canonical_district(city: Any, value: Any) -> str:
    city_key = division_key(city)
    key = division_key(value)
    key = _DISTRICT_ALIASES.get((city_key, key), key)
    if key in CITY_DISTRICTS.get(city_key, {}):
        return key
    return str(value or "").strip()


def _district_is_known(city: Any, district: Any) -> bool:
    city_key = division_key(city)
    district_key = division_key(district)
    district_key = _DISTRICT_ALIASES.get((city_key, district_key), district_key)
    return bool(district_key) and district_key in CITY_DISTRICTS.get(city_key, {})


def _canonicalize(raw: list[str]) -> RegionParts:
    if not raw:
        return RegionParts()

    if len(raw) >= 4:
        macro, second, third = raw[0], raw[1], raw[2]
        rest = "-".join(raw[3:])
        second_key = division_key(second)
        third_key = division_key(third)

        # 兼容旧版“大区-市-区-...”标签，例如 华东-南京-鼓楼。
        # 普通城市（非直辖市）优先按旧格式解释；直辖市只有第三段不是市时才按旧格式。
        if second_key in CITY_PROVINCE and (
            second_key not in PROVINCE_DISPLAY
            or _district_is_known(second_key, third_key)
            or third_key not in CITY_PROVINCE
        ):
            return RegionParts(
                macro=macro,
                province=province_for_city(second_key),
                city=_canonical_city(second_key),
                district=_canonical_district(second_key, third_key),
            )

        city_key = third_key if third_key in CITY_PROVINCE else third
        province = province_for_city(city_key) or second_key or second
        return RegionParts(
            macro=macro,
            province=province,
            city=_canonical_city(city_key),
            district=_canonical_district(city_key, rest),
        )

    if len(raw) == 3:
        macro, second, third = raw
        second_key = division_key(second)
        third_key = division_key(third)

        # 旧版常见格式：大区-市-区，例如 华东-南京-鼓楼、华东-宁波-海曙。
        if second_key in CITY_PROVINCE and (
            second_key not in PROVINCE_DISPLAY
            or _district_is_known(second_key, third_key)
            or third_key not in CITY_PROVINCE
        ):
            return RegionParts(
                macro=macro,
                province=province_for_city(second_key),
                city=_canonical_city(second_key),
                district=_canonical_district(second_key, third_key),
            )

        # 新版但缺区：大区-省-市，例如 华东-江苏-南京。
        if second_key in PROVINCE_DISPLAY or third_key in CITY_PROVINCE:
            city_key = third_key if third_key in CITY_PROVINCE else third
            province = province_for_city(city_key) or second_key or second
            return RegionParts(
                macro=macro,
                province=province,
                city=_canonical_city(city_key),
                district="",
            )

        return RegionParts(macro=macro, province=second_key, city=third_key, district="")

    if len(raw) == 2:
        macro, second = raw
        second_key = division_key(second)
        if second_key in CITY_PROVINCE and second_key not in PROVINCE_DISPLAY:
            return RegionParts(
                macro=macro,
                province=province_for_city(second_key),
                city=_canonical_city(second_key),
                district="",
            )
        if second_key in PROVINCE_DISPLAY and second_key in CITY_PROVINCE:
            return RegionParts(
                macro=macro,
                province=second_key,
                city=_canonical_city(second_key),
                district="",
            )
        return RegionParts(macro=macro, province=second_key, city="", district="")

    return RegionParts(macro=raw[0], province="", city="", district="")


def split_region_label(label: Any) -> RegionParts:
    """解析并纠正区域标签，兼容旧版“大区-市-区”数据。"""
    raw = [part.strip() for part in str(label or "").split("-") if part.strip()]
    return _canonicalize(raw)


def display_part(value: str, level: int, city: str = "") -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    key = division_key(text)

    if level == 0:
        return text
    if level == 1:
        if key in PROVINCE_DISPLAY:
            return PROVINCE_DISPLAY[key]
        if key in CITY_PROVINCE:
            return CITY_DISPLAY.get(key, f"{key}市")
        return text
    if level == 2:
        if key in CITY_PROVINCE:
            return CITY_DISPLAY.get(key, f"{key}市")
        if text.endswith(("市", "地区", "自治州", "盟")):
            return text
        return f"{text}市"
    if level == 3:
        official = CITY_DISTRICTS.get(division_key(city), {}).get(key)
        if official:
            return official
        if text.endswith(_DISTRICT_SUFFIXES):
            return text
        return f"{text}区"
    return text


def display_parts(parts: RegionParts) -> tuple[str, str, str, str]:
    return (
        display_part(parts.macro, 0),
        display_part(parts.province, 1),
        display_part(parts.city, 2),
        display_part(parts.district, 3, parts.city),
    )


def display_path(parts: RegionParts) -> str:
    return " / ".join(value for value in display_parts(parts) if value)


def short_region_name(label: Any) -> str:
    """给群昵称使用：城市 + 区，例如 华东-浙江-杭州-拱墅 -> 杭州拱墅区。"""
    parts = split_region_label(label)
    district = display_part(parts.district, 3, parts.city)
    if parts.city and district:
        if district.startswith(parts.city):
            return district
        return f"{parts.city}{district}"
    if district:
        return district
    if parts.city:
        return parts.city
    return parts.label


def normalize_name(value: Any) -> str:
    return re.sub(r"[\s\-－—]+", "", str(value or ""))


def region_aliases(label: Any) -> set[str]:
    parts = split_region_label(label)
    aliases: set[str] = set()

    def add(value: Any) -> None:
        normalized = normalize_name(value)
        if normalized:
            aliases.add(normalized)

    district_display = display_part(parts.district, 3, parts.city)
    city_display = display_part(parts.city, 2)
    province_display = display_part(parts.province, 1)
    add(parts.label)
    add(f"{parts.city}{parts.district}")
    add(f"{parts.city}{district_display}")
    add(parts.district)
    add(district_display)
    add(parts.city)
    add(city_display)
    add(parts.province)
    add(province_display)
    return aliases


def region_issues(label: Any) -> list[str]:
    """返回区域标签的真实行政区划问题；用于后台提示旧数据或缺区数据。"""
    parts = split_region_label(label)
    issues: list[str] = []
    if not parts.macro:
        issues.append("缺少大区")
    if not parts.province:
        issues.append("缺少省/直辖市")
    elif not is_province(parts.province):
        issues.append(f"省份“{parts.province}”无法识别")
    if not parts.city:
        issues.append("缺少市")
    elif not is_city(parts.city):
        issues.append(f"城市“{parts.city}”无法识别")
    if parts.city and parts.province and is_city(parts.city):
        factual_province = province_for_city(parts.city)
        if factual_province and factual_province != parts.province:
            issues.append(f"{parts.city}应属于{province_display(factual_province)}")
    if not parts.district:
        issues.append("缺少区/县")
    elif parts.city and is_city(parts.city):
        districts = CITY_DISTRICTS.get(division_key(parts.city), {})
        if districts and division_key(parts.district) not in districts:
            issues.append(f"区/县“{parts.district}”不属于{parts.city}")
    return issues


def province_display(value: str) -> str:
    key = division_key(value)
    return PROVINCE_DISPLAY.get(key, str(value or "").strip())


def build_hierarchy(labels: Iterable[str]) -> list[dict[str, Any]]:
    """把完整标签组织为 大区 → 省 → 市 → 区 的树；值保持纠正后的短名称。"""
    tree: dict[str, dict[str, dict[str, set[str]]]] = {}
    for label in labels:
        parts = split_region_label(label)
        if not parts.macro:
            continue
        provinces = tree.setdefault(parts.macro, {})
        if not parts.province:
            continue
        cities = provinces.setdefault(parts.province, {})
        if not parts.city:
            continue
        districts = cities.setdefault(parts.city, set())
        if parts.district:
            districts.add(parts.district)

    result: list[dict[str, Any]] = []
    for macro in sorted(tree):
        province_items: list[dict[str, Any]] = []
        for province in sorted(tree[macro]):
            city_items: list[dict[str, Any]] = []
            for city in sorted(tree[macro][province]):
                districts = [
                    {"value": district, "label": display_part(district, 3, city)}
                    for district in sorted(tree[macro][province][city])
                ]
                city_items.append(
                    {"value": city, "label": display_part(city, 2), "districts": districts}
                )
            province_items.append(
                {"value": province, "label": display_part(province, 1), "cities": city_items}
            )
        result.append(
            {"value": macro, "label": display_part(macro, 0), "provinces": province_items}
        )
    return result


def city_scope(label: Any) -> tuple[str, str, str]:
    """返回区域标签对应的大区、省和市。"""
    parts = split_region_label(label)
    return parts.macro, parts.province, parts.city


def city_scope_label(label: Any) -> str:
    parts = split_region_label(label)
    return "-".join(value for value in (parts.macro, parts.province, parts.city) if value)


def city_display_name(label: Any) -> str:
    parts = split_region_label(label)
    return display_part(parts.city, 2) if parts.city else parts.macro


def in_scope(label: Any, macro: str = "", city: str = "") -> bool:
    parts = split_region_label(label)
    if macro and parts.macro != macro:
        return False
    if city and parts.city != city:
        return False
    return True


def scope_options(labels: Iterable[str], selected_macro: str = "") -> dict[str, list[dict[str, Any]]]:
    """生成后台的大区、城市筛选按钮及数量。"""
    macro_counts: Counter[str] = Counter()
    city_counts: Counter[tuple[str, str]] = Counter()
    city_provinces: dict[tuple[str, str], str] = {}
    total = 0
    for label in labels:
        parts = split_region_label(label)
        if not parts.macro:
            continue
        total += 1
        macro_counts[parts.macro] += 1
        if parts.city:
            key = (parts.macro, parts.city)
            city_counts[key] += 1
            city_provinces[key] = parts.province
    macros = [{"value": "", "label": "全部大区", "count": total}]
    macros.extend(
        {"value": macro, "label": display_part(macro, 0), "count": count}
        for macro, count in sorted(macro_counts.items())
    )
    cities = [
        {
            "value": "",
            "label": "全部城市",
            "count": sum(city_counts.values()) if not selected_macro else sum(
                count for (macro, _city), count in city_counts.items() if macro == selected_macro
            ),
        }
    ]
    if selected_macro:
        cities.extend(
            {
                "value": city,
                "label": display_part(city, 2),
                "province": city_provinces[(macro, city)],
                "province_label": display_part(city_provinces[(macro, city)], 1),
                "macro": macro,
                "count": count,
            }
            for (macro, city), count in sorted(city_counts.items())
            if macro == selected_macro
        )
    return {"macros": macros, "cities": cities}


def scope_districts(
    labels: Iterable[str],
    macro: str = "",
    province: str = "",
    city: str = "",
) -> list[dict[str, Any]]:
    """生成当前大区/省/市下的区县筛选按钮及数量。"""
    counts: Counter[str] = Counter()
    for label in labels:
        parts = split_region_label(label)
        if macro and parts.macro != macro:
            continue
        if province and parts.province != province:
            continue
        if city and parts.city != city:
            continue
        if parts.district:
            counts[parts.district] += 1
    total = sum(counts.values())
    options = [{"value": "", "label": "全部区", "count": total}]
    options.extend(
        {
            "value": district,
            "label": display_part(district, 3, city),
            "count": count,
        }
        for district, count in sorted(counts.items())
    )
    return options
