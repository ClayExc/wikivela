"""可选独立 Worker 进程入口：python -m backend.jobs.worker（N62/N66）。"""

from __future__ import annotations

import argparse
import os
import signal
import time

from backend.agents.schema import init_agents_schema
from backend.core.deps import build_container
from backend.integrations.schema import init_integrations_schema
from backend.jobs.queue import JobQueueService
from backend.jobs.schema import init_jobs_schema


def main() -> None:
    parser = argparse.ArgumentParser(description="WikiVela 持久任务队列 Worker")
    parser.add_argument("--interval", type=float, default=2.0, help="轮询间隔秒数")
    parser.add_argument("--once", action="store_true", help="仅处理当前到期队列后退出")
    args = parser.parse_args()

    container = build_container()
    init_agents_schema(container.db)
    init_integrations_schema(container.db)
    init_jobs_schema(container.db)
    queue = JobQueueService(container)
    worker_id = f"worker-{os.getpid()}"

    stopping = False

    def _stop(_sig, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    while not stopping:
        ran = queue.process_one(worker_id=worker_id)
        if args.once and not ran:
            break
        if not ran:
            time.sleep(max(0.5, args.interval))


if __name__ == "__main__":
    main()
