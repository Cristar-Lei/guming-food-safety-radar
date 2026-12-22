from __future__ import annotations

import argparse
import time

from app import db
from app.simulator import Simulator, simulator_interval_seconds


def main() -> None:
    parser = argparse.ArgumentParser(description="向 MySQL 持续写入带时间戳的模拟门店数据")
    parser.add_argument("--once", action="store_true", help="只回填并写入一次后退出")
    parser.add_argument("--skip-prepare", action="store_true", help="跳过未来数据清理与启动回填")
    parser.add_argument(
        "--interval",
        type=int,
        default=simulator_interval_seconds(),
        help="持续写入间隔秒数，默认读取 SIMULATOR_INTERVAL_SECONDS",
    )
    args = parser.parse_args()

    db.wait_for_db()
    simulator = Simulator(interval_seconds=args.interval, enabled=True)
    if not args.skip_prepare:
        print({"prepare": simulator.prepare()})
    if args.once:
        print(simulator.tick())
        return

    try:
        while True:
            try:
                print(simulator.tick())
            except Exception as exc:  # noqa: BLE001 - local CLI should keep running
                print({"error": f"{type(exc).__name__}: {exc}"})
            time.sleep(simulator.interval_seconds)
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
