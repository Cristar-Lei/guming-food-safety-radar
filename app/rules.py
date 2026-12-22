from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any, Iterable


RISK_LEVELS = {"normal": 0, "low": 1, "medium": 2, "high": 3, "severe": 4}
RISK_LEVEL_ORDER = ("severe", "high", "medium", "low")
RISK_LABELS = {
    "normal": "正常",
    "low": "低风险",
    "medium": "中风险",
    "high": "高风险",
    "severe": "严重风险",
}
SCORE_THRESHOLDS = (
    ("severe", 90),
    ("high", 70),
    ("medium", 40),
    ("low", 20),
    ("normal", 0),
)
INDICATOR_DIMENSIONS = {
    "temperature": {"label": "温控与冷链", "weight": 0.30},
    "expiry": {"label": "效期与库存", "weight": 0.25},
    "check": {"label": "点检与操作", "weight": 0.15},
    "complaint": {"label": "投诉与食安事件", "weight": 0.20},
    "data_quality": {"label": "数据质量与设备在线", "weight": 0.10},
}
RULE_SCORES = {
    "temperature_high": ("temperature", 100),
    "temperature_medium": ("temperature", 60),
    "temperature_low": ("temperature", 25),
    "expiry_high": ("expiry", 100),
    "expiry_medium": ("expiry", 60),
    "expiry_low": ("expiry", 30),
    "check_high": ("check", 100),
    "check_medium": ("check", 60),
    "check_missing": ("check", 60),
    "check_incomplete": ("check", 60),
    "check_low": ("check", 25),
    "complaint_high": ("complaint", 100),
    "complaint_medium": ("complaint", 60),
    "complaint_low": ("complaint", 30),
    "data_high": ("data_quality", 100),
    "data_medium": ("data_quality", 60),
    "data_low": ("data_quality", 25),
}
# 单一维度达到高/中/低档时，避免被加权平均稀释。
SCORE_FLOORS = {100: 70, 60: 40, 30: 20, 25: 20}
ADVICE_BY_LEVEL = {
    "severe": "立即停用并封存相关原料，30 分钟内上报区域经理和食安负责人，安排现场稽核",
    "high": "2 小时内完成现场核查、原料隔离和温度复测，并向区域经理反馈结果",
    "medium": "今日闭店前完成核查整改并复核，反馈处理结果",
    "low": "24 小时内确认偏差原因并保留记录，持续观察是否扩大",
    "normal": "保持现有温控、效期和点检节奏",
}
HANDLING_LABELS = {
    "none": "未登记",
    "pending": "未处理",
    "processing": "处理中",
    "resolved": "已处理",
    "verified": "已复核",
}
COMPLAINT_KEYWORDS = ("变质", "发酸", "异物", "拉肚子", "腹泻", "酸味", "异味", "呕吐", "腹痛", "头发", "塑料")
SEVERE_COMPLAINT_KEYWORDS = ("拉肚子", "腹泻", "呕吐", "腹痛", "肚子疼", "食物中毒", "住院")


@dataclass(frozen=True)
class Reading:
    recorded_at: datetime
    temperature_c: float
    status: str = "online"


@dataclass(frozen=True)
class Batch:
    batch_id: str
    sku: str
    product_name: str
    expiry_at: datetime
    stock_qty: float
    unit: str = "箱"
    status: str = "in_stock"


@dataclass(frozen=True)
class Check:
    check_date: date
    check_item: str
    completed: bool


@dataclass(frozen=True)
class Complaint:
    complaint_date: date
    complaint_type: str
    count: int = 1
    refund_amount: float = 0.0
    summary: str = ""


@dataclass(frozen=True)
class Finding:
    rule: str
    level: str
    title: str
    detail: str
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ContinuousWindow:
    duration_minutes: float = 0.0
    start: datetime | None = None
    end: datetime | None = None
    max_temperature: float | None = None
    count: int = 0


@dataclass
class StoreRisk:
    store_id: int
    store_name: str
    report_date: date
    score: int
    level: str
    findings: list[Finding]
    suggestions: list[str]
    store_code: str = ""
    region: str = ""
    manager_name: str = ""
    manager_open_id: str = ""
    supervisor_name: str = ""
    supervisor_open_id: str = ""
    handling_status: str = "none"
    handling_note: str = ""
    handler_name: str = ""
    handled_at: datetime | None = None


@dataclass
class Report:
    report_date: date
    total_stores: int
    counts: dict[str, int]
    top_risks: list[StoreRisk]
    generated_at: datetime


def level_for_score(score: int) -> str:
    for level, threshold in SCORE_THRESHOLDS:
        if score >= threshold:
            return level
    return "normal"


def score_findings(findings: list[Finding]) -> tuple[int, str]:
    """按维度权重、单维下限和多指标加成计算 0–100 分。"""
    dimensions: dict[str, int] = {}
    for finding in findings:
        config = RULE_SCORES.get(finding.rule)
        if config is None:
            continue
        dimension, dimension_score = config
        dimensions[dimension] = max(dimensions.get(dimension, 0), dimension_score)
        finding.evidence["scoring"] = {
            "dimension": dimension,
            "dimension_label": INDICATOR_DIMENSIONS[dimension]["label"],
            "dimension_score": dimension_score,
            "weight": INDICATOR_DIMENSIONS[dimension]["weight"],
        }

    weighted = sum(
        dimension_score * INDICATOR_DIMENSIONS[dimension]["weight"]
        for dimension, dimension_score in dimensions.items()
    )
    floor = max((SCORE_FLOORS.get(value, 0) for value in dimensions.values()), default=0)
    corroboration = min(10, max(0, len(dimensions) - 1) * 5)
    base = max(weighted, floor) + corroboration
    cross_signal = any(finding.rule == "cross_signal" for finding in findings)
    if cross_signal:
        score = max(95, int(round(base)))
    else:
        score = min(89, int(round(base)))
    score = max(0, min(100, score))
    return score, level_for_score(score)


def max_continuous_window(
    readings: Iterable[Reading],
    threshold: float,
    max_gap_minutes: int = 12,
) -> ContinuousWindow:
    ordered = sorted(
        [reading for reading in readings if reading.status != "offline"],
        key=lambda reading: reading.recorded_at,
    )
    best = ContinuousWindow()
    start: datetime | None = None
    end: datetime | None = None
    max_temp: float | None = None
    count = 0

    def finish() -> None:
        nonlocal best, start, end, max_temp, count
        if start is not None and end is not None:
            duration = (end - start).total_seconds() / 60.0
            if duration > best.duration_minutes or (duration == best.duration_minutes and count > best.count):
                best = ContinuousWindow(duration, start, end, max_temp, count)
        start = None
        end = None
        max_temp = None
        count = 0

    previous: datetime | None = None
    for reading in ordered:
        if reading.temperature_c <= threshold:
            finish()
            previous = None
            continue
        if start is None:
            start = reading.recorded_at
            max_temp = reading.temperature_c
            count = 1
        else:
            if previous is not None and (reading.recorded_at - previous).total_seconds() > max_gap_minutes * 60:
                finish()
                start = reading.recorded_at
                max_temp = reading.temperature_c
                count = 1
            else:
                max_temp = max(float(max_temp or reading.temperature_c), reading.temperature_c)
                count += 1
        end = reading.recorded_at
        previous = reading.recorded_at
    finish()
    return best


def classify_temperature(readings: Iterable[Reading]) -> Finding | None:
    readings = list(readings)
    extreme = max_continuous_window(readings, 12.0)
    if extreme.count and (extreme.duration_minutes >= 10 or float(extreme.max_temperature or 0) >= 15):
        return Finding(
            rule="temperature_high",
            level="high",
            title="冰箱温度进入高风险区间",
            detail=(
                f"冰箱温度 {extreme.start:%H:%M}–{extreme.end:%H:%M} 达到 "
                f"{extreme.duration_minutes:.0f} 分钟，最高 {extreme.max_temperature:.1f}°C"
            ),
            evidence={
                "threshold_c": 12.0,
                "duration_minutes": round(extreme.duration_minutes, 1),
                "max_temperature_c": round(float(extreme.max_temperature or 0), 1),
                "start": extreme.start.isoformat(sep=" ") if extreme.start else None,
                "end": extreme.end.isoformat(sep=" ") if extreme.end else None,
            },
        )

    high = max_continuous_window(readings, 8.0)
    if high.duration_minutes >= 30:
        return Finding(
            rule="temperature_high",
            level="high",
            title="冰箱温度持续超过 8°C",
            detail=(
                f"冰箱温度 {high.start:%H:%M}–{high.end:%H:%M} 连续 "
                f"{high.duration_minutes:.0f} 分钟超过 8°C，最高 {high.max_temperature:.1f}°C"
            ),
            evidence={
                "threshold_c": 8.0,
                "duration_minutes": round(high.duration_minutes, 1),
                "max_temperature_c": round(float(high.max_temperature or 0), 1),
                "start": high.start.isoformat(sep=" ") if high.start else None,
                "end": high.end.isoformat(sep=" ") if high.end else None,
            },
        )

    if high.duration_minutes >= 10 or extreme.duration_minutes >= 5 or float(extreme.max_temperature or 0) >= 12:
        return Finding(
            rule="temperature_medium",
            level="medium",
            title="冰箱温度短时超出冷藏上限",
            detail=(
                f"冰箱温度 {high.start:%H:%M}–{high.end:%H:%M} 连续 "
                f"{high.duration_minutes:.0f} 分钟超过 8°C，最高 {high.max_temperature:.1f}°C"
            ),
            evidence={
                "threshold_c": 8.0,
                "duration_minutes": round(high.duration_minutes, 1),
                "max_temperature_c": round(float(high.max_temperature or 0), 1),
                "start": high.start.isoformat(sep=" ") if high.start else None,
                "end": high.end.isoformat(sep=" ") if high.end else None,
            },
        )

    medium = max_continuous_window(readings, 6.0)
    if medium.duration_minutes >= 120:
        return Finding(
            rule="temperature_medium",
            level="medium",
            title="冰箱温度持续超过 6°C",
            detail=(
                f"冰箱温度 {medium.start:%H:%M}–{medium.end:%H:%M} 连续 "
                f"{medium.duration_minutes:.0f} 分钟超过 6°C，最高 {medium.max_temperature:.1f}°C"
            ),
            evidence={
                "threshold_c": 6.0,
                "duration_minutes": round(medium.duration_minutes, 1),
                "max_temperature_c": round(float(medium.max_temperature or 0), 1),
                "start": medium.start.isoformat(sep=" ") if medium.start else None,
                "end": medium.end.isoformat(sep=" ") if medium.end else None,
            },
        )

    if high.count or medium.duration_minutes >= 30:
        window = high if high.count else medium
        threshold = 8.0 if high.count else 6.0
        return Finding(
            rule="temperature_low",
            level="low",
            title="冰箱温度短时偏高",
            detail=(
                f"冰箱温度最高 {window.max_temperature:.1f}°C，超过 {threshold:.0f}°C "
                f"持续 {window.duration_minutes:.0f} 分钟，尚未达到中风险阈值"
            ),
            evidence={
                "threshold_c": threshold,
                "duration_minutes": round(window.duration_minutes, 1),
                "max_temperature_c": round(float(window.max_temperature or 0), 1),
                "start": window.start.isoformat(sep=" ") if window.start else None,
                "end": window.end.isoformat(sep=" ") if window.end else None,
            },
        )
    return None


def _remaining_hours(expiry_at: datetime, report_date: date) -> float:
    report_reference = datetime.combine(report_date, time(9, 0))
    return (expiry_at - report_reference).total_seconds() / 3600.0


def classify_expiry(batches: Iterable[Batch], report_date: date) -> Finding | None:
    candidates: list[tuple[float, Batch]] = []
    for batch in batches:
        if batch.status != "in_stock" or batch.stock_qty <= 0:
            continue
        remaining = _remaining_hours(batch.expiry_at, report_date)
        if remaining < 48:
            candidates.append((remaining, batch))
    if not candidates:
        return None

    candidates.sort(key=lambda item: item[0])
    remaining, batch = candidates[0]
    high_count = sum(1 for hours, _ in candidates if hours < 12)
    if remaining <= 0 or remaining < 12:
        level = "high"
    elif remaining < 24:
        level = "medium"
    else:
        level = "low"
    if level == "low" and len(candidates) >= 3:
        level = "medium"
    if remaining <= 0:
        detail = f"批次 {batch.batch_id}（{batch.product_name}）已过期，仍有库存 {batch.stock_qty:g}{batch.unit}"
    else:
        detail = (
            f"批次 {batch.batch_id}（{batch.product_name}）剩余效期 {remaining:.1f} 小时，"
            f"库存 {batch.stock_qty:g}{batch.unit}"
        )
    if high_count > 1:
        detail += f"；同日另有 {high_count - 1} 个临期批次"
    if len(candidates) >= 3:
        detail += f"；共 {len(candidates)} 个批次将在 48 小时内到期"

    return Finding(
        rule=f"expiry_{level}",
        level=level,
        title="批次临期或已过期",
        detail=detail,
        evidence={
            "batch_id": batch.batch_id,
            "product_name": batch.product_name,
            "sku": batch.sku,
            "stock_qty": float(batch.stock_qty),
            "unit": batch.unit,
            "expiry_at": batch.expiry_at.isoformat(sep=" "),
            "remaining_hours": round(remaining, 1),
            "candidate_count": len(candidates),
            "affected_batches": [item.batch_id for _, item in candidates[:5]],
        },
    )


def classify_check(checks: Iterable[Check], report_date: date) -> Finding | None:
    temperature_checks = [
        check
        for check in checks
        if check.check_date == report_date and "温度" in check.check_item
    ]
    if not temperature_checks:
        return Finding(
            rule="check_missing",
            level="medium",
            title="冰箱温度点检缺失",
            detail="昨日未完成冰箱温度点检，无法确认门店温控执行情况",
            evidence={"check_date": report_date.isoformat(), "check_item": "冰箱温度点检", "completed": False},
        )
    if any(not check.completed for check in temperature_checks):
        return Finding(
            rule="check_incomplete",
            level="medium",
            title="冰箱温度点检未完成",
            detail="昨日冰箱温度点检记录为未完成",
            evidence={"check_date": report_date.isoformat(), "check_item": "冰箱温度点检", "completed": False},
        )
    return None


def classify_complaints(complaints: Iterable[Complaint], report_date: date) -> Finding | None:
    relevant = [complaint for complaint in complaints if complaint.complaint_date == report_date and complaint.count > 0]
    if not relevant:
        return None
    keyword_hits = [
        complaint
        for complaint in relevant
        if any(keyword in (complaint.complaint_type + complaint.summary) for keyword in COMPLAINT_KEYWORDS)
    ]
    if keyword_hits:
        types = sorted({complaint.complaint_type for complaint in keyword_hits})
        total = sum(complaint.count for complaint in keyword_hits)
        refund = sum(complaint.refund_amount for complaint in keyword_hits)
        severe_hits = [
            complaint
            for complaint in keyword_hits
            if any(
                keyword in (complaint.complaint_type + complaint.summary)
                for keyword in SEVERE_COMPLAINT_KEYWORDS
            )
        ]
        severe_text = "，含腹泻/呕吐等较重症状" if severe_hits else ""
        return Finding(
            rule="complaint_high",
            level="high",
            title="售后投诉命中食安关键词",
            detail=(
                f"当日售后 {total} 条命中食安关键词：{'、'.join(types)}；"
                f"退款金额 ¥{refund:.2f}{severe_text}"
            ),
            evidence={
                "complaint_count": total,
                "types": types,
                "refund_amount": round(refund, 2),
                "severe_symptom": bool(severe_hits),
                "items": [
                    {
                        "type": complaint.complaint_type,
                        "count": complaint.count,
                        "refund_amount": float(complaint.refund_amount),
                        "summary": complaint.summary,
                    }
                    for complaint in keyword_hits[:5]
                ],
            },
        )

    total = sum(complaint.count for complaint in relevant)
    refund = sum(complaint.refund_amount for complaint in relevant)
    if total < 3 and refund < 50:
        return None
    level = "medium" if total >= 5 or refund >= 100 else "low"
    return Finding(
        rule=f"complaint_{level}",
        level=level,
        title="服务类投诉量偏高",
        detail=f"当日售后 {total} 条非食安关键词投诉，退款金额 ¥{refund:.2f}",
        evidence={
            "complaint_count": total,
            "refund_amount": round(refund, 2),
            "types": sorted({complaint.complaint_type for complaint in relevant}),
        },
    )


def classify_data_quality(readings: Iterable[Reading]) -> Finding | None:
    readings = list(readings)
    if not readings:
        return Finding(
            rule="data_medium",
            level="medium",
            title="缺少温度监测数据",
            detail="当日没有可用的 IoT 温度读数，无法确认冷链温控执行情况",
            evidence={"reading_count": 0, "offline_count": 0, "offline_ratio": 1.0},
        )
    offline = [reading for reading in readings if reading.status == "offline"]
    ratio = len(offline) / len(readings)
    if ratio < 0.1:
        return None
    level = "medium" if ratio >= 0.6 else "low"
    return Finding(
        rule=f"data_{level}",
        level=level,
        title="IoT 温度设备在线率偏低",
        detail=f"当日 {len(readings)} 条温度读数中 {len(offline)} 条离线，离线率 {ratio:.0%}",
        evidence={
            "reading_count": len(readings),
            "offline_count": len(offline),
            "offline_ratio": round(ratio, 3),
        },
    )


def advice_for_level(level: str) -> str:
    return ADVICE_BY_LEVEL.get(level, ADVICE_BY_LEVEL["low"])


def _suggestions_for(findings: list[Finding], level: str) -> list[str]:
    suggestions: list[str] = [advice_for_level(level)]
    rules = {finding.rule for finding in findings}
    if any(rule.startswith("temperature") for rule in rules):
        suggestions.append("检查冰箱/制冷设备，转移原料并复测温度")
    if any(rule.startswith("expiry") for rule in rules):
        suggestions.append("停用临期批次，按先进先出复核库存")
    if any(rule.startswith("check") for rule in rules):
        suggestions.append("补做冰箱温度点检，追查漏检原因")
    if any(rule.startswith("complaint") for rule in rules):
        suggestions.append("联系相关顾客，暂停可疑批次并安排门店稽核")
    if any(rule.startswith("data_") for rule in rules):
        suggestions.append("检查 IoT 温度设备在线状态，补齐缺失时段的温度记录")
    if "cross_signal" in rules:
        suggestions.insert(1, "立即停用相关批次并现场核查冰箱与库存，安排稽核")
    return list(dict.fromkeys(suggestions))


def analyze_store_data(
    store: dict[str, Any],
    readings: Iterable[Reading],
    batches: Iterable[Batch],
    checks: Iterable[Check],
    complaints: Iterable[Complaint],
    report_date: date,
) -> StoreRisk:
    readings = list(readings)
    batches = list(batches)
    checks = list(checks)
    complaints = list(complaints)
    findings: list[Finding] = []
    temperature = classify_temperature(readings)
    expiry = classify_expiry(batches, report_date)
    check = classify_check(checks, report_date)
    complaint = classify_complaints(complaints, report_date)
    data_quality = classify_data_quality(readings)
    findings.extend(item for item in (temperature, expiry, check, complaint, data_quality) if item)

    cross_reasons = [
        item
        for item in (temperature, expiry, complaint)
        if item and item.level in {"high", "medium"}
    ]
    cross_signal = (
        (complaint and complaint.level == "high" and len(cross_reasons) >= 2)
        or (temperature and expiry and temperature.level == "high" and expiry.level == "high")
    )
    if cross_signal:
        related = [item for item in (temperature, expiry, complaint) if item]
        reason_text = " + ".join(item.title for item in related)
        findings.append(
            Finding(
                rule="cross_signal",
                level="severe",
                title="交叉信号：多个高风险维度同时出现",
                detail=f"同时命中：{reason_text}，判定为严重食安风险",
                evidence={
                    "rules": [item.rule for item in related],
                    "temperature": temperature.evidence if temperature else None,
                    "expiry": expiry.evidence if expiry else None,
                    "complaint": complaint.evidence if complaint else None,
                    "scoring": {"kind": "cross_signal", "minimum_score": 95},
                },
            )
        )

    score, level = score_findings(findings)

    return StoreRisk(
        store_id=int(store["id"]),
        store_name=str(store["name"]),
        report_date=report_date,
        score=score,
        level=level,
        findings=findings,
        suggestions=_suggestions_for(findings, level),
        store_code=str(store.get("store_code", "")),
        region=str(store.get("region", "")),
        manager_name=str(store.get("manager_name", "")),
        manager_open_id=str(store.get("manager_open_id", "")),
        supervisor_name=str(store.get("supervisor_name", "")),
        supervisor_open_id=str(store.get("supervisor_open_id", "")),
    )
