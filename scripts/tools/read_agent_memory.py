#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import agent_memory  # noqa: E402
from app.config import PROJECT_ROOT  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="读取区域近期 Agent 记忆")
    parser.add_argument("--region", required=True)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--memory-dir", default=os.getenv("AGENT_MEMORY_DIR", str(PROJECT_ROOT / "runtime" / "memory")))
    args = parser.parse_args()
    print(json.dumps(agent_memory.read_recent(args.memory_dir, args.region, args.limit), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
