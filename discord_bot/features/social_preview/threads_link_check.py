"""Offline plausibility checks for Threads links after a preview has already failed.

A Threads post code is the Instagram media ID written in base64url (A-Z a-z 0-9 - _,
most significant digit first). The ID packs, from the high bits down, 41 bits of
milliseconds since the Instagram epoch, a 13-bit shard ID and a 10-bit sequence, so the
code decodes to the post's creation time. This layout is public knowledge but not an
official contract: the result is only used to word the failure reply, never to skip or
block a fetch.
"""
from __future__ import annotations

import time
from typing import Optional
from urllib.parse import urlparse

from .threads_fetch import THREADS_RE, ThreadsPost, _strip_tracking_query

CODE_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
EXPECTED_CODE_LENGTH = 11
INSTAGRAM_ID_EPOCH_MS = 1314220021721
TIMESTAMP_SHIFT = 23
# Threads launched on 2023-07-05; start a few days early so clock or launch-day
# test posts never count as a typo.
THREADS_LAUNCH_MS = 1688169600000  # 2023-07-01T00:00:00Z
FUTURE_TOLERANCE_MS = 24 * 60 * 60 * 1000


def post_code_check(code: str, *, now_ms: Optional[int] = None) -> Optional[str]:
    """Return a fixed reason when ``code`` cannot be a Threads post code, else ``None``."""
    if len(code) != EXPECTED_CODE_LENGTH:
        return "code_length"
    value = 0
    for char in code:
        index = CODE_ALPHABET.find(char)
        if index < 0:
            return "code_charset"
        value = value * 64 + index
    created_ms = (value >> TIMESTAMP_SHIFT) + INSTAGRAM_ID_EPOCH_MS
    if created_ms < THREADS_LAUNCH_MS:
        return "code_time_past"
    now = int(time.time() * 1000) if now_ms is None else now_ms
    if created_ms > now + FUTURE_TOLERANCE_MS:
        return "code_time_future"
    return None


def suspected_typo(url: str, post: ThreadsPost, *, now_ms: Optional[int] = None) -> Optional[dict]:
    """Botlog details when a failed fetch looks like a mistyped link, else ``None``.

    Call only after the fetch failed. A post URL is judged by its code; a share link
    by Threads answering the mobile request with a plain page instead of a redirect.
    """
    try:
        clean = _strip_tracking_query(url)
    except ValueError:
        return None
    if THREADS_RE.fullmatch(clean):
        code = urlparse(clean).path.rstrip("/").rsplit("/", 1)[-1]
        reason = post_code_check(code, now_ms=now_ms)
        return {"link_check": reason, "code_length": len(code)} if reason else None
    if post.preview_error == "share_unresolved" and post.debug.get("share_outcome") == "share_page":
        return {"link_check": "share_page"}
    return None
