import logging
import time

import httpx

from modelforge_runtime_worker.settings import RuntimeWorkerSettings
from modelforge_runtime_worker.worker import RuntimeWorker


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = RuntimeWorkerSettings()
    worker = RuntimeWorker(settings)
    backoff = 1
    try:
        while True:
            try:
                worked = worker.run_once()
                backoff = 1
                time.sleep(0.1 if worked else settings.idle_retry_seconds)
            except (httpx.HTTPError, OSError, RuntimeError, ValueError):
                logging.warning("runtime probe poll failed; retrying")
                time.sleep(backoff)
                backoff = min(backoff * 2, settings.max_backoff_seconds)
    finally:
        worker.close()


if __name__ == "__main__":
    main()
