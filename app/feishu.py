from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

from .config import feishu_open_api_base


class FeishuError(RuntimeError):
    pass


@dataclass(frozen=True)
class FeishuTarget:
    mode: str
    app_id: str = ""
    app_secret: str = field(default="", repr=False)
    chat_id: str = ""
    open_id: str = ""
    webhook_url: str = ""

    @property
    def label(self) -> str:
        if self.mode == "app":
            return "飞书应用机器人（私聊）" if self.open_id else "飞书应用机器人"
        if self.mode == "webhook":
            return "群自定义机器人 Webhook"
        return "未配置"


_TOKEN_CACHE: dict[str, tuple[str, float]] = {}
_TOKEN_LOCK = threading.Lock()

_DOCX_WRITE_MIN_INTERVAL_SECONDS = 0.35
_DOCX_WRITE_LOCK = threading.Lock()
_DOCX_WRITE_LAST_AT = 0.0
_RATE_LIMIT_CODES = {"99991400", "1254290", "1254291"}
_FEISHU_MAX_ATTEMPTS = 4


def _token_cache_key(app_id: str, app_secret: str) -> str:
    secret_digest = hashlib.sha256(app_secret.encode("utf-8")).hexdigest()
    return f"{app_id}:{secret_digest}"


def clear_token_cache() -> None:
    with _TOKEN_LOCK:
        _TOKEN_CACHE.clear()


def _http_error_detail(exc: HTTPError, method: str, url: str) -> str:
    endpoint = urlsplit(url).path or url
    raw = ""
    try:
        raw = exc.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - the HTTP status is still useful
        raw = ""
    detail = ""
    if raw:
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {}
        if isinstance(payload, dict):
            code = str(payload.get("code") or payload.get("StatusCode") or "").strip()
            message = str(
                payload.get("msg")
                or payload.get("StatusMessage")
                or payload.get("message")
                or ""
            ).strip()
            if code or message:
                detail = f"（code={code or '未知'}）：{message or '飞书未返回错误说明'}"
        if not detail:
            detail = "：" + " ".join(raw.split())[:600]
    return f"飞书 API HTTP {exc.code} · {method} {endpoint}{detail}"


def _post_json(
    url: str,
    payload: dict[str, Any],
    timeout_seconds: int = 10,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    if not url.startswith("https://"):
        raise FeishuError("飞书 API 必须是 https 地址")
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request_headers = {"Content-Type": "application/json; charset=utf-8"}
    if headers:
        request_headers.update(headers)
    request = Request(url, data=body, headers=request_headers, method="POST")
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            raw = response.read().decode("utf-8", "replace")
    except HTTPError as exc:
        raise FeishuError(_http_error_detail(exc, "POST", url)) from exc
    except URLError as exc:
        raise FeishuError(f"飞书 API 连接失败: {exc.reason}") from exc
    except TimeoutError as exc:
        raise FeishuError("飞书 API 超时") from exc
    try:
        result = json.loads(raw) if raw else {}
    except ValueError as exc:
        raise FeishuError("飞书 API 返回了非 JSON 响应") from exc
    if not isinstance(result, dict):
        raise FeishuError("飞书 API 返回格式异常")
    return result


def _get_json(url: str, timeout_seconds: int = 10, headers: dict[str, str] | None = None) -> dict[str, Any]:
    if not url.startswith("https://"):
        raise FeishuError("飞书 API 必须是 https 地址")
    request = Request(url, headers=headers or {}, method="GET")
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            raw = response.read().decode("utf-8", "replace")
    except HTTPError as exc:
        raise FeishuError(_http_error_detail(exc, "GET", url)) from exc
    except URLError as exc:
        raise FeishuError(f"飞书 API 连接失败: {exc.reason}") from exc
    except TimeoutError as exc:
        raise FeishuError("飞书 API 超时") from exc
    try:
        result = json.loads(raw) if raw else {}
    except ValueError as exc:
        raise FeishuError("飞书 API 返回了非 JSON 响应") from exc
    if not isinstance(result, dict):
        raise FeishuError("飞书 API 返回格式异常")
    return result


def _response_ok(result: dict[str, Any]) -> bool:
    if "code" in result:
        return str(result.get("code")) == "0"
    if "StatusCode" in result:
        return str(result.get("StatusCode")) == "0"
    return True


def _response_message(result: dict[str, Any]) -> str:
    return str(result.get("msg") or result.get("StatusMessage") or result.get("message") or "ok")


def _tenant_access_token(app_id: str, app_secret: str, timeout_seconds: int = 10) -> str:
    if not app_id or not app_secret:
        raise FeishuError("飞书应用机器人缺少 App ID 或 App Secret")
    cache_key = _token_cache_key(app_id, app_secret)
    now = time.monotonic()
    with _TOKEN_LOCK:
        cached = _TOKEN_CACHE.get(cache_key)
        if cached and cached[1] > now:
            return cached[0]

    result = _post_json(
        f"{feishu_open_api_base()}/open-apis/auth/v3/tenant_access_token/internal",
        {"app_id": app_id, "app_secret": app_secret},
        timeout_seconds,
    )
    if not _response_ok(result):
        raise FeishuError(f"获取飞书 tenant_access_token 失败：{_response_message(result)}")
    token = str(result.get("tenant_access_token") or "").strip()
    if not token:
        raise FeishuError("飞书未返回 tenant_access_token")
    try:
        expire_seconds = int(result.get("expire") or 7200)
    except (TypeError, ValueError):
        expire_seconds = 7200
    with _TOKEN_LOCK:
        _TOKEN_CACHE[cache_key] = (token, time.monotonic() + max(5, expire_seconds - 60))
    return token


def _send_app_message(
    app_id: str,
    app_secret: str,
    receive_id: str,
    msg_type: str,
    content: dict[str, Any],
    timeout_seconds: int = 10,
    receive_id_type: str = "chat_id",
) -> dict[str, Any]:
    token = _tenant_access_token(app_id, app_secret, timeout_seconds)
    return _post_json(
        f"{feishu_open_api_base()}/open-apis/im/v1/messages?receive_id_type={receive_id_type}",
        {
            "receive_id": receive_id,
            "msg_type": msg_type,
            "content": json.dumps(content, ensure_ascii=False),
        },
        timeout_seconds,
        headers={"Authorization": f"Bearer {token}"},
    )


def send_card(webhook_url: str, card: dict[str, Any], text_fallback: str, timeout_seconds: int = 10) -> dict[str, Any]:
    try:
        result = _post_json(webhook_url, {"msg_type": "interactive", "card": card}, timeout_seconds)
    except FeishuError as exc:
        card_error = str(exc)
    else:
        if _response_ok(result):
            return {
                "mode": "interactive",
                "message": _response_message(result),
                "response": result,
                "channel": "webhook",
            }
        card_error = _response_message(result)
    text_result = _post_json(webhook_url, {"msg_type": "text", "content": {"text": text_fallback}}, timeout_seconds)
    if _response_ok(text_result):
        return {
            "mode": "text",
            "message": f"卡片发送失败，已回退文本：{card_error}",
            "response": text_result,
            "channel": "webhook",
        }
    raise FeishuError(f"飞书卡片和文本均发送失败：{card_error} / {_response_message(text_result)}")


def send_app_card(
    app_id: str,
    app_secret: str,
    receive_id: str,
    card: dict[str, Any],
    text_fallback: str,
    timeout_seconds: int = 10,
    receive_id_type: str = "chat_id",
) -> dict[str, Any]:
    try:
        result = _send_app_message(
            app_id,
            app_secret,
            receive_id,
            "interactive",
            card,
            timeout_seconds,
            receive_id_type,
        )
    except FeishuError as exc:
        card_error = str(exc)
    else:
        if _response_ok(result):
            return {
                "mode": "interactive",
                "message": _response_message(result),
                "response": result,
                "channel": "app",
            }
        card_error = _response_message(result)

    text_result = _send_app_message(
        app_id,
        app_secret,
        receive_id,
        "text",
        {"text": text_fallback},
        timeout_seconds,
        receive_id_type,
    )
    if _response_ok(text_result):
        return {
            "mode": "text",
            "message": f"卡片发送失败，已回退文本：{card_error}",
            "response": text_result,
            "channel": "app",
        }
    raise FeishuError(f"飞书应用卡片和文本均发送失败：{card_error} / {_response_message(text_result)}")


def send_card_to_target(
    target: FeishuTarget,
    card: dict[str, Any],
    text_fallback: str,
    timeout_seconds: int = 10,
) -> dict[str, Any]:
    if target.mode == "app":
        receive_id = target.open_id or target.chat_id
        receive_id_type = "open_id" if target.open_id else "chat_id"
        return send_app_card(
            target.app_id,
            target.app_secret,
            receive_id,
            card,
            text_fallback,
            timeout_seconds,
            receive_id_type,
        )
    if target.mode == "webhook":
        return send_card(target.webhook_url, card, text_fallback, timeout_seconds)
    raise FeishuError("尚未配置飞书推送目标")


def send_test_message(webhook_url: str, timeout_seconds: int = 10) -> dict[str, Any]:
    result = _post_json(
        webhook_url,
        {"msg_type": "text", "content": {"text": "奶茶门店食安风险雷达：飞书 webhook 测试成功。"}},
        timeout_seconds,
    )
    if not _response_ok(result):
        raise FeishuError(f"飞书 webhook 返回错误：{_response_message(result)}")
    return result


def send_app_test_message(
    app_id: str,
    app_secret: str,
    receive_id: str,
    timeout_seconds: int = 10,
    receive_id_type: str = "chat_id",
) -> dict[str, Any]:
    result = _send_app_message(
        app_id,
        app_secret,
        receive_id,
        "text",
        {"text": "奶茶门店食安风险雷达：飞书应用机器人测试成功。"},
        timeout_seconds,
        receive_id_type,
    )
    if not _response_ok(result):
        raise FeishuError(f"飞书应用机器人返回错误：{_response_message(result)}")
    return result


def send_test_message_to_target(target: FeishuTarget, timeout_seconds: int = 10) -> dict[str, Any]:
    if target.mode == "app":
        receive_id = target.open_id or target.chat_id
        receive_id_type = "open_id" if target.open_id else "chat_id"
        return send_app_test_message(
            target.app_id,
            target.app_secret,
            receive_id,
            timeout_seconds,
            receive_id_type,
        )
    if target.mode == "webhook":
        return send_test_message(target.webhook_url, timeout_seconds)
    raise FeishuError("尚未配置飞书推送目标")


def list_chats(app_id: str, app_secret: str, timeout_seconds: int = 10) -> list[dict[str, Any]]:
    token = _tenant_access_token(app_id, app_secret, timeout_seconds)
    result = _get_json(
        f"{feishu_open_api_base()}/open-apis/im/v1/chats?page_size=50",
        timeout_seconds,
        headers={"Authorization": f"Bearer {token}"},
    )
    if not _response_ok(result):
        raise FeishuError(f"获取机器人所在群失败：{_response_message(result)}")
    data = result.get("data")
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def list_chat_messages(
    app_id: str,
    app_secret: str,
    chat_id: str,
    start_time: int,
    end_time: int,
    timeout_seconds: int = 20,
) -> list[dict[str, Any]]:
    """读取群聊在指定时间窗口内的历史消息，自动处理分页。"""
    if not chat_id:
        raise FeishuError("缺少目标群 chat_id")
    token = _tenant_access_token(app_id, app_secret, timeout_seconds)
    messages: list[dict[str, Any]] = []
    page_token = ""
    for _ in range(100):
        url = (
            f"{feishu_open_api_base()}/open-apis/im/v1/messages"
            f"?container_id_type=chat&container_id={quote(chat_id, safe='')}"
            f"&start_time={max(0, int(start_time))}&end_time={max(0, int(end_time))}"
            "&sort_type=ByCreateTimeAsc&page_size=50"
        )
        if page_token:
            url += f"&page_token={quote(page_token, safe='')}"
        result = _get_json(url, timeout_seconds, headers={"Authorization": f"Bearer {token}"})
        if not _response_ok(result):
            code = str(result.get("code") or "").strip()
            code_text = f"（code={code}）" if code else ""
            raise FeishuError(
                "读取群聊历史消息失败"
                + code_text
                + "："
                + _response_message(result)
                + "。请确认应用已开通 im:message:readonly（或 im:message / im:message.history:readonly）"
                "以及 im:message.group_msg，应用版本已发布，机器人仍在目标群内。"
            )
        data = result.get("data")
        items = data.get("items") if isinstance(data, dict) else None
        if isinstance(items, list):
            messages.extend(item for item in items if isinstance(item, dict))
        next_token = str((data or {}).get("page_token") or "") if isinstance(data, dict) else ""
        has_more = bool((data or {}).get("has_more")) if isinstance(data, dict) else False
        if not has_more or not next_token:
            break
        page_token = next_token
    return messages


def _rate_limit_response(result: dict[str, Any]) -> bool:
    code = str(result.get("code") or result.get("StatusCode") or "").strip()
    message = str(result.get("msg") or result.get("StatusMessage") or result.get("message") or "").lower()
    return code in _RATE_LIMIT_CODES or any(
        marker in message for marker in ("too many request", "rate limit", "frequency limit", "请求过于频繁")
    )


def _rate_limit_error(exc: FeishuError) -> bool:
    message = str(exc).lower()
    return "http 429" in message or any(
        marker in message for marker in ("too many request", "rate limit", "frequency limit", "请求过于频繁")
    )


def _rate_limit_backoff(attempt: int) -> float:
    return min(2.0, 0.4 * (2**attempt))


def _pace_docx_write() -> None:
    global _DOCX_WRITE_LAST_AT
    with _DOCX_WRITE_LOCK:
        elapsed = time.monotonic() - _DOCX_WRITE_LAST_AT
        wait_seconds = _DOCX_WRITE_MIN_INTERVAL_SECONDS - elapsed
        if wait_seconds > 0:
            time.sleep(wait_seconds)
        _DOCX_WRITE_LAST_AT = time.monotonic()


def create_docx_document(
    app_id: str,
    app_secret: str,
    title: str,
    folder_token: str = "",
    timeout_seconds: int = 20,
) -> dict[str, Any]:
    token = _tenant_access_token(app_id, app_secret, timeout_seconds)
    payload: dict[str, Any] = {"title": title}
    if folder_token:
        payload["folder_token"] = folder_token
    result = _post_json(
        f"{feishu_open_api_base()}/open-apis/docx/v1/documents",
        payload,
        timeout_seconds,
        headers={"Authorization": f"Bearer {token}"},
    )
    if not _response_ok(result):
        raise FeishuError(f"创建飞书云文档失败：{_response_message(result)}")
    data = result.get("data")
    document = data.get("document") if isinstance(data, dict) else None
    if not isinstance(document, dict) or not document.get("document_id"):
        raise FeishuError("飞书云文档创建成功但未返回 document_id")
    return document


def append_docx_blocks(
    app_id: str,
    app_secret: str,
    document_id: str,
    blocks: list[dict[str, Any]],
    timeout_seconds: int = 20,
) -> int:
    if not document_id:
        raise FeishuError("缺少云文档 document_id")
    token = _tenant_access_token(app_id, app_secret, timeout_seconds)
    written = 0
    url = (
        f"{feishu_open_api_base()}/open-apis/docx/v1/documents/"
        f"{quote(document_id, safe='')}/blocks/{quote(document_id, safe='')}/children"
    )
    for start in range(0, len(blocks), 20):
        chunk = blocks[start : start + 20]
        for attempt in range(_FEISHU_MAX_ATTEMPTS):
            _pace_docx_write()
            try:
                result = _post_json(
                    url,
                    {"children": chunk},
                    timeout_seconds,
                    headers={"Authorization": f"Bearer {token}"},
                )
            except FeishuError as exc:
                if attempt + 1 < _FEISHU_MAX_ATTEMPTS and _rate_limit_error(exc):
                    time.sleep(_rate_limit_backoff(attempt))
                    continue
                raise
            if _response_ok(result):
                break
            if attempt + 1 < _FEISHU_MAX_ATTEMPTS and _rate_limit_response(result):
                time.sleep(_rate_limit_backoff(attempt))
                continue
            raise FeishuError(f"写入飞书云文档失败：{_response_message(result)}")
        else:
            raise FeishuError("写入飞书云文档失败：请求过于频繁，重试后仍未成功")
        written += len(chunk)
    return written


def create_bitable_app(
    app_id: str,
    app_secret: str,
    name: str,
    folder_token: str = "",
    timeout_seconds: int = 20,
) -> dict[str, Any]:
    token = _tenant_access_token(app_id, app_secret, timeout_seconds)
    payload: dict[str, Any] = {"name": name}
    if folder_token:
        payload["folder_token"] = folder_token
    result = _post_json(
        f"{feishu_open_api_base()}/open-apis/bitable/v1/apps",
        payload,
        timeout_seconds,
        headers={"Authorization": f"Bearer {token}"},
    )
    if not _response_ok(result):
        raise FeishuError(f"创建飞书多维表格失败：{_response_message(result)}")
    data = result.get("data")
    app = data.get("app") if isinstance(data, dict) else None
    if not isinstance(app, dict) or not app.get("app_token"):
        raise FeishuError("飞书多维表格创建成功但未返回 app_token")
    return app


def create_bitable_table(
    app_id: str,
    app_secret: str,
    app_token: str,
    table_name: str,
    fields: list[tuple[str, int]],
    timeout_seconds: int = 20,
) -> str:
    token = _tenant_access_token(app_id, app_secret, timeout_seconds)
    result = _post_json(
        f"{feishu_open_api_base()}/open-apis/bitable/v1/apps/{quote(app_token, safe='')}/tables",
        {
            "table": {
                "name": table_name,
                "default_view_name": "全部记录",
                "fields": [{"field_name": name, "type": field_type} for name, field_type in fields],
            }
        },
        timeout_seconds,
        headers={"Authorization": f"Bearer {token}"},
    )
    if not _response_ok(result):
        raise FeishuError(f"创建飞书多维表格数据表失败：{_response_message(result)}")
    data = result.get("data")
    table_id = data.get("table_id") if isinstance(data, dict) else ""
    if not table_id and isinstance(data, dict):
        table = data.get("table")
        table_id = table.get("table_id") if isinstance(table, dict) else ""
    if not table_id:
        raise FeishuError("飞书多维表格数据表创建成功但未返回 table_id")
    return str(table_id)


def batch_create_bitable_records(
    app_id: str,
    app_secret: str,
    app_token: str,
    table_id: str,
    records: list[dict[str, Any]],
    timeout_seconds: int = 20,
) -> int:
    token = _tenant_access_token(app_id, app_secret, timeout_seconds)
    written = 0
    for start in range(0, len(records), 100):
        chunk = records[start : start + 100]
        result = _post_json(
            f"{feishu_open_api_base()}/open-apis/bitable/v1/apps/{quote(app_token, safe='')}/"
            f"tables/{quote(table_id, safe='')}/records/batch_create",
            {"records": chunk},
            timeout_seconds,
            headers={"Authorization": f"Bearer {token}"},
        )
        if not _response_ok(result):
            raise FeishuError(f"写入飞书多维表格失败：{_response_message(result)}")
        written += len(chunk)
    return written


def grant_cloud_document_permission(
    app_id: str,
    app_secret: str,
    token: str,
    document_type: str,
    open_id: str,
    permission: str = "full_access",
    timeout_seconds: int = 20,
) -> dict[str, Any]:
    if not token or not open_id:
        return {}
    access_token = _tenant_access_token(app_id, app_secret, timeout_seconds)
    result = _post_json(
        f"{feishu_open_api_base()}/open-apis/drive/v1/permissions/{quote(token, safe='')}/members"
        f"?type={quote(document_type, safe='')}&need_notification=false",
        {"member_type": "openid", "member_id": open_id, "perm": permission},
        timeout_seconds,
        headers={"Authorization": f"Bearer {access_token}"},
    )
    if not _response_ok(result):
        raise FeishuError(f"授予飞书云文档权限失败：{_response_message(result)}")
    return result


def get_chat_info(
    app_id: str,
    app_secret: str,
    chat_id: str,
    user_id_type: str = "open_id",
    timeout_seconds: int = 20,
) -> dict[str, Any]:
    """获取群信息，包括群主和用户管理员 Open ID。"""
    if not chat_id:
        raise FeishuError("缺少目标群 chat_id")
    token = _tenant_access_token(app_id, app_secret, timeout_seconds)
    url = (
        f"{feishu_open_api_base()}/open-apis/im/v1/chats/{quote(chat_id, safe='')}"
        f"?user_id_type={quote(user_id_type, safe='')}"
    )
    result = _get_json(url, timeout_seconds, headers={"Authorization": f"Bearer {token}"})
    if not _response_ok(result):
        code = str(result.get("code") or "").strip()
        code_text = f"（code={code}）" if code else ""
        raise FeishuError(
            "获取群信息失败"
            + code_text
            + "："
            + _response_message(result)
            + "。请确认应用已开通 im:chat:readonly 或 im:chat:read，"
            "应用版本已发布，机器人仍在目标群内。"
        )
    data = result.get("data")
    if not isinstance(data, dict):
        raise FeishuError("获取群信息成功但未返回群信息")
    return data


def chat_manager_open_ids(chat_info: dict[str, Any]) -> list[str]:
    """返回用户管理员 Open ID；群主附在其后，用于保留管理权限。"""
    if not isinstance(chat_info, dict):
        return []
    result: list[str] = []
    managers = chat_info.get("user_manager_id_list")
    if isinstance(managers, list):
        for value in managers:
            open_id = str(value or "").strip()
            if open_id and open_id not in result:
                result.append(open_id)
    owner_id = str(chat_info.get("owner_id") or "").strip()
    owner_type = str(chat_info.get("owner_id_type") or "open_id").strip().lower()
    if owner_id and owner_type == "open_id" and owner_id not in result:
        result.append(owner_id)
    return result


def transfer_cloud_document_owner(
    app_id: str,
    app_secret: str,
    token: str,
    document_type: str,
    open_id: str,
    *,
    remove_old_owner: bool = False,
    old_owner_perm: str = "full_access",
    stay_put: bool = True,
    timeout_seconds: int = 20,
) -> dict[str, Any]:
    """把云文档或多维表格的所有者转移给指定用户。"""
    if not token or not open_id:
        raise FeishuError("转移云文档所有者需要 token 和 open_id")
    access_token = _tenant_access_token(app_id, app_secret, timeout_seconds)
    query = urlencode(
        {
            "type": document_type,
            "need_notification": "true",
            "remove_old_owner": "true" if remove_old_owner else "false",
            "stay_put": "true" if stay_put else "false",
            "old_owner_perm": old_owner_perm,
        }
    )
    result = _post_json(
        f"{feishu_open_api_base()}/open-apis/drive/v1/permissions/{quote(token, safe='')}"
        f"/members/transfer_owner?{query}",
        {"member_type": "openid", "member_id": open_id},
        timeout_seconds,
        headers={"Authorization": f"Bearer {access_token}"},
    )
    if not _response_ok(result):
        raise FeishuError(f"转移云文档所有者失败：{_response_message(result)}")
    return result


def list_chat_members(
    app_id: str,
    app_secret: str,
    chat_id: str,
    timeout_seconds: int = 10,
) -> list[dict[str, Any]]:
    """返回群成员名称和 Open ID。

    飞书客户端不展示 open_id。应用必须使用与发送消息相同的应用凭据调用群成员
    接口获取；该接口默认就返回 open_id，不需要在客户端手工复制。
    """
    if not chat_id:
        raise FeishuError("缺少目标群 chat_id")
    token = _tenant_access_token(app_id, app_secret, timeout_seconds)
    members: list[dict[str, Any]] = []
    page_token = ""
    for _ in range(20):
        url = (
            f"{feishu_open_api_base()}/open-apis/im/v1/chats/{quote(chat_id, safe='')}/members"
            f"?member_id_type=open_id&page_size=100"
        )
        if page_token:
            url += f"&page_token={quote(page_token, safe='')}"
        result = _get_json(url, timeout_seconds, headers={"Authorization": f"Bearer {token}"})
        if not _response_ok(result):
            code = str(result.get("code") or "").strip()
            code_text = f"（code={code}）" if code else ""
            raise FeishuError(
                "获取群成员失败"
                + code_text
                + "："
                + _response_message(result)
                + "。请确认应用已开通 im:chat:readonly 或 im:chat.members:read，"
                "应用版本已发布，机器人仍在目标群内。"
            )
        data = result.get("data")
        items = data.get("items") if isinstance(data, dict) else None
        if isinstance(items, list):
            members.extend(
                _normalize_group_member(item, "open_id")
                for item in items
                if isinstance(item, dict)
            )
        next_token = str((data or {}).get("page_token") or "") if isinstance(data, dict) else ""
        has_more = bool((data or {}).get("has_more")) if isinstance(data, dict) else False
        if not has_more or not next_token:
            break
        page_token = next_token
    return members


def _normalize_group_member(item: dict[str, Any], id_type: str) -> dict[str, Any]:
    item_id_type = str(item.get("member_id_type") or id_type or "open_id").strip()
    member_id = str(
        item.get("member_id")
        or item.get("open_id")
        or item.get("user_id")
        or item.get("union_id")
        or ""
    ).strip()
    open_id = str(item.get("open_id") or (member_id if item_id_type == "open_id" else "")).strip()
    user_id = str(item.get("user_id") or (member_id if item_id_type == "user_id" else "")).strip()
    name = str(
        item.get("name")
        or item.get("member_name")
        or item.get("nickname")
        or item.get("en_name")
        or ""
    ).strip()
    return {
        **item,
        "member_id": member_id,
        "id_type": item_id_type,
        "open_id": open_id,
        "user_id": user_id,
        "name": name,
    }


def mask_webhook(url: str) -> str:
    return mask_secret(url)


def mask_secret(value: str) -> str:
    if not value:
        return "未配置"
    return "已配置（已隐藏）"
