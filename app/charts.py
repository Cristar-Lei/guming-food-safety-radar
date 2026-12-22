from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import pygal
from pygal.style import Style

from . import db
from .rules import INDICATOR_DIMENSIONS, RISK_LABELS


RISK_LEVELS = ("severe", "high", "medium", "low", "normal")
RISK_COLORS = ("#dc2626", "#f97316", "#eab308", "#3b82f6", "#16a34a")
DIMENSION_ORDER = ("temperature", "expiry", "check", "complaint", "data_quality")
DIMENSION_COLORS = ("#dc2626", "#f59e0b", "#8b5cf6", "#ec4899", "#64748b")
TEMPERATURE_COLORS = ("#3b82f6", "#dc2626", "#f59e0b", "#7c3aed")
EXPIRY_COLORS = ("#f59e0b",)
CHECK_COLORS = ("#16a34a", "#dc2626")
FONT_FAMILY = "Noto Sans SC, PingFang SC, Microsoft YaHei, Arial, sans-serif"
HORIZONTAL_CHART_MARGIN = {"margin": 10, "margin_left": 56, "margin_right": 14}


@dataclass(frozen=True)
class ChartCard:
    title: str
    hint: str
    svg: str


def _style(colors: tuple[str, ...]) -> Style:
    return Style(
        background="transparent",
        plot_background="transparent",
        foreground="#334155",
        foreground_strong="#0f172a",
        foreground_subtle="#94a3b8",
        colors=colors,
        font_family=FONT_FAMILY,
        value_font_size=10,
        label_font_size=10,
        legend_font_size=10,
        major_label_font_size=10,
    )


def _render(chart: Any) -> str:
    svg = chart.render(is_unicode=True)
    if svg.startswith("<?xml"):
        _, _, svg = svg.partition("\n")
    return svg


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    if isinstance(value, Decimal):
        return float(value)
    return float(value)


def _load_json(value: Any, default: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _dimension_for_rule(rule: str) -> str:
    if rule.startswith("data_"):
        return "data_quality"
    for dimension in ("temperature", "expiry", "check", "complaint"):
        if rule.startswith(dimension):
            return dimension
    return ""


def _compact_batch_label(batch: Any) -> str:
    product_name = str(getattr(batch, "product_name", "") or "未命名商品")
    sku = str(getattr(batch, "sku", "") or "")
    short_sku = sku.rsplit("-", 1)[-1][:10]
    expiry_at = getattr(batch, "expiry_at", None)
    expiry_text = expiry_at.strftime("%m-%d %H:%M") if isinstance(expiry_at, datetime) else ""
    parts = [product_name]
    if short_sku:
        parts.append(short_sku)
    if expiry_text:
        parts.append(expiry_text)
    return " · ".join(parts)


def build_risk_level_chart(counts: dict[str, Any]) -> ChartCard | None:
    total = sum(max(0, _as_int(counts.get(level))) for level in RISK_LEVELS)
    if total <= 0:
        return None
    chart = pygal.Pie(
        style=_style(RISK_COLORS),
        height=300,
        width=560,
        inner_radius=0.58,
        legend_at_bottom=True,
        margin=10,
    )
    for level in RISK_LEVELS:
        chart.add(RISK_LABELS[level], max(0, _as_int(counts.get(level))))
    return ChartCard(
        title="今日风险等级分布",
        hint=f"当前分析日共 {total} 家门店",
        svg=_render(chart),
    )


def build_risk_trend_chart(conn, report_date: date) -> ChartCard | None:
    start = report_date - timedelta(days=6)
    rows = db.fetch_all(
        conn,
        "SELECT score_date, level, COUNT(*) AS count FROM risk_scores "
        "WHERE score_date >= %s AND score_date <= %s AND level <> 'normal' "
        "GROUP BY score_date, level",
        (start, report_date),
    )
    values = {
        (day, str(row.get("level") or "")): _as_int(row.get("count"))
        for row in rows
        if (day := _as_date(row.get("score_date"))) is not None
    }
    dates = [start + timedelta(days=offset) for offset in range(7)]
    levels = ("severe", "high", "medium", "low")
    if not any(values.get((day, level), 0) for day in dates for level in levels):
        return None
    chart = pygal.StackedBar(
        style=_style(RISK_COLORS[:4]),
        height=320,
        width=560,
        legend_at_bottom=True,
        margin=10,
        print_values=False,
    )
    chart.x_labels = [day.strftime("%m-%d") for day in dates]
    for level in levels:
        chart.add(RISK_LABELS[level], [values.get((day, level), 0) for day in dates])
    return ChartCard(
        title="近 7 日风险趋势",
        hint="不含正常门店 · 按风险等级堆叠",
        svg=_render(chart),
    )


def build_dimension_chart(conn, report_date: date) -> ChartCard | None:
    rows = db.fetch_all(
        conn,
        "SELECT reasons FROM risk_scores WHERE score_date = %s AND level <> 'normal'",
        (report_date,),
    )
    counts: Counter[str] = Counter()
    for row in rows:
        for finding in _load_json(row.get("reasons"), []):
            if not isinstance(finding, dict):
                continue
            rule = str(finding.get("rule") or "")
            if rule == "cross_signal":
                continue
            dimension = _dimension_for_rule(rule)
            if dimension:
                counts[dimension] += 1
    if not counts:
        return None
    maximum = max(counts.values())
    chart = pygal.HorizontalBar(
        style=_style(DIMENSION_COLORS),
        height=300,
        width=560,
        **HORIZONTAL_CHART_MARGIN,
        show_legend=False,
        print_values=True,
        range=(0, maximum + 1),
    )
    chart.x_labels = [INDICATOR_DIMENSIONS[key]["label"] for key in DIMENSION_ORDER]
    chart.add("命中规则数", [counts.get(key, 0) for key in DIMENSION_ORDER])
    return ChartCard(
        title="今日异常维度分布",
        hint="按命中规则条数统计，交叉信号不重复计数",
        svg=_render(chart),
    )


def build_temperature_overview_chart(conn, report_date: date) -> ChartCard | None:
    start = datetime.combine(report_date, time.min)
    end = start + timedelta(days=1)
    rows = db.fetch_all(
        conn,
        "SELECT HOUR(recorded_at) AS hour_no, AVG(temperature_c) AS avg_temp, "
        "MAX(temperature_c) AS max_temp FROM iot_readings "
        "WHERE recorded_at >= %s AND recorded_at < %s "
        "GROUP BY HOUR(recorded_at) ORDER BY hour_no",
        (start, end),
    )
    if not rows:
        return None
    by_hour = {
        _as_int(row.get("hour_no")): (
            _as_float(row.get("avg_temp")),
            _as_float(row.get("max_temp")),
        )
        for row in rows
    }
    average = [round(by_hour[hour][0], 1) if hour in by_hour else None for hour in range(24)]
    maximum = [round(by_hour[hour][1], 1) if hour in by_hour else None for hour in range(24)]
    peak = max((value for value in maximum if value is not None), default=0.0)
    chart = pygal.Line(
        style=_style(TEMPERATURE_COLORS),
        height=320,
        width=560,
        legend_at_bottom=True,
        show_y_guides=True,
        range=(0, max(14.0, peak + 2.0)),
        margin=10,
    )
    chart.x_labels = [f"{hour:02d}:00" if hour % 3 == 0 else "" for hour in range(24)]
    chart.add("平均温度", average, stroke_style={"width": 2.0})
    chart.add("最高温度", maximum, stroke_style={"width": 2.4})
    chart.add("8°C 冷藏上限", [8.0] * 24, stroke_style={"width": 1.2, "dasharray": "4,4"})
    return ChartCard(
        title="今日冷链温度监控",
        hint=f"全部门店逐小时平均/最高温度 · 当日峰值 {peak:.1f}°C",
        svg=_render(chart),
    )


def dashboard_charts(conn, report_date: date, counts: dict[str, Any]) -> list[ChartCard]:
    cards = [
        build_risk_level_chart(counts),
        build_risk_trend_chart(conn, report_date),
        build_dimension_chart(conn, report_date),
        build_temperature_overview_chart(conn, report_date),
    ]
    return [card for card in cards if card is not None]


def build_temperature_detail_chart(readings: list[Any], report_date: date) -> ChartCard | None:
    ordered = sorted(
        (
            reading
            for reading in readings
            if isinstance(getattr(reading, "recorded_at", None), datetime)
            and reading.recorded_at.date() == report_date
        ),
        key=lambda reading: reading.recorded_at,
    )
    if not ordered:
        return None
    values = [
        None
        if str(getattr(reading, "status", "online")) == "offline"
        else round(_as_float(getattr(reading, "temperature_c", None)), 1)
        for reading in ordered
    ]
    if not any(value is not None for value in values):
        return None
    peak = max(value for value in values if value is not None)
    labels = [
        reading.recorded_at.strftime("%H:%M")
        if index == 0 or reading.recorded_at.minute == 0
        else ""
        for index, reading in enumerate(ordered)
    ]
    chart = pygal.Line(
        style=_style(TEMPERATURE_COLORS),
        height=320,
        width=560,
        legend_at_bottom=True,
        show_y_guides=True,
        show_dots=False,
        range=(0, max(14.0, peak + 2.0)),
        margin=10,
    )
    chart.x_labels = labels
    chart.add("传感器温度", values, stroke_style={"width": 2.0})
    chart.add("8°C 冷藏上限", [8.0] * len(values), stroke_style={"width": 1.2, "dasharray": "4,4"})
    chart.add("12°C 高风险线", [12.0] * len(values), stroke_style={"width": 1.2, "dasharray": "2,4"})
    return ChartCard(
        title="当日传感器温度曲线",
        hint=f"逐点读数 · 当日峰值 {peak:.1f}°C · 8°C 上限 / 12°C 高风险线",
        svg=_render(chart),
    )

def build_expiry_chart(batches: list[Any], report_date: date) -> ChartCard | None:
    reference = datetime.combine(report_date, time(9, 0))
    available = [
        batch
        for batch in batches
        if str(getattr(batch, "status", "")) == "in_stock"
        and _as_float(getattr(batch, "stock_qty", 0)) > 0
    ]
    if not available:
        return None
    available.sort(key=lambda batch: batch.expiry_at)
    selected = available[:8]
    labels = [_compact_batch_label(batch) for batch in selected]
    remaining = [
        round((batch.expiry_at - reference).total_seconds() / 3600.0, 1)
        for batch in selected
    ]
    chart = pygal.HorizontalBar(
        style=_style(EXPIRY_COLORS),
        height=300,
        width=560,
        **HORIZONTAL_CHART_MARGIN,
        show_legend=False,
        print_values=True,
    )
    chart.x_labels = labels
    chart.add("剩余效期（小时）", remaining)
    return ChartCard(
        title="批次剩余效期",
        hint="按最早到期排序，最多展示 8 个批次；负值表示已过期",
        svg=_render(chart),
    )


def build_check_chart(conn, store_id: int, report_date: date) -> ChartCard | None:
    start = report_date - timedelta(days=6)
    rows = db.fetch_all(
        conn,
        "SELECT check_date, "
        "SUM(CASE WHEN completed THEN 1 ELSE 0 END) AS completed_count, "
        "SUM(CASE WHEN completed THEN 0 ELSE 1 END) AS missing_count "
        "FROM store_checks WHERE store_id = %s AND check_date >= %s AND check_date <= %s "
        "GROUP BY check_date",
        (store_id, start, report_date),
    )
    if not rows:
        return None
    by_date = {
        day: (_as_int(row.get("completed_count")), _as_int(row.get("missing_count")))
        for row in rows
        if (day := _as_date(row.get("check_date"))) is not None
    }
    dates = [start + timedelta(days=offset) for offset in range(7)]
    chart = pygal.StackedBar(
        style=_style(CHECK_COLORS),
        height=300,
        width=560,
        legend_at_bottom=True,
        print_values=True,
        margin=10,
    )
    chart.x_labels = [day.strftime("%m-%d") for day in dates]
    chart.add("已完成", [by_date.get(day, (0, 0))[0] for day in dates])
    chart.add("未完成", [by_date.get(day, (0, 0))[1] for day in dates])
    return ChartCard(
        title="近 7 日点检完成情况",
        hint="按门店点检项统计已完成和未完成数量",
        svg=_render(chart),
    )


def risk_detail_charts(conn, store_id: int, report_date: date, data: dict[str, list[Any]]) -> list[ChartCard]:
    cards = [
        build_temperature_detail_chart(data.get("readings") or [], report_date),
        build_expiry_chart(data.get("batches") or [], report_date),
        build_check_chart(conn, store_id, report_date),
    ]
    return [card for card in cards if card is not None]
