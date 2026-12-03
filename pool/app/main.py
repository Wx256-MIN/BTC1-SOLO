"""Entrypoint for Bitcoin Purity Mining Pool (Stratum V1 + Dashboard)."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys

from .storage import PoolStore
from .stratum import StratumPoolServer
from .web import PoolWebServer

logging.basicConfig(
    level=os.environ.get("POOL_LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
LOG = logging.getLogger("btc1pool")


async def run_pool() -> None:
    data_dir = os.environ.get("POOL_DATA_DIR", "/data")
    web_port = int(os.environ.get("POOL_WEB_PORT", "21001"))

    store = PoolStore(data_dir=data_dir)
    pool = StratumPoolServer(store)
    loop = asyncio.get_running_loop()
    web = PoolWebServer(store=store, pool=pool, loop=loop, port=web_port)

    await pool.start()
    web.start()
    LOG.info("Dashboard listening on 0.0.0.0:%s", web_port)

    stop_event = asyncio.Event()

    def _request_stop() -> None:
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _request_stop)
        except NotImplementedError:
            pass

    try:
        await stop_event.wait()
    finally:
        LOG.info("Shutting down pool...")
        web.stop()
        await pool.stop()
        store.close()


def main() -> int:
    try:
        asyncio.run(run_pool())
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
