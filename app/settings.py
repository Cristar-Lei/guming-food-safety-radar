from __future__ import annotations

import hashlib
import shutil
import tomllib
from pathlib import Path
from typing import Any, Callable

from . import db, feishu
from .config import (
    env_at_open_id,
    env_feishu_app_id,
    env_feishu_app_secret,
    env_feishu_chat_id,
    env_feishu_send_mode,
    env_agent_enabled,
    env_agent_timeout_seconds,
    env_codex_bin,
    env_codex_home,
    env_codex_memory_dir,
    env_codex_sandbox,
    env_codex_workspace,
    env_webhook_url,
)


VALID_SEND_MODES = ("auto", "app", "webhook")
SECRET_KEYS = {"feishu_app_secret", "feishu_webhook_url"}

DEFAULTS: dict[str, str] = {
    "feishu_send_mode": "",
    "feishu_app_id": "",
    "feishu_app_secret": "",
    "feishu_chat_id": "",
    "feishu_webhook_url": "",
    "feishu_at_open_id": "",
    "report_top_n": "5",
    "realtime_enabled": "1",
    "realtime_min_level": "low",
    "realtime_interval_seconds": "60",
    "realtime_quiet_interval_seconds": "60",
    "realtime_quiet_enabled": "0",
    "realtime_quiet_start": "22:00",
    "realtime_quiet_end": "08:00",
    "realtime_last_scan_at": "",
    "agent_enabled": "0",
    "agent_timeout_seconds": "180",
    "chat_archive_enabled": "1",
    "chat_archive_time": "23:30",
    "chat_archive_folder_token": "",
    "chat_archive_bitable_name": "奶茶门店聊天归档",
    "chat_archive_template_name": "",
    "chat_archive_template_markdown": "",
    "chat_archive_template_uploaded_at": "",
    "chat_archive_bitable_app_token": "",
    "chat_archive_bitable_table_id": "",
    "chat_archive_bitable_url": "",
    "chat_archive_last_success_at": "",
}

REALTIME_INTERVAL_MIN_SECONDS = 60
REALTIME_INTERVAL_MAX_SECONDS = 24 * 60 * 60

_ENV_VALUES: dict[str, Callable[[], str]] = {
    "feishu_send_mode": env_feishu_send_mode,
    "feishu_app_id": env_feishu_app_id,
    "feishu_app_secret": env_feishu_app_secret,
    "feishu_chat_id": env_feishu_chat_id,
    "feishu_webhook_url": env_webhook_url,
    "feishu_at_open_id": env_at_open_id,
    "agent_enabled": env_agent_enabled,
    "agent_timeout_seconds": env_agent_timeout_seconds,
}


def ensure_defaults(conn) -> None:
    for key, value in DEFAULTS.items():
        db.execute(
            conn,
            "INSERT INTO app_settings (setting_key, setting_value) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE setting_value = app_settings.setting_value",
            (key, value),
        )
    # 旧版本默认只推中风险及以上；一次性迁移到低风险及以上，之后仍尊重用户在设置页的选择。
    if get_setting(conn, "realtime_min_level_migrated_low", "") != "1":
        if get_setting(conn, "realtime_min_level", "low") == "medium":
            set_setting(conn, "realtime_min_level", "low")
        set_setting(conn, "realtime_min_level_migrated_low", "1")
    conn.commit()


def get_setting(conn, key: str, default: str = "") -> str:
    row = db.fetch_one(conn, "SELECT setting_value FROM app_settings WHERE setting_key = %s", (key,))
    if row and row["setting_value"] is not None:
        return str(row["setting_value"])
    return default


def set_setting(conn, key: str, value: Any) -> None:
    db.execute(
        conn,
        "INSERT INTO app_settings (setting_key, setting_value) VALUES (%s, %s) "
        "ON DUPLICATE KEY UPDATE setting_value = VALUES(setting_value)",
        (key, str(value)),
    )


def get_int_setting(conn, key: str, default: int) -> int:
    raw = get_setting(conn, key, str(default))
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def interval_to_seconds(value: int, unit: str) -> int:
    multiplier = 3600 if unit == "hours" else 60
    seconds = max(1, int(value)) * multiplier
    return max(REALTIME_INTERVAL_MIN_SECONDS, min(REALTIME_INTERVAL_MAX_SECONDS, seconds))


def get_realtime_interval_seconds(conn) -> int:
    seconds = get_int_setting(conn, "realtime_interval_seconds", 60)
    return max(REALTIME_INTERVAL_MIN_SECONDS, min(REALTIME_INTERVAL_MAX_SECONDS, seconds))


def get_realtime_quiet_interval_seconds(conn) -> int:
    seconds = get_int_setting(conn, "realtime_quiet_interval_seconds", 60)
    return max(REALTIME_INTERVAL_MIN_SECONDS, min(REALTIME_INTERVAL_MAX_SECONDS, seconds))


def interval_editor_value(seconds: int) -> tuple[int, str]:
    normalized = max(REALTIME_INTERVAL_MIN_SECONDS, min(REALTIME_INTERVAL_MAX_SECONDS, int(seconds)))
    if normalized % 3600 == 0:
        return normalized // 3600, "hours"
    return max(1, normalized // 60), "minutes"


def format_interval(seconds: int) -> str:
    normalized = max(REALTIME_INTERVAL_MIN_SECONDS, min(REALTIME_INTERVAL_MAX_SECONDS, int(seconds)))
    if normalized % 3600 == 0:
        return f"{normalized // 3600} 小时"
    if normalized % 60 == 0:
        return f"{normalized // 60} 分钟"
    return f"{normalized} 秒"


def _resolve_setting(conn, key: str, fallback: str = "") -> tuple[str, str]:
    env_value = _ENV_VALUES.get(key, lambda: "")()
    db_value = get_setting(conn, key, "").strip()
    if db_value:
        return db_value, "database"
    if env_value:
        return env_value, "environment"
    return fallback, "none"


def _combined_source(sources: list[str]) -> str:
    if "database" in sources:
        return "database"
    if "environment" in sources:
        return "environment"
    return "none"


def get_feishu_send_mode(conn) -> str:
    mode, _ = _resolve_setting(conn, "feishu_send_mode", "auto")
    mode = mode.strip().lower()
    return mode if mode in VALID_SEND_MODES else "auto"


def get_webhook_url(conn) -> str:
    value, _ = _resolve_setting(conn, "feishu_webhook_url", "")
    return value


def webhook_source(conn) -> str:
    _, source = _resolve_setting(conn, "feishu_webhook_url", "")
    return source


def get_at_open_id(conn) -> str:
    value, _ = _resolve_setting(conn, "feishu_at_open_id", "")
    return value


def get_feishu_app_credentials(conn) -> tuple[str, str]:
    app_id, _ = _resolve_setting(conn, "feishu_app_id", "")
    app_secret, _ = _resolve_setting(conn, "feishu_app_secret", "")
    return app_id, app_secret


def get_editable_values(conn) -> dict[str, str]:
    values: dict[str, str] = {}
    for key, fallback in DEFAULTS.items():
        if key in SECRET_KEYS:
            continue
        values[key], _ = _resolve_setting(conn, key, fallback)
    interval_value, interval_unit = interval_editor_value(get_realtime_interval_seconds(conn))
    values["realtime_interval_value"] = str(interval_value)
    values["realtime_interval_unit"] = interval_unit
    quiet_interval_value, quiet_interval_unit = interval_editor_value(
        get_realtime_quiet_interval_seconds(conn)
    )
    values["realtime_quiet_interval_value"] = str(quiet_interval_value)
    values["realtime_quiet_interval_unit"] = quiet_interval_unit
    return values


def _resolve_feishu(conn) -> tuple[dict[str, Any], feishu.FeishuTarget | None]:
    mode = get_feishu_send_mode(conn)
    app_id, app_id_source = _resolve_setting(conn, "feishu_app_id", "")
    app_secret, app_secret_source = _resolve_setting(conn, "feishu_app_secret", "")
    chat_id, chat_id_source = _resolve_setting(conn, "feishu_chat_id", "")
    webhook_url, webhook_source_value = _resolve_setting(conn, "feishu_webhook_url", "")

    missing_app = [
        label
        for label, value in (
            ("App ID", app_id),
            ("App Secret", app_secret),
            ("chat_id", chat_id),
        )
        if not value
    ]
    app_configured = not missing_app
    webhook_configured = bool(webhook_url)
    app_partial = bool(app_id or app_secret or chat_id)
    error: str | None = None
    target: feishu.FeishuTarget | None = None

    if mode == "app":
        if app_configured:
            target = feishu.FeishuTarget(
                mode="app",
                app_id=app_id,
                app_secret=app_secret,
                chat_id=chat_id,
            )
        else:
            error = "飞书应用机器人配置不完整，请填写：" + "、".join(missing_app)
    elif mode == "webhook":
        if webhook_configured:
            target = feishu.FeishuTarget(mode="webhook", webhook_url=webhook_url)
        else:
            error = "已选择 Webhook 模式，但尚未配置群自定义机器人 Webhook"
    else:
        if app_configured:
            target = feishu.FeishuTarget(
                mode="app",
                app_id=app_id,
                app_secret=app_secret,
                chat_id=chat_id,
            )
        elif webhook_configured:
            target = feishu.FeishuTarget(mode="webhook", webhook_url=webhook_url)
        elif app_partial:
            error = "飞书应用机器人配置不完整，请填写：" + "、".join(missing_app)

    app_source = _combined_source([app_id_source, app_secret_source, chat_id_source])
    if target is not None:
        source = app_source if target.mode == "app" else webhook_source_value
    else:
        source = _combined_source([app_source, webhook_source_value])
    status: dict[str, Any] = {
        "mode": mode,
        "mode_label": {
            "auto": "自动（应用机器人优先）",
            "app": "飞书应用机器人",
            "webhook": "群自定义机器人 Webhook",
        }[mode],
        "app_id": app_id,
        "chat_id": chat_id,
        "app_id_configured": bool(app_id),
        "app_secret_configured": bool(app_secret),
        "chat_id_configured": bool(chat_id),
        "app_configured": app_configured,
        "app_missing": missing_app,
        "app_source": app_source,
        "webhook_configured": webhook_configured,
        "webhook_source": webhook_source_value,
        "source": source,
        "configured": target is not None,
        "target_mode": target.mode if target else "",
        "label": target.label if target else "未配置",
        "error": error,
    }
    return status, target


def _read_codex_model_config() -> dict[str, Any]:
    codex_home = Path(env_codex_home()).expanduser()
    config_path = codex_home / "config.toml"
    result: dict[str, Any] = {
        "codex_home": str(codex_home),
        "config_path": str(config_path),
        "exists": config_path.is_file(),
        "digest": "",
        "model": "",
        "model_provider": "",
        "model_reasoning_effort": "",
        "error": "",
    }
    if not config_path.is_file():
        return result
    try:
        raw = config_path.read_bytes()
        data = tomllib.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        result["error"] = f"模型配置无法读取：{exc}"
        return result
    result["digest"] = hashlib.sha256(raw).hexdigest()
    result["model"] = str(data.get("model") or "").strip()
    result["model_provider"] = str(data.get("model_provider") or "").strip()
    result["model_reasoning_effort"] = str(data.get("model_reasoning_effort") or "").strip()
    return result


def get_agent_config(conn) -> dict[str, Any]:
    enabled_raw, enabled_source = _resolve_setting(conn, "agent_enabled", "0")
    timeout_raw, timeout_source = _resolve_setting(conn, "agent_timeout_seconds", "180")
    try:
        timeout_seconds = max(30, min(900, int(timeout_raw)))
    except (TypeError, ValueError):
        timeout_seconds = 180
    codex_bin = env_codex_bin()
    resolved_bin = shutil.which(codex_bin) or (codex_bin if Path(codex_bin).is_file() else "")
    workspace = Path(env_codex_workspace()).expanduser()
    schema_path = workspace / "contracts" / "push-insight.schema.json"
    memory_dir = Path(env_codex_memory_dir()).expanduser()
    model_config = _read_codex_model_config()
    enabled = str(enabled_raw).strip().lower() not in {"0", "false", "off", "no"}
    configured = bool(
        resolved_bin
        and workspace.is_dir()
        and schema_path.is_file()
        and not model_config["error"]
    )
    model_source = "模型配置文件" if model_config["exists"] else "系统默认配置"
    return {
        "enabled": enabled,
        "configured": configured,
        "model": model_config["model"],
        "model_provider": model_config["model_provider"],
        "model_reasoning_effort": model_config["model_reasoning_effort"],
        "model_source": model_source,
        "codex_home": model_config["codex_home"],
        "codex_config_path": model_config["config_path"],
        "codex_config_exists": model_config["exists"],
        "codex_config_digest": model_config["digest"],
        "codex_config_error": model_config["error"],
        "timeout_seconds": timeout_seconds,
        "codex_bin": resolved_bin,
        "workspace": str(workspace),
        "schema_path": str(schema_path),
        "memory_dir": str(memory_dir),
        "task_dir": str(workspace / "runtime" / "tasks"),
        "sandbox": env_codex_sandbox(),
        "source": _combined_source([enabled_source, timeout_source]) + "+model-config",
    }


def get_agent_status(conn) -> dict[str, Any]:
    config = get_agent_config(conn)
    error = ""
    if not config["enabled"]:
        error = "AI 分析服务已停用，推送将使用规则建议。"
    elif config["codex_config_error"]:
        error = config["codex_config_error"]
    elif not config["codex_bin"]:
        error = "未找到 AI 分析引擎，请检查运行环境配置。"
    elif not Path(config["workspace"]).is_dir():
        error = "分析工作区不存在，请检查运行环境配置。"
    elif not Path(config["schema_path"]).is_file():
        error = "AI 输出 Schema 不存在，请检查 contracts/push-insight.schema.json。"
    return {
        "enabled": config["enabled"],
        "configured": config["configured"],
        "model": config["model"],
        "model_provider": config["model_provider"],
        "model_reasoning_effort": config["model_reasoning_effort"],
        "model_source": config["model_source"],
        "codex_home": config["codex_home"],
        "codex_config_path": config["codex_config_path"],
        "codex_config_exists": config["codex_config_exists"],
        "timeout_seconds": config["timeout_seconds"],
        "codex_bin": config["codex_bin"],
        "workspace": config["workspace"],
        "memory_dir": config["memory_dir"],
        "sandbox": config["sandbox"],
        "source": config["source"],
        "error": error,
    }


def get_feishu_status(conn) -> dict[str, Any]:
    status, _ = _resolve_feishu(conn)
    return status


def get_feishu_target(conn) -> feishu.FeishuTarget | None:
    status, target = _resolve_feishu(conn)
    if status["error"]:
        raise feishu.FeishuError(str(status["error"]))
    return target
