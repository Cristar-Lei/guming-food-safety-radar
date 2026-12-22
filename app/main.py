from __future__ import annotations

import atexit
import logging
import os

from . import alert_closures, db, risk_agent, seed, settings
from .insight_worker import InsightWorker
from .scheduler import Scheduler, ensure_default_schedule
from .simulator import Simulator
from .web import create_app


logger = logging.getLogger(__name__)


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logger.info("starting guming food safety radar")
    db.wait_for_db()
    db.init_db()

    simulator = Simulator()
    conn = db.connect()
    try:
        db.execute(
            conn,
            "UPDATE push_runs SET status = 'failed', error = COALESCE(error, '进程重启，运行中断'), "
            "finished_at = NOW() WHERE status = 'running'",
        )
        settings.ensure_defaults(conn)
        seed_result = seed.ensure_seed()
        alert_closures.seed_mock_closures(conn)
        ensure_default_schedule(conn)
    finally:
        conn.close()

    if simulator.enabled:
        try:
            simulator.prepare()
        except Exception:  # noqa: BLE001 - the simulator thread will retry
            logger.exception("data simulator startup prepare failed")

    conn = db.connect()
    try:
        report_date, risks = risk_agent.analyze_all(conn)
    finally:
        conn.close()

    logger.info("seed_result=%s report_date=%s analyzed_stores=%s", seed_result, report_date, len(risks))

    scheduler = Scheduler(interval_seconds=int(os.getenv("SCHEDULER_INTERVAL_SECONDS", "5")))
    insight_worker = InsightWorker()
    app = create_app()
    app.extensions["scheduler"] = scheduler
    app.extensions["simulator"] = simulator
    app.extensions["insight_worker"] = insight_worker
    scheduler.start()
    simulator.start()
    insight_worker.start()
    atexit.register(scheduler.stop)
    atexit.register(simulator.stop)
    atexit.register(insight_worker.stop)

    host = os.getenv("APP_HOST", "0.0.0.0")
    port = int(os.getenv("APP_PORT", "8080"))
    try:
        app.run(host=host, port=port, threaded=True, use_reloader=False)
    finally:
        insight_worker.stop()
        simulator.stop()
        scheduler.stop()


if __name__ == "__main__":
    main()
