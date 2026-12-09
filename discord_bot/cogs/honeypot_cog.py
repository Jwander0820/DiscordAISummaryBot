from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands

from ..db.honeypot_repository import HoneypotSettings
from ..features.honeypot import honeypot_service

logger = logging.getLogger("discord_digest_bot")
AUDIT_REASON = "抓到你了機器人：誘捕頻道觸發"
DATABASE_ERROR = "無法確認誘捕設定，請稍後再用狀態指令查詢。"
MANAGER_EXEMPT = "管理成員，未禁言"
TAIPEI = timezone(timedelta(hours=8), "Asia/Taipei")


def _format_time(value: datetime) -> str:
    return value.astimezone(TAIPEI).strftime("%Y/%m/%d %H:%M:%S")


def _can_configure(interaction: discord.Interaction) -> bool:
    return interaction.permissions.manage_guild and interaction.permissions.moderate_members


def _text_channel(channel, guild: discord.Guild) -> bool:
    return (
        isinstance(channel, discord.TextChannel)
        and channel.type is discord.ChannelType.text
        and channel.guild.id == guild.id
    )


def _configuration_issues(guild, trap, notice) -> list[str]:
    issues = []
    bot_member = guild.me
    if bot_member is None or not bot_member.guild_permissions.moderate_members:
        issues.append("Bot 缺少「禁言成員」權限。")
    if not _text_channel(trap, guild):
        issues.append("誘捕頻道必須是本伺服器的一般文字頻道。")
    elif bot_member is not None:
        permissions = trap.permissions_for(bot_member)
        if not (permissions.view_channel and permissions.read_message_history and permissions.send_messages):
            issues.append("Bot 必須能查看誘捕頻道、讀取訊息歷史並發送回覆。")
    if not _text_channel(notice, guild):
        issues.append("通知頻道必須是本伺服器的一般文字頻道。")
    elif bot_member is not None:
        permissions = notice.permissions_for(bot_member)
        if not (permissions.view_channel and permissions.send_messages):
            issues.append("Bot 必須能查看通知頻道並發送訊息。")
    if trap is not None and notice is not None and trap.id == notice.id:
        issues.append("誘捕頻道與通知頻道必須不同。")
    return issues


class HoneypotCog(commands.Cog):
    honeypot = app_commands.Group(
        name="抓到你了機器人", description="管理本伺服器的誘捕禁言",
        guild_only=True,
    )

    def __init__(self):
        self._pending: set[tuple[int, int]] = set()
        self._configuration_lock = asyncio.Lock()

    async def cog_load(self):
        await honeypot_service.start()

    async def cog_unload(self):
        await honeypot_service.close()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild is not None:
            return True
        await interaction.response.send_message(
            "此指令只能在伺服器內使用。", ephemeral=True)
        return False

    @honeypot.command(name="設定", description="啟用、停用或修改本伺服器的誘捕禁言")
    @app_commands.rename(trap="誘捕頻道", notice="通知頻道", hours="禁言時數", state="狀態")
    @app_commands.describe(hours="省略時沿用原設定，首次預設 24 小時，到期自動解除",
                           state="省略時會儲存並啟用")
    @app_commands.choices(state=[
        app_commands.Choice(name="啟用", value="enable"),
        app_commands.Choice(name="停用", value="disable"),
    ])
    async def configure(
        self, interaction: discord.Interaction, trap: discord.TextChannel | None = None,
        notice: discord.TextChannel | None = None, hours: app_commands.Range[int, 1, 672] | None = None,
        state: app_commands.Choice[str] | None = None,
    ):
        if not _can_configure(interaction):
            await interaction.response.send_message(
                "修改誘捕設定需要「管理伺服器」與「禁言成員」權限。", ephemeral=True)
            return
        disabling = state is not None and state.value == "disable"
        if disabling and any(option is not None for option in (trap, notice, hours)):
            await interaction.response.send_message(
                "停用時只需選擇「狀態：停用」，原本的頻道與時數會保留。", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        async with self._configuration_lock:
            try:
                if disabling:
                    await honeypot_service.update(guild.id, interaction.user.id, None)
                    result = "已停用誘捕禁言。已套用的禁言仍可由管理員提前解除。"
                else:
                    result = await self._enable(interaction, trap, notice, hours)
            except Exception as exc:
                logger.warning("誘捕禁言設定更新失敗 guild=%s (%s)", guild.id, type(exc).__name__)
                result = DATABASE_ERROR
        await interaction.followup.send(result, ephemeral=True)

    async def _enable(self, interaction, trap, notice, hours) -> str:
        guild = interaction.guild
        existing = await honeypot_service.read(guild.id)
        if existing is not None:
            if trap is None:
                trap = guild.get_channel(existing.trap_channel_id)
            if notice is None:
                notice = guild.get_channel(existing.notice_channel_id)
            if hours is None:
                hours = existing.timeout_hours
        if hours is None:
            hours = 24
        issues = _configuration_issues(guild, trap, notice)
        if issues:
            return "\n".join(issues)
        await honeypot_service.update(guild.id, interaction.user.id, HoneypotSettings(trap.id, notice.id, hours))
        return (
            f"已啟用誘捕禁言。誘捕頻道 {trap.mention}，通知頻道 {notice.mention}。\n"
            f"禁言 {hours} 小時，到期由 Discord 自動解除，管理員可提前解除。"
        )

    @honeypot.command(name="狀態", description="查看本伺服器是否啟用誘捕禁言及禁言時數")
    async def status(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        try:
            settings = await honeypot_service.read(guild.id)
        except Exception as exc:
            logger.warning("誘捕禁言設定查詢失敗 guild=%s (%s)", guild.id, type(exc).__name__)
            await interaction.followup.send(DATABASE_ERROR, ephemeral=True)
            return
        if settings is None:
            await interaction.followup.send("誘捕禁言未設定，目前停用。", ephemeral=True)
            return
        state = "啟用" if settings.enabled else "停用"
        lines = [
            f"誘捕禁言目前{state}。",
            f"禁言 {settings.timeout_hours} 小時，到期由 Discord 自動解除。",
        ]
        trap = guild.get_channel(settings.trap_channel_id)
        if _can_configure(interaction):
            notice = guild.get_channel(settings.notice_channel_id)
            lines.extend((
                f"誘捕頻道 <#{settings.trap_channel_id}>，通知頻道 <#{settings.notice_channel_id}>。",
                *_configuration_issues(guild, trap, notice),
            ))
        elif _text_channel(trap, guild) and trap.permissions_for(interaction.user).view_channel:
            lines.append(f"誘捕頻道 <#{settings.trap_channel_id}>。")
        await interaction.followup.send("\n".join(lines), ephemeral=True)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        guild = message.guild
        if guild is None or message.author.bot or message.webhook_id is not None or message.is_system():
            return
        settings = honeypot_service.match(guild.id, message.channel.id)
        if settings is None:
            return
        key = (guild.id, message.author.id)
        if key in self._pending:
            return
        self._pending.add(key)
        try:
            result, until = await self._timeout(message, settings)
            if until is not None:
                reply = f"抓到你了！機器人🤖拉進垃圾車🗑️🚛！暫停發言 {settings.timeout_hours} 小時！"
            elif result == MANAGER_EXEMPT:
                reply = "抓到你了！機器人🤖偵測到這則留言，管理成員未被禁言。"
            elif result is not None:
                await self._notify(message, settings, result, None)
                return
            else:
                return
            await asyncio.gather(self._reply(message, reply), self._notify(message, settings, result, until))
        finally:
            self._pending.discard(key)

    async def _timeout(self, message, settings):
        guild = message.guild
        try:
            member = await asyncio.wait_for(guild.fetch_member(message.author.id), timeout=10)
        except (discord.HTTPException, OSError, asyncio.TimeoutError):
            return "未禁言：無法確認成員狀態", None
        # The configuration may change while the member is being fetched.
        if honeypot_service.match(guild.id, message.channel.id) != settings:
            return None, None
        permissions = member.guild_permissions
        if member.id == guild.owner_id or permissions.administrator or permissions.manage_guild or permissions.moderate_members:
            return MANAGER_EXEMPT, None
        if member.is_timed_out():
            return "已有禁言，保留原到期時間", None
        if guild.me is None or not guild.me.guild_permissions.moderate_members:
            return "未禁言：Bot 缺少禁言成員權限", None
        if guild.me.id != guild.owner_id and guild.me.top_role <= member.top_role:
            return "未禁言：Bot 身分組順位不足", None
        until = discord.utils.utcnow() + timedelta(hours=settings.timeout_hours)
        try:
            await asyncio.wait_for(member.timeout(until, reason=AUDIT_REASON), timeout=15)
        except discord.HTTPException as exc:
            if exc.status >= 500:
                return "無法確認禁言結果：Discord 服務錯誤", None
            return f"未禁言：Discord 拒絕請求（HTTP {exc.status}）", None
        except (asyncio.TimeoutError, OSError):
            return "無法確認禁言結果：請求逾時或連線中斷", None
        return "已禁言", until

    async def _reply(self, message, content: str):
        try:
            await message.channel.send(
                content,
                reference=message.to_reference(fail_if_not_exists=True),
                mention_author=False, allowed_mentions=discord.AllowedMentions.none(),
            )
        except (discord.HTTPException, OSError, asyncio.TimeoutError) as exc:
            logger.warning("誘捕禁言公開回覆失敗 guild=%s message=%s (%s)",
                           message.guild.id, message.id, type(exc).__name__)

    async def _notify(self, message, settings, result, until):
        guild = message.guild
        channel = guild.get_channel(settings.notice_channel_id)
        if not _text_channel(channel, guild):
            logger.warning("誘捕禁言通知頻道無法使用 guild=%s channel=%s message=%s result=%s",
                           guild.id, settings.notice_channel_id, message.id, result)
            return
        lines = [
            f"誘捕頻道觸發｜{result}",
            f"成員 <@{message.author.id}>（ID `{message.author.id}`）",
            f"來源 <#{message.channel.id}> · [原留言]({message.jump_url})",
            f"觸發時間 {_format_time(message.created_at)}",
        ]
        if until is not None:
            lines.append(f"預計解除 {_format_time(until)}，到期由 Discord 自動解除。")
        try:
            await channel.send("\n".join(lines), allowed_mentions=discord.AllowedMentions.none())
        except (discord.HTTPException, OSError, asyncio.TimeoutError) as exc:
            logger.warning("誘捕禁言管理通知失敗 guild=%s message=%s result=%s (%s)",
                           guild.id, message.id, result, type(exc).__name__)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(HoneypotCog())
