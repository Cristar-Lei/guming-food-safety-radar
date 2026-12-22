#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import agent, db, recipients, risk_agent  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="调用 Codex Agent 分析单个区域")
    parser.add_argument("--region", required=True, help="区域群昵称或区域标签")
    parser.add_argument("--date", default="", help="报告日期 YYYY-MM-DD；留空使用最新数据日期")
    parser.add_argument("--kind", default="daily", choices=("daily", "realtime"))
    args = parser.parse_args()

    conn = db.connect()
    try:
        report_date, all_risks = risk_agent.analyze_all(conn, args.date or None)
        groups = recipients.group_risks(conn, all_risks)
        group = next(
            (
                item
                for item in groups
                if args.region in {item.display_name, item.region}
                or args.region in item.region
                or args.region in item.display_name
            ),
            None,
        )
        if group is None:
            raise SystemExit(f"未找到区域：{args.region}")
        insight = agent.enrich(conn, group.risks, report_date, args.kind, group.display_name)
        print(json.dumps(asdict(insight), ensure_ascii=False, indent=2))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
