from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from .rules import HANDLING_LABELS, RISK_LABELS, Report, StoreRisk

if TYPE_CHECKING:
    from .agent import PushInsight


def _clean(value: object) -> str:
    return str(value or "").replace("\n", " ").strip()


def format_report_date(report_date: date) -> str:
    return f"{report_date.month}月{report_date.day}日"


def _mention(store: StoreRisk, fallback_open_id: str = "") -> str:
    parts: list[str] = []
    for name, open_id in (
        (store.manager_name or "区域经理", store.manager_open_id),
        (store.supervisor_name or "店长", store.supervisor_open_id),
    ):
        if open_id:
            parts.append(f"<at id={_clean(open_id)}></at>")
        elif fallback_open_id:
            mention = f"<at id={_clean(fallback_open_id)}></at>"
            if mention not in parts:
                parts.append(mention)
        elif name:
            mention = f"{_clean(name)}（未绑定 Open ID）"
            if mention not in parts:
                parts.append(mention)
    return " ".join(parts)


def _summary_text(report: Report) -> str:
    counts = report.counts
    severe = counts.get("severe", 0)
    high = counts.get("high", 0)
    medium = counts.get("medium", 0)
    low = counts.get("low", 0)
    normal = counts.get("normal", 0)
    if severe or high:
        return (
            f"今日扫描 **{report.total_stores}** 家门店："
            f"严重风险 **{severe}** 家，高风险 **{high}** 家，中风险 **{medium}** 家，"
            f"低风险 **{low}** 家，正常 {normal} 家。"
        )
    if medium:
        return (
            f"今日扫描 **{report.total_stores}** 家门店：中风险 **{medium}** 家，"
            f"低风险 **{low}** 家，正常 {normal} 家；未发现高风险门店。"
        )
    if low:
        return (
            f"今日扫描 **{report.total_stores}** 家门店：低风险 **{low}** 家，"
            f"正常 {normal} 家；未发现中风险及以上门店。"
        )
    return f"今日扫描 **{report.total_stores}** 家门店：全部正常。"


def _store_markdown(
    index: int,
    store: StoreRisk,
    fallback_open_id: str = "",
    show_index: bool = True,
) -> str:
    label = RISK_LABELS.get(store.level, store.level)
    prefix = f"{index}. " if show_index else ""
    lines = [f"**{prefix}{_clean(store.store_name)}（{label} · {store.score} 分）**"]
    if store.region:
        lines.append(f"区域：{_clean(store.region)}")
    if store.findings:
        lines.append("证据：")
        for finding in store.findings:
            lines.append(f"- {_clean(finding.detail)}")
    if store.suggestions:
        lines.append("建议：")
        for suggestion in store.suggestions:
            lines.append(f"- {_clean(suggestion)}")
    mention = _mention(store, fallback_open_id)
    if mention:
        lines.append(f"负责人：{mention}")
    return "\n".join(lines)


def build_card(report: Report, fallback_open_id: str = "") -> dict:
    counts = report.counts
    if counts.get("severe", 0):
        template = "red"
    elif counts.get("high", 0):
        template = "orange"
    elif counts.get("medium", 0):
        template = "yellow"
    else:
        template = "green"

    title = f"奶茶门店食安风险雷达 · {format_report_date(report.report_date)}"
    elements: list[dict] = [{"tag": "div", "text": {"tag": "lark_md", "content": _summary_text(report)}}]
    risks = [risk for risk in report.top_risks if risk.level != "normal"]
    if risks:
        elements.append({"tag": "hr"})
        for index, store in enumerate(risks, start=1):
            elements.append(
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": _store_markdown(
                            index,
                            store,
                            fallback_open_id,
                            show_index=len(risks) > 1,
                        ),
                    },
                }
            )
            if index != len(risks):
                elements.append({"tag": "hr"})
    else:
        elements.append(
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": "今日未发现低风险及以上门店，建议保持现有温控、效期和点检节奏。",
                },
            }
        )

    return {
        "config": {"wide_screen_mode": True},
        "header": {"template": template, "title": {"tag": "plain_text", "content": title}},
        "elements": elements,
    }


def build_text(report: Report, fallback_open_id: str = "") -> str:
    lines = [
        f"奶茶门店食安风险雷达 · {format_report_date(report.report_date)}",
        _summary_text(report).replace("**", ""),
        "",
    ]
    risks = [risk for risk in report.top_risks if risk.level != "normal"]
    if not risks:
        lines.append("今日未发现低风险及以上门店。")
    for index, store in enumerate(risks, start=1):
        label = RISK_LABELS.get(store.level, store.level)
        lines.append(f"{_list_prefix(index, len(risks))}{store.store_name}（{label} · {store.score} 分）")
        for finding in store.findings:
            lines.append(f"   - {finding.detail}")
        for suggestion in store.suggestions:
            lines.append(f"   建议：{suggestion}")
        mention = _mention(store, fallback_open_id)
        if mention:
            lines.append(f"   负责人：{mention}")
        lines.append("")
    return "\n".join(lines)


def _todo_template(risks: list[StoreRisk]) -> str:
    levels = {risk.level for risk in risks}
    if "severe" in levels:
        return "red"
    if "high" in levels:
        return "orange"
    if "medium" in levels:
        return "yellow"
    if "low" in levels:
        return "blue"
    return "green"


def _daily_summary_text(risks: list[StoreRisk]) -> str:
    counts = {"severe": 0, "high": 0, "medium": 0, "low": 0, "normal": 0}
    for risk in risks:
        counts[risk.level] = counts.get(risk.level, 0) + 1
    attention = counts["severe"] + counts["high"] + counts["medium"]
    if not attention:
        if counts["low"]:
            return (
                f"本市 **{len(risks)}** 家门店：低风险 **{counts['low']}** 家，"
                f"正常 **{counts['normal']}** 家。"
            )
        return f"本市 **{len(risks)}** 家门店均正常。"
    level_text = "、".join(
        f"{RISK_LABELS[level]} **{counts[level]}** 家"
        for level in ("severe", "high", "medium")
        if counts[level]
    )
    summary = (
        f"本市 **{len(risks)}** 家门店：需关注 **{attention}** 家"
        f"（{level_text}），低风险 **{counts['low']}** 家，正常 **{counts['normal']}** 家。"
    )
    handling_counts = {"closed": 0, "processing": 0, "open": 0}
    for risk in risks:
        if risk.level in {"normal", "low"}:
            continue
        if risk.handling_status in {"resolved", "verified"}:
            handling_counts["closed"] += 1
        elif risk.handling_status == "processing":
            handling_counts["processing"] += 1
        else:
            handling_counts["open"] += 1
    handling_parts = []
    if handling_counts["closed"]:
        handling_parts.append(f"已闭环 {handling_counts['closed']} 家")
    if handling_counts["processing"]:
        handling_parts.append(f"处理中 {handling_counts['processing']} 家")
    if handling_counts["open"]:
        handling_parts.append(f"未处理/未登记 {handling_counts['open']} 家")
    if handling_parts:
        summary += f" 昨日处理：{'、'.join(handling_parts)}。"
    return summary


def _shorten(value: object, limit: int = 80) -> str:
    text = _clean(value)
    return text if len(text) <= limit else f"{text[:limit]}…"


def _list_prefix(index: int, total: int) -> str:
    return f"{index}. " if total > 1 else ""


def _handling_text(store: StoreRisk) -> str:
    label = HANDLING_LABELS.get(store.handling_status, store.handling_status or "未登记")
    parts = [label]
    if store.handler_name:
        parts.append(_clean(store.handler_name))
    if store.handled_at:
        parts.append(f"{store.handled_at:%H:%M}")
    if store.handling_note:
        parts.append(_shorten(store.handling_note, 90))
    return "处理：" + " · ".join(parts)


def _compact_attention_markdown(
    index: int,
    store: StoreRisk,
    advice: list[str],
    show_advice: bool = True,
    show_index: bool = True,
) -> str:
    label = RISK_LABELS.get(store.level, store.level)
    prefix = f"{index}. " if show_index else ""
    lines = [f"**{prefix}{_clean(store.store_name)}（{label} · {store.score} 分）**"]
    if store.findings:
        details = "；".join(_shorten(finding.detail) for finding in store.findings[:2])
        if len(store.findings) > 2:
            details += f"；另有 {len(store.findings) - 2} 条"
        lines.append(f"异常：{details}")
    lines.append(_handling_text(store))
    if show_advice and advice:
        if len(advice) == 1:
            suggestions = _shorten(advice[0])
        else:
            suggestions = "；".join(
                f"{advice_index}. {_shorten(suggestion)}"
                for advice_index, suggestion in enumerate(advice[:2], start=1)
            )
        if len(advice) > 2:
            suggestions += f"；另有 {len(advice) - 2} 条"
        lines.append(f"建议：{suggestions}")
    return "\n".join(lines)


def _normal_store_lines(stores: list[StoreRisk], per_line: int = 3) -> list[str]:
    items = [
        f"{_clean(store.store_name)}（{_clean(store.store_code)} · 正常 · 风险 {store.score} 分）"
        for store in stores
    ]
    return ["、".join(items[start : start + per_line]) for start in range(0, len(items), per_line)]


def _at_mention(open_id: str, for_text: bool = False) -> str:
    open_id = _clean(open_id)
    if for_text:
        return f'<at user_id="{open_id}"></at>'
    return f"<at id={open_id}></at>"


def _region_manager_mention(
    store: StoreRisk,
    fallback_open_id: str = "",
    fallback_name: str = "",
    for_text: bool = False,
    fallback_open_ids: list[str] | None = None,
    fallback_names: list[str] | None = None,
) -> str:
    open_ids: list[str] = []
    for open_id in fallback_open_ids or []:
        cleaned = _clean(open_id)
        if cleaned and cleaned not in open_ids:
            open_ids.append(cleaned)
    if not open_ids and fallback_open_id:
        open_ids.append(_clean(fallback_open_id))
    if not open_ids and store.manager_open_id:
        open_ids.append(_clean(store.manager_open_id))

    parts = [_at_mention(open_id, for_text) for open_id in open_ids if open_id]
    names: list[str] = []
    for name in fallback_names or []:
        cleaned = _clean(name)
        if cleaned and cleaned not in names:
            names.append(cleaned)
    if not fallback_open_ids and not fallback_open_id and not store.manager_open_id:
        name = _clean(fallback_name or store.manager_name)
        if name and name not in names:
            names.append(name)
    parts.extend(f"{name}（未绑定 Open ID）" for name in names)
    return " ".join(parts) if parts else "未绑定区域经理"


def _todo_store_markdown(
    index: int,
    store: StoreRisk,
    fallback_open_id: str = "",
    fallback_name: str = "",
    show_manager: bool = True,
    advice: list[str] | None = None,
    fallback_open_ids: list[str] | None = None,
    fallback_names: list[str] | None = None,
    show_index: bool = True,
) -> str:
    label = RISK_LABELS.get(store.level, store.level)
    prefix = f"{index}. " if show_index else ""
    lines = [
        f"**{prefix}{_clean(store.store_name)}（{_clean(store.store_code)} · {label} · {store.score} 分）**",
    ]
    if store.region:
        lines.append(f"区：{_clean(store.region)}")
    if store.findings:
        lines.append("异常数据：")
        for finding in store.findings:
            lines.append(f"- {_clean(finding.detail)}")
    else:
        lines.append("状态：正常，温控、批次效期、门店点检和售后投诉均未发现异常。")
    effective_advice = store.suggestions if advice is None else advice
    if effective_advice:
        lines.append("**建议：**")
        for advice_index, suggestion in enumerate(effective_advice, start=1):
            advice_prefix = f"{advice_index}. " if len(effective_advice) > 1 else ""
            lines.append(f"{advice_prefix}{_clean(suggestion)}")
    if show_manager:
        mention = _region_manager_mention(
            store,
            fallback_open_id,
            fallback_name,
            fallback_open_ids=fallback_open_ids,
            fallback_names=fallback_names,
        )
        if mention:
            lines.append(f"区域经理：{mention}")
    return "\n".join(lines)


def build_todo_card(
    display_name: str,
    risks: list[StoreRisk],
    report_date: date,
    generated_at: datetime,
    fallback_open_id: str = "",
    kind: str = "daily",
    region: str = "",
    insight: PushInsight | None = None,
    fallback_open_ids: list[str] | None = None,
    fallback_names: list[str] | None = None,
) -> dict:
    if not risks:
        raise ValueError("风险卡片至少需要一家门店")
    heading = display_name or region
    title_prefix = (
        "食安紧急告警"
        if kind == "realtime"
        else ("静默时段异常汇总" if kind == "quiet" else "昨日城市食安日报")
    )
    title = f"{title_prefix} · {_clean(heading)} · {format_report_date(report_date)}"
    if kind == "realtime":
        summary = (
            f"**{_clean(risks[0].store_name)}** 触发"
            f"{RISK_LABELS.get(risks[0].level, risks[0].level)}风险，请立即处理。"
        )
    elif kind == "quiet":
        summary = f"**静默时段共 {len(risks)} 家门店触发异常**，请在营业前完成核查与处置。"
    else:
        summary = _daily_summary_text(risks)
    if insight and insight.region_summary:
        summary += f"\n{_shorten(insight.region_summary, 160)}"
    if insight and insight.complaint_count > 0 and insight.complaint_summary:
        summary += f"\n**投诉总结：** {_shorten(insight.complaint_summary, 180)}"
    manager_mention = _region_manager_mention(
        risks[0],
        fallback_open_id,
        display_name,
        fallback_open_ids=fallback_open_ids,
        fallback_names=fallback_names,
    )
    if manager_mention:
        summary += f"\n区域经理：{manager_mention}"

    elements: list[dict] = [{"tag": "div", "text": {"tag": "lark_md", "content": summary}}]
    if kind == "daily":
        attention = [risk for risk in risks if risk.level not in {"normal", "low"}]
        low_risk = [risk for risk in risks if risk.level == "low"]
        normal = [risk for risk in risks if risk.level == "normal"]
        if attention:
            elements.extend(
                [
                    {"tag": "hr"},
                    {
                        "tag": "div",
                        "text": {"tag": "lark_md", "content": f"**需关注门店（{len(attention)} 家）**"},
                    },
                ]
            )
            for index, risk in enumerate(attention, start=1):
                elements.append(
                    {
                        "tag": "div",
                        "text": {
                            "tag": "lark_md",
                            "content": _compact_attention_markdown(
                                index,
                                risk,
                                [],
                                show_advice=False,
                                show_index=len(attention) > 1,
                            ),
                        },
                    }
                )
        if low_risk:
            elements.extend(
                [
                    {"tag": "hr"},
                    {
                        "tag": "div",
                        "text": {
                            "tag": "lark_md",
                            "content": f"**低风险门店（{len(low_risk)} 家）**",
                        },
                    },
                ]
            )
            for index, risk in enumerate(low_risk, start=1):
                elements.append(
                    {
                        "tag": "div",
                        "text": {
                            "tag": "lark_md",
                            "content": _compact_attention_markdown(
                                index,
                                risk,
                                [],
                                show_advice=False,
                                show_index=len(low_risk) > 1,
                            ),
                        },
                    }
                )
        if normal:
            elements.extend(
                [
                    {"tag": "hr"},
                    {
                        "tag": "div",
                        "text": {
                            "tag": "lark_md",
                            "content": f"**正常门店（{len(normal)} 家）**\n" + "\n".join(_normal_store_lines(normal)),
                        },
                    },
                ]
            )
        template = "green" if not attention and not low_risk else "blue"
    else:
        elements.append({"tag": "hr"})
        for index, risk in enumerate(risks, start=1):
            advice = (insight.advice_by_store.get(risk.store_id) if insight else None) or risk.suggestions
            elements.append(
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": _todo_store_markdown(
                            index,
                            risk,
                            fallback_open_id,
                            display_name,
                            show_manager=False,
                            advice=advice,
                            fallback_open_ids=fallback_open_ids,
                            fallback_names=fallback_names,
                            show_index=len(risks) > 1,
                        ),
                    },
                }
            )
            if index != len(risks):
                elements.append({"tag": "hr"})
        template = _todo_template(risks)
    return {
        "config": {"wide_screen_mode": True},
        "header": {"template": template, "title": {"tag": "plain_text", "content": title}},
        "elements": elements,
    }


def build_todo_text(
    display_name: str,
    risks: list[StoreRisk],
    report_date: date,
    generated_at: datetime,
    fallback_open_id: str = "",
    kind: str = "daily",
    region: str = "",
    insight: PushInsight | None = None,
    fallback_open_ids: list[str] | None = None,
    fallback_names: list[str] | None = None,
) -> str:
    heading = display_name or region
    title_prefix = (
        "食安紧急告警"
        if kind == "realtime"
        else ("静默时段异常汇总" if kind == "quiet" else "昨日城市食安日报")
    )
    lines = [f"{title_prefix} · {heading} · {format_report_date(report_date)}", ""]
    if kind == "realtime":
        lines.append(
            f"{risks[0].store_name} 触发{RISK_LABELS.get(risks[0].level, risks[0].level)}风险，请立即处理。"
        )
    elif kind == "quiet":
        lines.append(f"静默时段共 {len(risks)} 家门店触发异常，请在营业前完成核查与处置。")
    else:
        lines.append(_daily_summary_text(risks).replace("**", ""))
    if insight and insight.region_summary:
        lines.append(_shorten(insight.region_summary, 160))
    if insight and insight.complaint_count > 0 and insight.complaint_summary:
        lines.append(f"投诉总结：{_shorten(insight.complaint_summary, 180)}")
    manager_mention = _region_manager_mention(
        risks[0],
        fallback_open_id,
        display_name,
        for_text=True,
        fallback_open_ids=fallback_open_ids,
        fallback_names=fallback_names,
    )
    if manager_mention:
        lines.append(f"区域经理：{manager_mention}")
    lines.append("")

    if kind == "daily":
        attention = [risk for risk in risks if risk.level not in {"normal", "low"}]
        low_risk = [risk for risk in risks if risk.level == "low"]
        normal = [risk for risk in risks if risk.level == "normal"]
        if attention:
            lines.append(f"需关注门店（{len(attention)} 家）：")
            for index, risk in enumerate(attention, start=1):
                label = RISK_LABELS.get(risk.level, risk.level)
                lines.append(
                    f"{_list_prefix(index, len(attention))}{risk.store_name}"
                    f"（{risk.store_code} · {label} · {risk.score} 分）"
                )
                if risk.findings:
                    details = "；".join(_shorten(finding.detail) for finding in risk.findings[:2])
                    if len(risk.findings) > 2:
                        details += f"；另有 {len(risk.findings) - 2} 条"
                    lines.append(f"   异常：{details}")
                lines.append(f"   {_handling_text(risk)}")
        if low_risk:
            lines.append("")
            lines.append(f"低风险门店（{len(low_risk)} 家）：")
            for index, risk in enumerate(low_risk, start=1):
                label = RISK_LABELS.get(risk.level, risk.level)
                lines.append(
                    f"{_list_prefix(index, len(low_risk))}{risk.store_name}"
                    f"（{risk.store_code} · {label} · {risk.score} 分）"
                )
                if risk.findings:
                    details = "；".join(_shorten(finding.detail) for finding in risk.findings[:2])
                    lines.append(f"   异常：{details}")
                lines.append(f"   {_handling_text(risk)}")
        if normal:
            lines.append("")
            lines.append(f"正常门店（{len(normal)} 家）：")
            lines.extend(_normal_store_lines(normal))
        return "\n".join(lines)

    for index, risk in enumerate(risks, start=1):
        label = RISK_LABELS.get(risk.level, risk.level)
        lines.append(
            f"{_list_prefix(index, len(risks))}{risk.store_name}"
            f"（{risk.store_code} · {label} · {risk.score} 分）"
        )
        if risk.findings:
            for finding in risk.findings:
                lines.append(f"   异常：{finding.detail}")
        else:
            lines.append("   状态：正常，未发现温控、效期、点检或食安投诉异常。")
        advice = (insight.advice_by_store.get(risk.store_id) if insight else None) or risk.suggestions
        for advice_index, suggestion in enumerate(advice, start=1):
            advice_label = f"建议 {advice_index}" if len(advice) > 1 else "建议"
            lines.append(f"   {advice_label}：{suggestion}")
        lines.append("")
    return "\n".join(lines)


def build_realtime_card(
    display_name: str,
    risk: StoreRisk,
    generated_at: datetime,
    fallback_open_id: str = "",
    region: str = "",
    insight: PushInsight | None = None,
    fallback_open_ids: list[str] | None = None,
    fallback_names: list[str] | None = None,
) -> dict:
    return build_todo_card(
        display_name,
        [risk],
        risk.report_date,
        generated_at,
        fallback_open_id,
        kind="realtime",
        region=region,
        insight=insight,
        fallback_open_ids=fallback_open_ids,
        fallback_names=fallback_names,
    )


def build_realtime_text(
    display_name: str,
    risk: StoreRisk,
    generated_at: datetime,
    fallback_open_id: str = "",
    region: str = "",
    insight: PushInsight | None = None,
    fallback_open_ids: list[str] | None = None,
    fallback_names: list[str] | None = None,
) -> str:
    return build_todo_text(
        display_name,
        [risk],
        risk.report_date,
        generated_at,
        fallback_open_id,
        kind="realtime",
        region=region,
        insight=insight,
        fallback_open_ids=fallback_open_ids,
        fallback_names=fallback_names,
    )


def build_quiet_card(
    display_name: str,
    risks: list[StoreRisk],
    report_date: date,
    generated_at: datetime,
    fallback_open_id: str = "",
    region: str = "",
    insight: PushInsight | None = None,
    fallback_open_ids: list[str] | None = None,
    fallback_names: list[str] | None = None,
) -> dict:
    return build_todo_card(
        display_name,
        risks,
        report_date,
        generated_at,
        fallback_open_id,
        kind="quiet",
        region=region,
        insight=insight,
        fallback_open_ids=fallback_open_ids,
        fallback_names=fallback_names,
    )


def build_quiet_text(
    display_name: str,
    risks: list[StoreRisk],
    report_date: date,
    generated_at: datetime,
    fallback_open_id: str = "",
    region: str = "",
    insight: PushInsight | None = None,
    fallback_open_ids: list[str] | None = None,
    fallback_names: list[str] | None = None,
) -> str:
    return build_todo_text(
        display_name,
        risks,
        report_date,
        generated_at,
        fallback_open_id,
        kind="quiet",
        region=region,
        insight=insight,
        fallback_open_ids=fallback_open_ids,
        fallback_names=fallback_names,
    )
