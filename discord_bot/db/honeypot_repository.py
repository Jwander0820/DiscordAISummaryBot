from __future__ import annotations

from dataclasses import dataclass

from .schema import CREATE_HONEYPOT_SETTINGS_SQL
from .social_duplicate_repository import SocialDuplicateRepository


@dataclass(frozen=True)
class HoneypotSettings:
    trap_channel_id: int
    notice_channel_id: int
    timeout_hours: int
    enabled: bool = True


class HoneypotRepository(SocialDuplicateRepository):
    def _initialize_schema(self, cursor):
        cursor.execute(CREATE_HONEYPOT_SETTINGS_SQL)

    def load_enabled(self) -> dict[int, HoneypotSettings]:
        rows = self.execute(
            "SELECT guild_id, trap_channel_id, notice_channel_id, timeout_hours "
            "FROM guild_honeypot_settings WHERE enabled = 1")
        return {int(guild): HoneypotSettings(int(trap), int(notice), hours)
                for guild, trap, notice, hours in rows}

    def get_settings(self, guild_id: int) -> HoneypotSettings | None:
        rows = self.execute(
            "SELECT trap_channel_id, notice_channel_id, timeout_hours, enabled "
            "FROM guild_honeypot_settings WHERE guild_id = ?", (str(guild_id),))
        if not rows:
            return None
        trap, notice, hours, enabled = rows[0]
        return HoneypotSettings(int(trap), int(notice), hours, bool(enabled))

    def save(self, guild_id: int, settings: HoneypotSettings, user_id: int) -> None:
        self.execute(
            "INSERT INTO guild_honeypot_settings "
            "(guild_id, trap_channel_id, notice_channel_id, timeout_hours, enabled, updated_by) "
            "VALUES (?, ?, ?, ?, 1, ?) ON CONFLICT (guild_id) DO UPDATE SET "
            "trap_channel_id = excluded.trap_channel_id, notice_channel_id = excluded.notice_channel_id, "
            "timeout_hours = excluded.timeout_hours, enabled = 1, updated_by = excluded.updated_by",
            (str(guild_id), str(settings.trap_channel_id), str(settings.notice_channel_id),
             settings.timeout_hours, str(user_id)), write=True)

    def disable(self, guild_id: int, user_id: int) -> None:
        self.execute(
            "UPDATE guild_honeypot_settings SET enabled = 0, updated_by = ? WHERE guild_id = ?",
            (str(user_id), str(guild_id)), write=True)
