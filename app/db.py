from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

import pymysql
from pymysql.cursors import DictCursor

from .config import db_config


SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schema.sql"
MIGRATIONS_PATH = Path(__file__).resolve().parent.parent / "migrations"


def connect() -> pymysql.connections.Connection:
    cfg = db_config()
    return pymysql.connect(
        host=str(cfg["host"]),
        port=int(cfg["port"]),
        user=str(cfg["user"]),
        password=str(cfg["password"]),
        database=str(cfg["database"]),
        charset=str(cfg["charset"]),
        connect_timeout=int(cfg["connect_timeout"]),
        cursorclass=DictCursor,
        autocommit=False,
        init_command="SET time_zone = '+08:00'",
    )


def wait_for_db(attempts: int = 60, delay_seconds: float = 2.0) -> None:
    last_error: Exception | None = None
    for _ in range(attempts):
        try:
            conn = connect()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                    cur.fetchone()
            finally:
                conn.close()
            return
        except Exception as exc:  # noqa: BLE001 - startup retry needs the original error
            last_error = exc
            time.sleep(delay_seconds)
    raise RuntimeError(f"MySQL 在等待后仍不可用: {last_error}") from last_error


def init_db() -> None:
    statements = [part.strip() for part in SCHEMA_PATH.read_text(encoding="utf-8").split(";")]
    conn = connect()
    try:
        with conn.cursor() as cur:
            for statement in statements:
                if statement:
                    cur.execute(statement)
            for migration in sorted(MIGRATIONS_PATH.glob("*.sql")):
                for statement in migration.read_text(encoding="utf-8").split(";"):
                    if statement.strip():
                        cur.execute(statement)
            cur.execute(
                "SELECT COLUMN_TYPE FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'risk_scores' AND COLUMN_NAME = 'level'"
            )
            column = cur.fetchone()
            column_type = str(next(iter(column.values()), "") if column else "")
            if column_type and "normal" not in column_type:
                cur.execute(
                    "ALTER TABLE risk_scores MODIFY level "
                    "ENUM('normal', 'low', 'medium', 'high', 'severe') NOT NULL"
                )
            cur.execute(
                "SELECT COLUMN_TYPE FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'realtime_alerts' AND COLUMN_NAME = 'level'"
            )
            column = cur.fetchone()
            column_type = str(next(iter(column.values()), "") if column else "")
            if column_type and "low" not in column_type:
                cur.execute(
                    "ALTER TABLE realtime_alerts MODIFY level "
                    "ENUM('low', 'medium', 'high', 'severe') NOT NULL"
                )
            cur.execute(
                "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'risk_scores'"
            )
            existing_columns = {
                str(next(iter(row.values()), "")).lower()
                for row in cur.fetchall()
            }
            ai_columns = {
                "ai_suggestions": "JSON NULL",
                "ai_analysis": "TEXT NULL",
                "ai_summary": "TEXT NULL",
                "ai_source": "VARCHAR(32) NOT NULL DEFAULT ''",
                "ai_kind": "VARCHAR(16) NOT NULL DEFAULT ''",
                "ai_level": "VARCHAR(16) NOT NULL DEFAULT ''",
                "ai_score": "INT NULL",
                "ai_updated_at": "DATETIME NULL",
            }
            for name, definition in ai_columns.items():
                if name not in existing_columns:
                    cur.execute(f"ALTER TABLE risk_scores ADD COLUMN `{name}` {definition}")
            cur.execute(
                "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'push_runs'"
            )
            push_run_columns = {
                str(next(iter(row.values()), "")).lower()
                for row in cur.fetchall()
            }
            if "attempts" not in push_run_columns:
                cur.execute(
                    "ALTER TABLE push_runs ADD COLUMN attempts INT NOT NULL DEFAULT 1 AFTER status"
                )
            cur.execute(
                "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_archive_runs'"
            )
            archive_columns = {
                str(next(iter(row.values()), "")).lower()
                for row in cur.fetchall()
            }
            if "attempts" not in archive_columns:
                cur.execute(
                    "ALTER TABLE chat_archive_runs ADD COLUMN attempts INT NOT NULL DEFAULT 1 AFTER status"
                )
        conn.commit()
    finally:
        conn.close()


def fetch_all(conn: pymysql.connections.Connection, sql: str, params: Sequence[Any] | None = None) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        return list(cur.fetchall())


def fetch_one(conn: pymysql.connections.Connection, sql: str, params: Sequence[Any] | None = None) -> dict[str, Any] | None:
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        return cur.fetchone()


def execute(conn: pymysql.connections.Connection, sql: str, params: Sequence[Any] | None = None) -> tuple[int, int]:
    with conn.cursor() as cur:
        rowcount = cur.execute(sql, params or ())
        return int(cur.lastrowid or 0), int(rowcount)


def execute_many(conn: pymysql.connections.Connection, sql: str, rows: Iterable[Sequence[Any]]) -> int:
    with conn.cursor() as cur:
        return int(cur.executemany(sql, list(rows)))


def insert_rows(
    conn: pymysql.connections.Connection,
    table: str,
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    chunk_size: int = 1500,
) -> int:
    if not rows:
        return 0
    column_sql = ", ".join(f"`{column}`" for column in columns)
    row_sql = "(" + ", ".join(["%s"] * len(columns)) + ")"
    total = 0
    with conn.cursor() as cur:
        for start in range(0, len(rows), chunk_size):
            chunk = rows[start : start + chunk_size]
            placeholders = ", ".join([row_sql] * len(chunk))
            params = [value for row in chunk for value in row]
            total += int(cur.execute(f"INSERT INTO `{table}` ({column_sql}) VALUES {placeholders}", params))
    return total


def insert_rows_ignore(
    conn: pymysql.connections.Connection,
    table: str,
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    chunk_size: int = 1500,
) -> int:
    """批量插入；命中唯一键时忽略，适合可重复执行的数据采集写入。"""
    if not rows:
        return 0
    column_sql = ", ".join(f"`{column}`" for column in columns)
    row_sql = "(" + ", ".join(["%s"] * len(columns)) + ")"
    total = 0
    with conn.cursor() as cur:
        for start in range(0, len(rows), chunk_size):
            chunk = rows[start : start + chunk_size]
            placeholders = ", ".join([row_sql] * len(chunk))
            params = [value for row in chunk for value in row]
            total += int(cur.execute(f"INSERT IGNORE INTO `{table}` ({column_sql}) VALUES {placeholders}", params))
    return total


def scalar(conn: pymysql.connections.Connection, sql: str, params: Sequence[Any] | None = None) -> Any:
    row = fetch_one(conn, sql, params)
    if not row:
        return None
    return next(iter(row.values()))


@contextmanager
def transaction() -> Iterator[pymysql.connections.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
