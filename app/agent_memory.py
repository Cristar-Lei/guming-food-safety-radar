from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any


_LOCK = threading.Lock()
_DEFAULT_RETENTION = 500
_DEFAULT_READ_LIMIT = 5


def _memory_file(memory_dir: str | os.PathLike[str]) -> Path:
    return Path(memory_dir).expanduser() / "agent_events.jsonl"


def read_recent(
    memory_dir: str | os.PathLike[str],
    region: str,
    limit: int = _DEFAULT_READ_LIMIT,
    max_scan: int = _DEFAULT_RETENTION,
) -> list[dict[str, Any]]:
    path = _memory_file(memory_dir)
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    records: list[dict[str, Any]] = []
    for line in lines[-max_scan:]:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and str(record.get("region") or "") == region:
            records.append(record)
    return records[-max(0, int(limit)) :]


def append(
    memory_dir: str | os.PathLike[str],
    record: dict[str, Any],
    retention: int = _DEFAULT_RETENTION,
) -> None:
    path = _memory_file(memory_dir)
    payload = dict(record)
    payload.setdefault("recorded_at", datetime.now().astimezone().isoformat(timespec="seconds"))
    line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        lines: list[str] = []
        if path.is_file():
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                lines = []
        lines = [item for item in lines if item.strip()]
        lines.append(line)
        if len(lines) > max(1, int(retention)):
            lines = lines[-max(1, int(retention)) :]
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(temp, path)
