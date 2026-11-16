"""One social fetch at a time per platform, so bursts queue instead of piling up."""
from __future__ import annotations

import asyncio

_gates: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Lock]] = {}


def fetch_gate(platform: str) -> asyncio.Lock:
    """Return the platform's lock for the running event loop.

    Waiting happens on the event loop and does not occupy a worker thread.
    Media downloads go to CDNs and stay outside the gate.
    """
    loop = asyncio.get_running_loop()
    entry = _gates.get(platform)
    if entry is None or entry[0] is not loop:
        entry = _gates[platform] = (loop, asyncio.Lock())
    return entry[1]
