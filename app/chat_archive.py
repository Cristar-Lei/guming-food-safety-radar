from __future__ import annotations

import json
import logging
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import agent, db, feishu, recipients, settings
from .config import APP_TIMEZONE


logger = logging.getLogger(__name__)

CATEGORY_ORDER = ("风险告警", "投诉与售后", "处理反馈", "日报与总结", "运营通知", "其他")
CATEGORY_KEYWORDS = {
    "日报与总结": ("日报", "复盘", "总结", "今日扫描", "昨日扫描", "数据汇总"),
    "投诉与售后": ("投诉", "售后", "退款", "顾客反馈", "发酸", "变质", "异味", "异物", "腹泻", "呕吐"),
    "处理反馈": ("已处理", "处理中", "已复核", "已闭环", "闭环", "整改", "已完成", "已恢复", "反馈结果"),
    "风险告警": (
        "风险",
        "异常",
        "告警",
        "温度",
        "冷链",
        "超温",
        "效期",
        "过期",
        "临期",
        "点检",
        "封存",
        "停用",
        "严重",
        "高风险",
    ),
    "运营通知": ("通知", "会议", "培训", "排班", "活动", "上新", "物料", "巡检", "安排", "请知悉"),
}
ARCHIVE_MAX_ATTEMPTS = 3
ARCHIVE_RETRY_COOLDOWN_SECONDS = 600
ARCHIVE_SUMMARY_MAX_MESSAGES = 120
ARCHIVE_SUMMARY_MAX_CHARS = 18000
ARCHIVE_SUMMARY_MESSAGE_CHARS = 1400
ARCHIVE_TEMPLATE_MAX_BYTES = 48 * 1024
ARCHIVE_TEMPLATE_MAX_CHARS = 16000
ARCHIVE_TEMPLATE_PROMPT_CHARS = 16000
ARCHIVE_DOCUMENT_MARKDOWN_MAX_CHARS = 20000
ARCHIVE_SUMMARY_KNOWLEDGE_FILES = (
    "knowledge/food-safety/chat-archive-summary.md",
    "knowledge/food-safety/risk-playbook.md",
    "knowledge/food-safety/complaint-playbook.md",
)

BITABLE_FIELDS = (
    ("归档日期", 1),
    ("分类", 1),
    ("发送人", 1),
    ("发送时间", 1),
    ("消息类型", 1),
    ("消息摘要", 1),
    ("原始内容", 1),
    ("消息ID", 1),
    ("归档文档", 1),
)


class ChatArchiveError(RuntimeError):
    pass


@dataclass(frozen=True)
class ArchivedMessage:
    message_id: str
    sent_at: datetime
    sender_id: str
    sender_name: str
    msg_type: str
    text: str
    category: str


@dataclass(frozen=True)
class ArchiveSummary:
    overview: str
    risk_summary: str
    complaint_summary: str
    handling_summary: str
    daily_summary: str
    operations_summary: str
    key_points: list[str]
    suggestions: list[str]
    document_markdown: str = ""
    source: str = "fallback"
    error: str = ""
    truncated: bool = False


def _clean(value: Any) -> str:
    return str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def _as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def archive_document_title(run_date: Any) -> str:
    """归档文档标题使用不补零的日期，例如 2026-12-6 奶茶雷达归档。"""
    value = _as_date(run_date)
    return f"{value.year}-{value.month}-{value.day} 奶茶雷达归档"


def normalize_folder_token(value: Any) -> str:
    """支持直接填写 fldcn Token，或粘贴飞书云盘文件夹链接。"""
    text = str(value or "").strip()
    if not text:
        return ""
    if "://" not in text:
        return text
    parts = urlsplit(text)
    segments = [segment for segment in parts.path.split("/") if segment]
    for index, segment in enumerate(segments[:-1]):
        if segment in {"folder", "folders"}:
            return segments[index + 1]
    return ""


def template_status(conn) -> dict[str, Any]:
    try:
        name = settings.get_setting(conn, "chat_archive_template_name", "")
        markdown = settings.get_setting(conn, "chat_archive_template_markdown", "")
        uploaded_at = settings.get_setting(conn, "chat_archive_template_uploaded_at", "")
    except Exception:  # noqa: BLE001 - template metadata must not block settings/archive
        return {"name": "", "markdown": "", "preview": "", "chars": 0, "uploaded_at": "", "configured": False}
    preview = markdown[:3000]
    if len(markdown) > len(preview):
        preview += "\n…（预览已截断）"
    return {
        "name": name,
        "markdown": markdown,
        "preview": preview,
        "chars": len(markdown),
        "uploaded_at": uploaded_at,
        "configured": bool(name and markdown),
    }


def save_template(conn, filename: str, data: bytes, now: datetime | None = None) -> int:
    name = Path(str(filename or "")).name.strip()
    if not name.lower().endswith(".md"):
        raise ChatArchiveError("归档示例必须是 .md 文件")
    if not data:
        raise ChatArchiveError("归档示例文件为空")
    if len(data) > ARCHIVE_TEMPLATE_MAX_BYTES:
        raise ChatArchiveError(f"归档示例不能超过 {ARCHIVE_TEMPLATE_MAX_BYTES // 1024} KB")
    try:
        markdown = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ChatArchiveError("归档示例必须是 UTF-8 编码的 Markdown 文件") from exc
    markdown = _clean(markdown)
    if not markdown:
        raise ChatArchiveError("归档示例没有有效内容")
    if len(markdown) > ARCHIVE_TEMPLATE_MAX_CHARS:
        raise ChatArchiveError(f"归档示例不能超过 {ARCHIVE_TEMPLATE_MAX_CHARS} 字")
    settings.set_setting(conn, "chat_archive_template_name", name)
    settings.set_setting(conn, "chat_archive_template_markdown", markdown)
    settings.set_setting(
        conn,
        "chat_archive_template_uploaded_at",
        (now or datetime.now(APP_TIMEZONE)).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds"),
    )
    conn.commit()
    return len(markdown)


def clear_template(conn) -> None:
    settings.set_setting(conn, "chat_archive_template_name", "")
    settings.set_setting(conn, "chat_archive_template_markdown", "")
    settings.set_setting(conn, "chat_archive_template_uploaded_at", "")
    conn.commit()


def _shorten(value: str, limit: int = 160) -> str:
    text = " ".join(_clean(value).split())
    return text if len(text) <= limit else f"{text[:limit]}…"


def _json_loads(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not value:
        return {}
    try:
        return json.loads(str(value))
    except (TypeError, ValueError):
        return {}


def _collect_text(value: Any, output: list[str]) -> None:
    if isinstance(value, str):
        text = value.strip()
        if text:
            output.append(text)
        return
    if isinstance(value, list):
        for item in value:
            _collect_text(item, output)
        return
    if not isinstance(value, dict):
        return
    for key in ("title", "text", "content", "name"):
        item = value.get(key)
        if isinstance(item, str) and item.strip():
            output.append(item.strip())
    for key in ("elements", "children", "items", "text", "content", "fields"):
        item = value.get(key)
        if isinstance(item, (dict, list)):
            _collect_text(item, output)


def message_text(raw: dict[str, Any]) -> str:
    msg_type = str(raw.get("msg_type") or "unknown")
    payload = _json_loads((raw.get("body") or {}).get("content"))
    output: list[str] = []
    _collect_text(payload, output)
    if output:
        unique: list[str] = []
        for text in output:
            if text not in unique:
                unique.append(text)
        return "\n".join(unique)
    placeholders = {
        "image": "[图片]",
        "file": "[文件]",
        "audio": "[语音]",
        "media": "[视频]",
        "sticker": "[表情]",
        "share_chat": "[群名片]",
        "share_user": "[个人名片]",
        "location": "[位置]",
    }
    return placeholders.get(msg_type, f"[{msg_type}]")


def classify_message(text: str) -> str:
    content = _clean(text)
    for category in ("日报与总结", "投诉与售后", "处理反馈", "风险告警", "运营通知"):
        if any(keyword in content for keyword in CATEGORY_KEYWORDS[category]):
            return category
    return "其他"


def _message_datetime(raw: dict[str, Any]) -> datetime | None:
    value = raw.get("create_time") or raw.get("update_time")
    try:
        timestamp = int(str(value))
    except (TypeError, ValueError):
        return None
    if timestamp > 10_000_000_000:
        timestamp /= 1000
    return datetime.fromtimestamp(timestamp, APP_TIMEZONE).replace(tzinfo=None)


def normalize_messages(
    raw_messages: Iterable[dict[str, Any]],
    sender_names: dict[str, str] | None = None,
) -> list[ArchivedMessage]:
    names = sender_names or {}
    messages: list[ArchivedMessage] = []
    seen: set[str] = set()
    for raw in raw_messages:
        if not isinstance(raw, dict) or bool(raw.get("deleted")):
            continue
        message_id = str(raw.get("message_id") or "").strip()
        sent_at = _message_datetime(raw)
        if not message_id or sent_at is None or message_id in seen:
            continue
        seen.add(message_id)
        sender = raw.get("sender") if isinstance(raw.get("sender"), dict) else {}
        sender_id = str(sender.get("id") or "").strip()
        sender_name = names.get(sender_id) or ("机器人" if sender.get("sender_type") == "app" else sender_id or "未知成员")
        text = message_text(raw)
        messages.append(
            ArchivedMessage(
                message_id=message_id,
                sent_at=sent_at,
                sender_id=sender_id,
                sender_name=sender_name,
                msg_type=str(raw.get("msg_type") or "unknown"),
                text=text,
                category=classify_message(text),
            )
        )
    messages.sort(key=lambda item: item.sent_at)
    return messages


def _summary_paragraph(value: Any) -> str:
    text = _clean(value).replace("Codex", "AI").replace("codex", "AI")
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip()
        and "模拟数据" not in line
        and "数据为模拟" not in line
        and "生成时间：" not in line
        and "实时告警已按" not in line
        and "同一异常不会重复推送" not in line
    ]
    return " ".join(" ".join(lines).split())


def _summary_document(value: Any) -> str:
    text = _clean(value).replace("Codex", "AI").replace("codex", "AI")
    lines: list[str] = []
    blocked = ("模拟数据", "数据为模拟", "生成时间：", "实时告警已按", "同一异常不会重复推送")
    for raw in text.splitlines():
        line = raw.rstrip()
        if any(item in line for item in blocked):
            continue
        lines.append(line)
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)[:ARCHIVE_DOCUMENT_MARKDOWN_MAX_CHARS].strip()


def _summary_items(value: Any, limit: int) -> list[str]:
    if isinstance(value, str):
        raw_items = [value]
    elif isinstance(value, list):
        raw_items = value
    else:
        raw_items = []
    items: list[str] = []
    for raw in raw_items:
        item = _summary_paragraph(raw)
        if item and item not in items:
            items.append(item)
        if len(items) >= limit:
            break
    return items


def _summary_excerpt(value: Any, limit: int = 110) -> str:
    return _shorten(_summary_paragraph(value), limit)


def _select_summary_messages(
    messages: list[ArchivedMessage],
    max_messages: int,
    max_chars: int,
) -> tuple[list[tuple[ArchivedMessage, str]], bool]:
    """优先保留风险、投诉、处理、日报和运营消息，并限制任务包体积。"""
    priority = {category: index for index, category in enumerate(CATEGORY_ORDER)}
    ordered = sorted(
        messages,
        key=lambda item: (priority.get(item.category, len(priority)), item.sent_at),
    )
    selected: list[tuple[ArchivedMessage, str]] = []
    used_chars = 0
    clipped = False
    for message in ordered:
        if len(selected) >= max_messages:
            break
        full_text = _clean(message.text)
        excerpt = full_text[:ARCHIVE_SUMMARY_MESSAGE_CHARS]
        if len(full_text) > len(excerpt):
            excerpt = f"{excerpt}…"
            clipped = True
        estimated = len(excerpt) + len(message.sender_name) + 160
        if selected and used_chars + estimated > max_chars:
            continue
        selected.append((message, excerpt))
        used_chars += estimated
    selected.sort(key=lambda pair: pair[0].sent_at)
    return selected, clipped or len(selected) < len(messages)


def build_summary_task(
    messages: list[ArchivedMessage],
    window_start: datetime,
    window_end: datetime,
    max_messages: int = ARCHIVE_SUMMARY_MAX_MESSAGES,
    max_chars: int = ARCHIVE_SUMMARY_MAX_CHARS,
    template_name: str = "",
    template_markdown: str = "",
) -> dict[str, Any]:
    counts = Counter(message.category for message in messages)
    selected, truncated = _select_summary_messages(messages, max_messages, max_chars)
    clean_template = _clean(template_markdown)
    included_template = clean_template[:ARCHIVE_TEMPLATE_PROMPT_CHARS]
    return {
        "schema_version": "guming.chat-archive-task/v1",
        "kind": "chat_archive",
        "window_start": window_start.isoformat(sep=" "),
        "window_end": window_end.isoformat(sep=" "),
        "total_messages": len(messages),
        "included_messages": len(selected),
        "truncated": truncated,
        "counts": {category: counts.get(category, 0) for category in CATEGORY_ORDER},
        "messages": [
            {
                "message_id": message.message_id,
                "sent_at": message.sent_at.isoformat(sep=" "),
                "sender_name": message.sender_name,
                "msg_type": message.msg_type,
                "category": message.category,
                "text": excerpt,
            }
            for message, excerpt in selected
        ],
        "template": {
            "provided": bool(clean_template),
            "name": str(template_name or "").strip(),
            "markdown": included_template,
            "truncated": len(clean_template) > len(included_template),
        },
        "knowledge": {
            "router": "knowledge/registry.yaml",
            "files": list(ARCHIVE_SUMMARY_KNOWLEDGE_FILES),
        },
    }


def _fallback_category_summary(messages: list[ArchivedMessage]) -> str:
    if not messages:
        return "本时段无此类消息。"
    facts = [f"{message.sender_name}：{_summary_excerpt(message.text)}" for message in messages[:3]]
    suffix = f"；另有 {len(messages) - 3} 条同类消息" if len(messages) > 3 else ""
    return "；".join(facts) + suffix + "。"


def fallback_summary(
    messages: list[ArchivedMessage],
    counts: Counter | None = None,
    truncated: bool = False,
    error: str = "",
) -> ArchiveSummary:
    category_counts = counts or Counter(message.category for message in messages)
    if not messages:
        empty = "本时段无此类消息。"
        return ArchiveSummary(
            overview="本时段没有可读取的群消息。",
            risk_summary=empty,
            complaint_summary=empty,
            handling_summary=empty,
            daily_summary=empty,
            operations_summary=empty,
            key_points=["本时段无群消息。"],
            suggestions=[],
            error=error,
            truncated=truncated,
        )

    groups = {
        category: [message for message in messages if message.category == category]
        for category in CATEGORY_ORDER
    }
    count_text = "，".join(
        f"{category} {category_counts.get(category, 0)} 条"
        for category in CATEGORY_ORDER
        if category_counts.get(category, 0)
    )
    overview = f"本时段群聊共 {len(messages)} 条消息"
    overview += f"，其中{count_text}。" if count_text else "。"
    if truncated:
        overview += "消息较多，文档按重点内容归纳，完整逐条记录见多维表格。"

    key_points: list[str] = []
    for category in CATEGORY_ORDER:
        for message in groups[category]:
            key_points.append(
                f"{category}｜{message.sender_name}：{_summary_excerpt(message.text, 90)}"
            )
            if len(key_points) >= 8:
                break
        if len(key_points) >= 8:
            break

    suggestions: list[str] = []
    if groups["风险告警"]:
        suggestions.append("建议优先复核风险告警涉及门店，确认处置动作和闭环状态。")
    if groups["投诉与售后"]:
        suggestions.append("建议复核投诉与售后记录，确认退款、批次和顾客反馈已妥善处理。")
    if groups["处理反馈"]:
        suggestions.append("建议核对处理反馈中的未闭环事项，补充责任人和完成时间。")
    if groups["日报与总结"]:
        suggestions.append("建议结合日报中的重复问题安排下一轮门店巡检。")

    return ArchiveSummary(
        overview=overview,
        risk_summary=_fallback_category_summary(groups["风险告警"]),
        complaint_summary=_fallback_category_summary(groups["投诉与售后"]),
        handling_summary=_fallback_category_summary(groups["处理反馈"]),
        daily_summary=_fallback_category_summary(groups["日报与总结"]),
        operations_summary=_fallback_category_summary(groups["运营通知"]),
        key_points=key_points or ["本时段没有需要特别提示的事项。"],
        suggestions=suggestions[:5],
        error=error,
        truncated=truncated,
    )


def parse_summary(payload: dict[str, Any], fallback: ArchiveSummary) -> ArchiveSummary:
    if not isinstance(payload, dict):
        raise ChatArchiveError("AI 归档总结返回格式不正确")
    required = (
        "overview",
        "risk_summary",
        "complaint_summary",
        "handling_summary",
        "daily_summary",
        "operations_summary",
    )
    if not any(_summary_paragraph(payload.get(key)) for key in required):
        raise ChatArchiveError("AI 归档总结没有返回有效内容")
    key_points = _summary_items(payload.get("key_points"), 8) or fallback.key_points
    raw_suggestions = payload.get("suggestions")
    suggestions = (
        _summary_items(raw_suggestions, 5)
        if isinstance(raw_suggestions, list)
        else fallback.suggestions
    )
    return ArchiveSummary(
        overview=_summary_paragraph(payload.get("overview")) or fallback.overview,
        risk_summary=_summary_paragraph(payload.get("risk_summary")) or fallback.risk_summary,
        complaint_summary=_summary_paragraph(payload.get("complaint_summary"))
        or fallback.complaint_summary,
        handling_summary=_summary_paragraph(payload.get("handling_summary"))
        or fallback.handling_summary,
        daily_summary=_summary_paragraph(payload.get("daily_summary")) or fallback.daily_summary,
        operations_summary=_summary_paragraph(payload.get("operations_summary"))
        or fallback.operations_summary,
        key_points=key_points,
        suggestions=suggestions,
        document_markdown=_summary_document(payload.get("document_markdown")),
        source="ai",
        truncated=fallback.truncated,
    )


def summarize_messages(
    conn,
    messages: list[ArchivedMessage],
    window_start: datetime,
    window_end: datetime,
) -> ArchiveSummary:
    counts = Counter(message.category for message in messages)
    if not messages:
        logger.info("chat_archive_summary_finished source=empty messages=0")
        return fallback_summary(messages, counts)

    template = template_status(conn)
    task = build_summary_task(
        messages,
        window_start,
        window_end,
        template_name=template["name"],
        template_markdown=template["markdown"],
    )
    fallback = fallback_summary(messages, counts, truncated=bool(task["truncated"]))
    try:
        config = settings.get_agent_config(conn)
        if not config.get("enabled"):
            raise ChatArchiveError("AI 分析服务已停用")
        if not config.get("configured"):
            detail = config.get("codex_config_error") or "AI 分析服务配置不完整"
            raise ChatArchiveError(detail)
        logger.info(
            "chat_archive_summary_started messages=%s included=%s truncated=%s template=%s",
            task["total_messages"],
            task["included_messages"],
            task["truncated"],
            task["template"]["provided"],
        )
        payload = agent.run_archive_summary_task(config, task)
        summary = parse_summary(payload, fallback)
        logger.info(
            "chat_archive_summary_finished source=ai messages=%s included=%s truncated=%s template=%s document_markdown=%s",
            task["total_messages"],
            task["included_messages"],
            task["truncated"],
            task["template"]["provided"],
            bool(summary.document_markdown),
        )
        return summary
    except Exception as exc:  # noqa: BLE001 - archive must fail open
        logger.warning("chat_archive_summary_failed source=fallback error=%s", exc)
        return fallback_summary(
            messages,
            counts,
            truncated=bool(task["truncated"]),
            error=f"{type(exc).__name__}: {exc}",
        )


def _numbered_content(items: list[str], empty_text: str) -> str:
    values = [item for item in items if str(item or "").strip()]
    if not values:
        return empty_text
    if len(values) == 1:
        return values[0]
    return "\n".join(f"{index}. {item}" for index, item in enumerate(values, start=1))


def _plain_inline_markdown(text: str) -> str:
    value = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", r"\1（\2）", text)
    value = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1（\2）", value)
    value = re.sub(r"\*\*(.+?)\*\*", r"\1", value)
    value = re.sub(r"__(.+?)__", r"\1", value)
    value = re.sub(r"~~(.+?)~~", r"\1", value)
    value = re.sub(r"`([^`]+)`", r"\1", value)
    return value


def _text_block(text: str) -> dict[str, Any]:
    return {
        "block_type": 2,
        "text": {"elements": [{"text_run": {"content": _plain_inline_markdown(text)}}], "style": {}},
    }


def _heading_block(text: str, level: int = 2) -> dict[str, Any]:
    normalized = max(1, min(3, int(level)))
    block_type = {1: 3, 2: 4, 3: 5}[normalized]
    return {
        "block_type": block_type,
        f"heading{normalized}": {
            "elements": [{"text_run": {"content": _plain_inline_markdown(text)}}],
            "style": {},
        },
    }


def _text_chunks(text: str, size: int = 1800) -> list[str]:
    clean = _clean(text)
    if len(clean) <= size:
        return [clean]
    return [clean[start : start + size] for start in range(0, len(clean), size)]


def _markdown_blocks(markdown: str) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    paragraph: list[str] = []
    code_lines: list[str] = []
    in_code = False

    def flush_paragraph() -> None:
        if not paragraph:
            return
        text = "\n".join(line.strip() for line in paragraph if line.strip())
        paragraph.clear()
        for chunk in _text_chunks(text):
            if chunk:
                blocks.append(_text_block(chunk))

    def flush_code() -> None:
        if not code_lines:
            return
        text = "\n".join(code_lines)
        code_lines.clear()
        for chunk in _text_chunks(text):
            if chunk:
                blocks.append(_text_block(chunk))

    for raw in _clean(markdown).splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if stripped.startswith("```"):
            flush_paragraph()
            if in_code:
                flush_code()
            in_code = not in_code
            continue
        if in_code:
            code_lines.append(line)
            continue
        if not stripped:
            flush_paragraph()
            continue
        heading = re.match(r"^(#{1,6})\s+(.+)$", stripped)
        if heading:
            flush_paragraph()
            blocks.append(_heading_block(heading.group(2).strip(), len(heading.group(1))))
            continue
        if stripped in {"---", "***", "___"}:
            flush_paragraph()
            blocks.append(_text_block("────────"))
            continue
        if stripped.startswith(("- ", "* ", "+ ")):
            flush_paragraph()
            blocks.append(_text_block(f"• {stripped[2:].strip()}"))
            continue
        if re.match(r"^\d+[.)]\s+", stripped):
            flush_paragraph()
            blocks.append(_text_block(stripped))
            continue
        if stripped.startswith(">"):
            flush_paragraph()
            blocks.append(_text_block(stripped.lstrip("> ").strip()))
            continue
        paragraph.append(stripped)

    flush_paragraph()
    flush_code()
    return blocks or [_text_block("本时段没有可归档内容。")]


def build_document_blocks(
    messages: list[ArchivedMessage],
    window_start: datetime,
    window_end: datetime,
    doc_url: str = "",
    summary: ArchiveSummary | None = None,
) -> list[dict[str, Any]]:
    counts = Counter(message.category for message in messages)
    document_summary = summary or fallback_summary(messages, counts)
    if document_summary.document_markdown:
        return _markdown_blocks(document_summary.document_markdown)
    overview_lines = [
        f"归档时间：{window_start:%Y-%m-%d %H:%M} 至 {window_end:%Y-%m-%d %H:%M}",
        f"消息数量：{len(messages)} 条",
        f"参与成员：{len({message.sender_name for message in messages})} 人",
        "分类数量："
        + "；".join(f"{category} {counts.get(category, 0)} 条" for category in CATEGORY_ORDER),
    ]
    if doc_url:
        overview_lines.append(f"归档文档：{doc_url}")
    if messages and document_summary.truncated:
        overview_lines.append("本时段消息较多，本文档基于重点消息生成总结；完整逐条原文见多维表格记录。")
    if messages and document_summary.source != "ai":
        overview_lines.append("AI 总结暂不可用，以下为规则归纳。")

    blocks = [
        _heading_block("归档概览"),
        _text_block("\n".join(overview_lines)),
        _heading_block("总体情况"),
        _text_block(document_summary.overview),
        _heading_block("风险告警"),
        _text_block(document_summary.risk_summary),
        _heading_block("投诉与售后"),
        _text_block(document_summary.complaint_summary),
        _heading_block("处理反馈"),
        _text_block(document_summary.handling_summary),
        _heading_block("日报与总结"),
        _text_block(document_summary.daily_summary),
        _heading_block("运营通知"),
        _text_block(document_summary.operations_summary),
        _heading_block("关键事项"),
        _text_block(_numbered_content(document_summary.key_points, "本时段没有需要特别提示的事项。")),
        _heading_block("建议"),
        _text_block(_numbered_content(document_summary.suggestions, "本时段无新增建议。")),
    ]
    return blocks


def build_bitable_records(
    messages: list[ArchivedMessage],
    run_date: Any,
    doc_url: str,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for message in messages:
        records.append(
            {
                "fields": {
                    "归档日期": str(run_date),
                    "分类": message.category,
                    "发送人": message.sender_name,
                    "发送时间": message.sent_at.strftime("%Y-%m-%d %H:%M:%S"),
                    "消息类型": message.msg_type,
                    "消息摘要": _shorten(message.text, 500),
                    "原始内容": _clean(message.text)[:5000],
                    "消息ID": message.message_id,
                    "归档文档": doc_url,
                }
            }
        )
    return records


def archive_window_start(conn, now: datetime) -> datetime:
    row = db.fetch_one(
        conn,
        "SELECT window_end FROM chat_archive_runs WHERE status = 'success' ORDER BY window_end DESC LIMIT 1",
    )
    if row and row.get("window_end"):
        value = row["window_end"]
        return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return datetime.combine(now.date(), time.min)


def create_run(
    conn,
    now: datetime,
    trigger_type: str = "manual",
    window_start: datetime | None = None,
) -> tuple[int, bool]:
    """创建归档任务；计划任务失败后按冷却时间复用原记录补试。"""
    local_now = now.astimezone(APP_TIMEZONE).replace(tzinfo=None)
    start = window_start or archive_window_start(conn, local_now)
    if trigger_type == "scheduled":
        run_key = f"scheduled:{local_now.date().isoformat()}"
    else:
        run_key = f"manual:{local_now.strftime('%Y%m%dT%H%M%S%f')}"
    run_id, rowcount = db.execute(
        conn,
        "INSERT IGNORE INTO chat_archive_runs "
        "(run_key, run_date, trigger_type, window_start, window_end, status, attempts, started_at) "
        "VALUES (%s, %s, %s, %s, %s, 'running', 1, %s)",
        (run_key, local_now.date(), trigger_type, start, local_now, local_now),
    )
    conn.commit()
    if rowcount == 1 and run_id:
        return int(run_id), True
    if trigger_type != "scheduled":
        return int(run_id or 0), False

    existing = db.fetch_one(
        conn,
        "SELECT id, status, attempts, window_start, doc_token, finished_at "
        "FROM chat_archive_runs WHERE run_key = %s",
        (run_key,),
    )
    if not existing or str(existing.get("status")) != "failed":
        return int((existing or {}).get("id") or run_id or 0), False
    attempts = int(existing.get("attempts") or 1)
    if attempts >= ARCHIVE_MAX_ATTEMPTS or str(existing.get("doc_token") or "").strip():
        return int(existing["id"]), False
    finished_at = existing.get("finished_at")
    if isinstance(finished_at, datetime):
        elapsed = (local_now - finished_at).total_seconds()
        if elapsed < ARCHIVE_RETRY_COOLDOWN_SECONDS:
            return int(existing["id"]), False

    retry_start = existing.get("window_start") or start
    retry_id, updated = db.execute(
        conn,
        "UPDATE chat_archive_runs SET status = 'running', attempts = attempts + 1, "
        "window_start = %s, window_end = %s, started_at = %s, finished_at = NULL, error = NULL "
        "WHERE id = %s AND status = 'failed' AND attempts = %s",
        (retry_start, local_now, local_now, int(existing["id"]), attempts),
    )
    conn.commit()
    if updated != 1:
        return int(existing["id"]), False
    logger.info(
        "chat_archive_retry run_id=%s attempt=%s run_key=%s",
        int(existing["id"]),
        attempts + 1,
        run_key,
    )
    return int(existing["id"]), True


def _sender_names(conn, chat_id: str, app_id: str, app_secret: str) -> dict[str, str]:
    rows = db.fetch_all(
        conn,
        "SELECT open_id, member_id, name FROM feishu_group_members WHERE chat_id = %s",
        (chat_id,),
    )
    if not rows:
        try:
            members = feishu.list_chat_members(app_id, app_secret, chat_id)
            recipients.sync_group_members(conn, chat_id, members)
            conn.commit()
            rows = db.fetch_all(
                conn,
                "SELECT open_id, member_id, name FROM feishu_group_members WHERE chat_id = %s",
                (chat_id,),
            )
        except Exception as exc:  # noqa: BLE001 - names are best-effort metadata
            conn.rollback()
            logger.warning("chat_archive_member_sync_failed chat_id=%s error=%s", chat_id, exc)
    names: dict[str, str] = {}
    for row in rows:
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        for key in ("open_id", "member_id"):
            value = str(row.get(key) or "").strip()
            if value:
                names[value] = name
    return names


def _transfer_archive_ownership(
    app_id: str,
    app_secret: str,
    chat_id: str,
    document_id: str,
    app_token: str,
    folder_token: str,
) -> dict[str, Any]:
    """把归档文件与多维表格转给群管理员，并保留其他管理员的权限。"""
    try:
        chat_info = feishu.get_chat_info(app_id, app_secret, chat_id, user_id_type="open_id")
        manager_open_ids = feishu.chat_manager_open_ids(chat_info)
    except Exception as exc:  # noqa: BLE001 - archive content is already written
        logger.warning("chat_archive_manager_lookup_failed chat_id=%s error=%s", chat_id, exc)
        return {
            "owner_open_id": "",
            "manager_open_ids": [],
            "error": f"所有权转移未完成：无法读取群管理员信息（{exc}）。",
        }
    if not manager_open_ids:
        logger.warning("chat_archive_manager_missing chat_id=%s", chat_id)
        return {
            "owner_open_id": "",
            "manager_open_ids": [],
            "error": "所有权转移未完成：群内未找到可用的用户管理员或群主。",
        }

    owner_open_id = manager_open_ids[0]
    errors: list[str] = []
    targets = ((document_id, "docx", "云文档"), (app_token, "bitable", "多维表格"))
    for token, document_type, label in targets:
        for manager_open_id in manager_open_ids:
            try:
                feishu.grant_cloud_document_permission(
                    app_id,
                    app_secret,
                    token,
                    document_type,
                    manager_open_id,
                    "full_access",
                )
            except Exception as exc:  # noqa: BLE001 - transfer may still succeed
                logger.warning(
                    "chat_archive_manager_permission_failed type=%s error=%s",
                    document_type,
                    exc,
                )
        try:
            feishu.transfer_cloud_document_owner(
                app_id,
                app_secret,
                token,
                document_type,
                owner_open_id,
                remove_old_owner=False,
                old_owner_perm="full_access",
                stay_put=bool(folder_token),
            )
        except Exception as exc:  # noqa: BLE001 - report partial ownership failure
            logger.warning(
                "chat_archive_owner_transfer_failed type=%s owner=%s error=%s",
                document_type,
                owner_open_id,
                exc,
            )
            errors.append(f"{label}：{exc}")

    logger.info(
        "chat_archive_ownership_finished chat_id=%s owner=%s managers=%s errors=%s",
        chat_id,
        owner_open_id,
        len(manager_open_ids),
        len(errors),
    )
    return {
        "owner_open_id": owner_open_id,
        "manager_open_ids": manager_open_ids,
        "error": ("所有权转移未完成：" + "；".join(errors)) if errors else "",
    }


def _with_table_param(url: str, table_id: str) -> str:
    if not url or not table_id:
        return url
    parts = urlsplit(url)
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key != "table"]
    query.append(("table", table_id))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _ensure_bitable(
    app_id: str,
    app_secret: str,
    app_token: str,
    table_id: str,
    table_name: str,
    folder_token: str,
    bitable_url: str,
) -> tuple[str, str, str]:
    if not app_token:
        app = feishu.create_bitable_app(app_id, app_secret, table_name, folder_token)
        app_token = str(app.get("app_token") or "")
        bitable_url = str(app.get("url") or "").strip() or f"https://feishu.cn/base/{app_token}"
    if not table_id:
        table_id = feishu.create_bitable_table(
            app_id,
            app_secret,
            app_token,
            "聊天归档记录",
            list(BITABLE_FIELDS),
        )
    bitable_url = _with_table_param(bitable_url, table_id)
    return app_token, table_id, bitable_url


def _mark_document_created(conn, run_id: int, document_id: str, doc_url: str) -> None:
    db.execute(
        conn,
        "UPDATE chat_archive_runs SET doc_token = %s, doc_url = %s WHERE id = %s",
        (document_id, doc_url, run_id),
    )
    conn.commit()


def _mark_bitable_created(
    conn,
    run_id: int,
    app_token: str,
    table_id: str,
    bitable_url: str,
) -> None:
    db.execute(
        conn,
        "UPDATE chat_archive_runs SET bitable_app_token = %s, bitable_table_id = %s, "
        "bitable_url = %s WHERE id = %s",
        (app_token, table_id, bitable_url, run_id),
    )
    conn.commit()


def _update_run(conn, run_id: int, status: str, **values: Any) -> None:
    fields = ["status = %s", "finished_at = %s"]
    params: list[Any] = [status, datetime.now(APP_TIMEZONE).replace(tzinfo=None)]
    for key, value in values.items():
        fields.append(f"`{key}` = %s")
        params.append(value)
    params.append(run_id)
    db.execute(conn, f"UPDATE chat_archive_runs SET {', '.join(fields)} WHERE id = %s", params)
    conn.commit()


def execute_run(run_id: int) -> dict[str, Any]:
    conn = db.connect()
    try:
        run = db.fetch_one(conn, "SELECT * FROM chat_archive_runs WHERE id = %s", (run_id,))
        if not run:
            raise ChatArchiveError("归档任务不存在")
        try:
            return _execute_run(conn, run)
        except Exception as exc:  # noqa: BLE001 - persist the user-visible failure
            conn.rollback()
            logger.exception("chat_archive_failed run_id=%s error=%s", run_id, exc)
            _update_run(conn, run_id, "failed", error=f"{type(exc).__name__}: {exc}")
            raise
    finally:
        conn.close()


def _archive_stage(run_id: Any, stage: str) -> None:
    logger.info("chat_archive_stage run_id=%s stage=%s", run_id, stage)


def _execute_run(conn, run: dict[str, Any]) -> dict[str, Any]:
    app_id, app_secret = settings.get_feishu_app_credentials(conn)
    feishu_status = settings.get_feishu_status(conn)
    chat_id = str(feishu_status.get("chat_id") or "").strip()
    if not app_id or not app_secret or not chat_id:
        raise ChatArchiveError("聊天归档需要完整的飞书应用机器人配置：App ID、App Secret 和 chat_id")
    window_start = run["window_start"]
    window_end = run["window_end"]
    if not isinstance(window_start, datetime) or not isinstance(window_end, datetime):
        window_start = datetime.fromisoformat(str(window_start))
        window_end = datetime.fromisoformat(str(window_end))
    start_aware = window_start.replace(tzinfo=APP_TIMEZONE)
    end_aware = window_end.replace(tzinfo=APP_TIMEZONE)
    _archive_stage(run["id"], "read_members")
    sender_names = _sender_names(conn, chat_id, app_id, app_secret)
    _archive_stage(run["id"], "read_messages")
    try:
        raw_messages = feishu.list_chat_messages(
            app_id,
            app_secret,
            chat_id,
            int(start_aware.timestamp()),
            int(end_aware.timestamp()) + 1,
        )
    except Exception as exc:
        raise ChatArchiveError(f"读取群消息失败：{exc}") from exc
    messages = normalize_messages(raw_messages, sender_names)
    counts = Counter(message.category for message in messages)
    _archive_stage(run["id"], "summarize_messages")
    summary = summarize_messages(conn, messages, window_start, window_end)
    title = archive_document_title(run["run_date"])
    folder_token = normalize_folder_token(settings.get_setting(conn, "chat_archive_folder_token", ""))
    _archive_stage(run["id"], "create_document")
    try:
        document = feishu.create_docx_document(app_id, app_secret, title, folder_token)
    except Exception as exc:
        raise ChatArchiveError(f"创建归档文档失败：{exc}") from exc
    document_id = str(document.get("document_id") or "")
    doc_url = str(document.get("url") or "").strip() or f"https://feishu.cn/docx/{document_id}"
    _mark_document_created(conn, int(run["id"]), document_id, doc_url)
    blocks = build_document_blocks(
        messages,
        window_start,
        window_end,
        doc_url,
        summary=summary,
    )
    _archive_stage(run["id"], "write_document")
    try:
        feishu.append_docx_blocks(app_id, app_secret, document_id, blocks)
    except Exception as exc:
        raise ChatArchiveError(f"写入归档文档失败：{exc}") from exc

    app_token = settings.get_setting(conn, "chat_archive_bitable_app_token", "").strip()
    table_id = settings.get_setting(conn, "chat_archive_bitable_table_id", "").strip()
    bitable_url = settings.get_setting(conn, "chat_archive_bitable_url", "").strip()
    table_name = settings.get_setting(conn, "chat_archive_bitable_name", "奶茶门店聊天归档").strip()
    _archive_stage(run["id"], "prepare_bitable")
    try:
        app_token, table_id, bitable_url = _ensure_bitable(
            app_id,
            app_secret,
            app_token,
            table_id,
            table_name or "奶茶门店聊天归档",
            folder_token,
            bitable_url,
        )
    except Exception as exc:
        raise ChatArchiveError(f"准备多维表格失败：{exc}") from exc
    for key, value in (
        ("chat_archive_bitable_app_token", app_token),
        ("chat_archive_bitable_table_id", table_id),
        ("chat_archive_bitable_url", bitable_url),
    ):
        settings.set_setting(conn, key, value)
    _mark_bitable_created(conn, int(run["id"]), app_token, table_id, bitable_url)
    records = build_bitable_records(messages, run["run_date"], doc_url)
    if records:
        _archive_stage(run["id"], "write_bitable_records")
        try:
            feishu.batch_create_bitable_records(app_id, app_secret, app_token, table_id, records)
        except Exception as exc:
            raise ChatArchiveError(f"写入多维表格失败：{exc}") from exc

    share_open_id = settings.get_setting(conn, "feishu_at_open_id", "").strip()
    if share_open_id:
        for token, document_type in ((document_id, "docx"), (app_token, "bitable")):
            try:
                feishu.grant_cloud_document_permission(app_id, app_secret, token, document_type, share_open_id)
            except Exception as exc:  # noqa: BLE001 - archive output must still be recorded
                logger.warning("chat_archive_permission_failed type=%s error=%s", document_type, exc)

    _archive_stage(run["id"], "transfer_ownership")
    ownership = _transfer_archive_ownership(
        app_id,
        app_secret,
        chat_id,
        document_id,
        app_token,
        folder_token,
    )

    category_counts = json.dumps(dict(counts), ensure_ascii=False)
    _update_run(
        conn,
        int(run["id"]),
        "success",
        message_count=len(messages),
        category_counts_json=category_counts,
        doc_token=document_id,
        doc_url=doc_url,
        bitable_app_token=app_token,
        bitable_table_id=table_id,
        bitable_url=bitable_url,
        error=ownership["error"] or None,
    )
    settings.set_setting(conn, "chat_archive_last_success_at", window_end.isoformat())
    conn.commit()
    _archive_stage(run["id"], "completed")
    return {
        "run_id": int(run["id"]),
        "message_count": len(messages),
        "category_counts": dict(counts),
        "doc_url": doc_url,
        "bitable_url": bitable_url,
        "summary_source": summary.source,
        "summary_error": summary.error,
        "summary_truncated": summary.truncated,
        "owner_open_id": ownership["owner_open_id"],
        "manager_open_ids": ownership["manager_open_ids"],
        "ownership_error": ownership["error"],
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
    }


def status(conn) -> dict[str, Any]:
    latest = db.fetch_one(conn, "SELECT * FROM chat_archive_runs ORDER BY id DESC LIMIT 1")
    app_id, app_secret = settings.get_feishu_app_credentials(conn)
    feishu_status = settings.get_feishu_status(conn)
    return {
        "enabled": settings.get_int_setting(conn, "chat_archive_enabled", 1) == 1,
        "time": settings.get_setting(conn, "chat_archive_time", "23:30"),
        "configured": bool(app_id and app_secret and feishu_status.get("chat_id")),
        "latest": latest,
        "bitable_url": settings.get_setting(conn, "chat_archive_bitable_url", ""),
    }
