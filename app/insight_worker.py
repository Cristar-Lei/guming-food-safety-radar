from __future__ import annotations

import logging
import os
import threading
from datetime import datetime
from typing import Any

from . import agent, db, regions, risk_agent, settings
from .config import APP_TIMEZONE


logger = logging.getLogger(__name__)


class InsightWorker:
    """持续为所有非正常风险记录补齐 AI 建议，风险面板只负责展示。"""

    def __init__(self, interval_seconds: int | None = None, max_groups_per_tick: int | None = None) -> None:
        self.interval_seconds = max(
            5,
            int(interval_seconds or os.getenv("AI_INSIGHT_INTERVAL_SECONDS", "30")),
        )
        self.max_groups_per_tick = max(
            1,
            int(max_groups_per_tick or os.getenv("AI_INSIGHT_MAX_GROUPS_PER_TICK", "2")),
        )
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_tick_at: datetime | None = None
        self.last_error: str | None = None
        self.last_generated = 0
        self.pending = 0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="insight-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
                self.last_error = None
            except Exception as exc:  # noqa: BLE001 - worker must keep running
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.exception("insight_worker_tick_failed")
            self._stop.wait(self.interval_seconds)

    def tick(self) -> int:
        conn = db.connect()
        try:
            config = settings.get_agent_config(conn)
            assistant_ready = bool(config.get("enabled") and config.get("configured"))
            rows = _missing_rows(conn, retry_fallback=assistant_ready)
            self.pending = len(rows)

            groups = _group_rows(rows)
            generated = 0
            limit = self.max_groups_per_tick if assistant_ready else len(groups)
            for group in groups[:limit]:
                risks = risk_agent.load_risks_by_ids(conn, group["risk_ids"])
                if not risks:
                    continue
                date = group["score_date"]
                insight = agent.enrich(
                    conn,
                    risks,
                    date,
                    kind="realtime",
                    region=group["region_label"],
                )
                for risk in risks:
                    risk_agent.save_ai_insight(
                        conn,
                        risk.store_id,
                        risk.report_date,
                        insight.advice_by_store.get(risk.store_id),
                        insight.analysis_by_store.get(risk.store_id, ""),
                        insight.region_summary,
                        insight.source,
                        "realtime",
                        risk.level,
                        risk.score,
                    )
                conn.commit()
                generated += len(risks)
                logger.info(
                    "insight_worker_generated date=%s region=%s stores=%s source=%s",
                    date,
                    group["region_label"],
                    len(risks),
                    insight.source,
                )
            self.last_generated = generated
            self.last_tick_at = datetime.now(APP_TIMEZONE)
            return generated
        finally:
            conn.close()

    def status(self) -> dict[str, Any]:
        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "interval_seconds": self.interval_seconds,
            "last_tick_at": self.last_tick_at.isoformat() if self.last_tick_at else None,
            "last_error": self.last_error,
            "last_generated": self.last_generated,
            "pending": self.pending,
        }


def _missing_rows(conn, retry_fallback: bool = True) -> list[dict[str, Any]]:
    retry_clause = ""
    if retry_fallback:
        retry_clause = (
            " OR (rs.ai_source <> 'ai' AND (rs.ai_updated_at IS NULL "
            "     OR rs.ai_updated_at < NOW() - INTERVAL 10 MINUTE))"
        )
    sql = (
        "SELECT rs.id, rs.store_id, rs.score_date, rs.level, rs.score, s.region "
        "FROM risk_scores rs JOIN stores s ON s.id = rs.store_id "
        "WHERE s.status = 'active' AND rs.level <> 'normal' AND ("
        " rs.ai_suggestions IS NULL OR JSON_LENGTH(rs.ai_suggestions) = 0"
        " OR rs.ai_analysis IS NULL OR rs.ai_analysis = ''"
        " OR rs.ai_level <> rs.level OR rs.ai_score IS NULL OR rs.ai_score <> rs.score"
        " OR rs.ai_kind <> 'realtime'"
        + retry_clause
        + ") "
        "ORDER BY rs.score_date DESC, rs.score DESC, rs.id ASC LIMIT 500"
    )
    return db.fetch_all(conn, sql)


def _group_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[Any, str], dict[str, Any]] = {}
    for row in rows:
        label = str(row.get("region") or "")
        region_label = regions.city_display_name(label) or label or "未分区"
        key = (row["score_date"], region_label)
        group = grouped.setdefault(
            key,
            {
                "score_date": row["score_date"],
                "region_label": region_label,
                "risk_ids": [],
            },
        )
        group["risk_ids"].append(int(row["id"]))
    return list(grouped.values())
