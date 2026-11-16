"""Run the blocking summary/DeepFaker/settings repositories off the event loop."""
from __future__ import annotations

import asyncio
import functools
import logging
from concurrent.futures import ThreadPoolExecutor

logger = logging.getLogger("discord_digest_bot")

DB_CALL_TIMEOUT_SECONDS = 10.0
# Client-side TCP keepalive: a dead PostgreSQL connection fails in about a minute
# instead of waiting for the operating system's default timeout.
POSTGRES_KEEPALIVE_OPTIONS = {"keepalives": 1, "keepalives_idle": 30,
                              "keepalives_interval": 10, "keepalives_count": 3}

# One dedicated thread keeps a stuck DB call from exhausting the shared
# ``asyncio.to_thread`` pool, which also serves DNS lookups and social fetches.
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bot-db")


def synchronized(method):
    """Serialize a repository method on the instance's ``_lock``."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapper


async def run_db_call(operation, *args, timeout: float = DB_CALL_TIMEOUT_SECONDS, **kwargs):
    """Await one blocking repository call; raises ``asyncio.TimeoutError`` when it is slow.

    A queued call that has not started is cancelled by the timeout. A call that is
    already running finishes in the background, so a timeout never proves it failed.
    """
    loop = asyncio.get_running_loop()
    future = loop.run_in_executor(_executor, functools.partial(operation, *args, **kwargs))
    return await asyncio.wait_for(future, timeout)


async def write_db(operation, *args, timeout: float = DB_CALL_TIMEOUT_SECONDS, **kwargs) -> bool:
    """Blocking write off the event loop; a timeout is logged and reported as not saved."""
    try:
        return bool(await run_db_call(operation, *args, timeout=timeout, **kwargs))
    except asyncio.TimeoutError:
        logger.warning("DB write timed out after %ss; outcome unknown: operation=%s",
                       timeout, getattr(operation, "__name__", "unknown"))
        return False
