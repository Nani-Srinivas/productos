"""Standalone worker process:  python -m app.workers.runner"""
from __future__ import annotations

import asyncio
import signal

from .. import observability
from ..agents import checkpointer
from ..db import dispose
from . import handlers  # noqa: F401  (registers handlers)
from .queue import worker_loop
from .scheduler import scheduler_loop


async def main() -> None:
    observability.configure()
    await checkpointer.init()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    await asyncio.gather(worker_loop(stop), scheduler_loop(stop))
    await checkpointer.close()
    await dispose()


if __name__ == "__main__":
    asyncio.run(main())
