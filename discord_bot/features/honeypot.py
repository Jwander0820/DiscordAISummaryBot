from __future__ import annotations

import asyncio
import logging

from ..db.honeypot_repository import HoneypotRepository, HoneypotSettings
from ..db.worker import run_db_call

logger = logging.getLogger("discord_digest_bot")


class HoneypotService:
    def __init__(self, repository: HoneypotRepository):
        self.repository = repository
        self._enabled: dict[int, HoneypotSettings] = {}
        self._lock = asyncio.Lock()
        self._recovery: asyncio.Task | None = None

    def match(self, guild_id: int, channel_id: int) -> HoneypotSettings | None:
        settings = self._enabled.get(guild_id)
        if settings is not None and settings.trap_channel_id == channel_id:
            return settings
        return None

    async def start(self) -> None:
        if not await self._reload():
            self._schedule_recovery()

    async def _reload(self) -> bool:
        async with self._lock:
            try:
                self._enabled = await run_db_call(self.repository.load_enabled)
            except Exception as exc:
                logger.warning("誘捕禁言設定載入失敗 (%s)", type(exc).__name__)
                return False
        return True

    def _schedule_recovery(self) -> None:
        if self._recovery is None or self._recovery.done():
            self._recovery = asyncio.create_task(self._recover())

    async def _recover(self) -> None:
        while True:
            await asyncio.sleep(self.repository.retry_interval_seconds)
            if await self._reload():
                return

    async def close(self) -> None:
        if self._recovery is not None:
            self._recovery.cancel()
            await asyncio.gather(self._recovery, return_exceptions=True)
        await run_db_call(self.repository.close)
        self._enabled.clear()

    async def read(self, guild_id: int) -> HoneypotSettings | None:
        async with self._lock:
            return await run_db_call(self.repository.get_settings, guild_id)

    async def update(
        self, guild_id: int, user_id: int, settings: HoneypotSettings | None
    ) -> None:
        async with self._lock:
            try:
                if settings is None:
                    await run_db_call(self.repository.disable, guild_id, user_id)
                else:
                    await run_db_call(self.repository.save, guild_id, settings, user_id)
            except (Exception, asyncio.CancelledError):
                # A worker may commit after an await times out. Pause this guild until a fresh read.
                self._enabled.pop(guild_id, None)
                self._schedule_recovery()
                raise
            if settings is None:
                self._enabled.pop(guild_id, None)
            else:
                self._enabled[guild_id] = settings


honeypot_service = HoneypotService(HoneypotRepository())
