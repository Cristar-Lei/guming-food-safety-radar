from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo


APP_TIMEZONE_NAME = os.getenv("APP_TIMEZONE", "Asia/Shanghai")
APP_TIMEZONE = ZoneInfo(APP_TIMEZONE_NAME)
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _env_date(name: str, default: date) -> date:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"{name} 必须是 YYYY-MM-DD 格式") from exc


SIMULATION_RADIUS_DAYS = max(
    0,
    int(os.getenv("SIMULATION_RADIUS_DAYS", "5") or 5),
)


def simulation_window(now: datetime | date | None = None) -> tuple[date, date]:
    if isinstance(now, datetime):
        center = now.astimezone(APP_TIMEZONE).date()
    elif isinstance(now, date):
        center = now
    else:
        center = datetime.now(APP_TIMEZONE).date()
    start = center - timedelta(days=SIMULATION_RADIUS_DAYS)
    end = center + timedelta(days=SIMULATION_RADIUS_DAYS)
    configured_start = os.getenv("SIMULATION_START_DATE", "").strip()
    configured_end = os.getenv("SIMULATION_END_DATE", "").strip()
    if configured_start or configured_end:
        start = _env_date("SIMULATION_START_DATE", start)
        end = _env_date("SIMULATION_END_DATE", end)
    if end < start:
        raise ValueError("SIMULATION_END_DATE 不能早于 SIMULATION_START_DATE")
    return start, end


SIMULATION_START_DATE, SIMULATION_END_DATE = simulation_window()


def project_root() -> Path:
    return PROJECT_ROOT


def db_config() -> dict[str, object]:
    return {
        "host": os.getenv("DB_HOST", "127.0.0.1"),
        "port": int(os.getenv("DB_PORT", "3306")),
        "user": os.getenv("DB_USER", "guming"),
        "password": os.getenv("DB_PASSWORD", "change-me-db"),
        "database": os.getenv("DB_NAME", "guming_radar"),
        "charset": "utf8mb4",
        "connect_timeout": 10,
    }


def app_secret_key() -> str:
    return os.getenv("APP_SECRET_KEY", "change-me-app-secret")


def env_webhook_url() -> str:
    return os.getenv("FEISHU_WEBHOOK_URL", "").strip()


def env_at_open_id() -> str:
    return os.getenv("FEISHU_AT_OPEN_ID", "").strip()


def env_feishu_send_mode() -> str:
    return os.getenv("FEISHU_SEND_MODE", "").strip().lower()


def env_feishu_app_id() -> str:
    return os.getenv("FEISHU_APP_ID", "").strip()


def env_feishu_app_secret() -> str:
    return os.getenv("FEISHU_APP_SECRET", "").strip()


def env_feishu_chat_id() -> str:
    return os.getenv("FEISHU_CHAT_ID", "").strip()


def feishu_open_api_base() -> str:
    return os.getenv("FEISHU_OPEN_API_BASE", "https://open.feishu.cn").strip().rstrip("/")


def env_agent_enabled() -> str:
    # 本地 Demo 默认关闭外部分析；没有模型凭据时直接使用规则建议。
    return os.getenv("AGENT_ENABLED", "0").strip().lower()


def env_agent_timeout_seconds() -> str:
    return os.getenv("CODEX_TIMEOUT_SECONDS", "").strip()


def env_codex_bin() -> str:
    return os.getenv("CODEX_BIN", "codex").strip()


def env_codex_home() -> str:
    configured = os.getenv("CODEX_HOME", "").strip()
    return configured or str(Path.home() / ".codex")


def env_codex_workspace() -> str:
    return os.getenv("CODEX_WORKSPACE", str(PROJECT_ROOT)).strip()


def env_codex_memory_dir() -> str:
    return os.getenv("AGENT_MEMORY_DIR", str(PROJECT_ROOT / "runtime" / "memory")).strip()


def env_codex_extra_args() -> str:
    return os.getenv("CODEX_EXTRA_ARGS", "").strip()


def env_codex_sandbox() -> str:
    return os.getenv("CODEX_SANDBOX", "read-only").strip() or "read-only"
