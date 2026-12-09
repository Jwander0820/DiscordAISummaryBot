import asyncio
from datetime import datetime, timezone
import importlib
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import discord

from tests.support import isolated_discord_suite

load_tests = isolated_discord_suite(__name__)


class HoneypotTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.discord = discord
        self.module = importlib.import_module("discord_bot.cogs.honeypot_cog")
        self.settings = self.module.HoneypotSettings(101, 102, 7)
        self.cog = self.module.HoneypotCog()
        self.trap = Mock(spec=discord.TextChannel)
        self.trap.id = 101
        self.trap.type = discord.ChannelType.text
        self.trap.mention = "<#101>"
        self.notice = Mock(spec=discord.TextChannel)
        self.notice.id = 102
        self.notice.type = discord.ChannelType.text
        self.notice.mention = "<#102>"
        self.trap.permissions_for.return_value = self.notice.permissions_for.return_value = discord.Permissions(
            view_channel=True, read_message_history=True, send_messages=True)
        self.member = SimpleNamespace(
            id=1001, guild_permissions=discord.Permissions.none(),
            top_role=1, is_timed_out=Mock(return_value=False), timeout=AsyncMock(),
        )
        self.guild = SimpleNamespace(
            id=53, owner_id=1000, get_channel=Mock(side_effect={101: self.trap, 102: self.notice}.get),
            fetch_member=AsyncMock(return_value=self.member),
            me=SimpleNamespace(id=1003, top_role=3, guild_permissions=discord.Permissions(moderate_members=True)),
        )
        self.trap.guild = self.notice.guild = self.guild
        self.reference = discord.MessageReference(message_id=3001, channel_id=101, guild_id=53)
        self.message = SimpleNamespace(
            id=3001, guild=self.guild, channel=self.trap, webhook_id=None,
            author=SimpleNamespace(id=1001, bot=False), is_system=Mock(return_value=False),
            created_at=discord.utils.utcnow(), jump_url="https://discord.com/channels/53/101/3001",
            to_reference=Mock(return_value=self.reference),
        )
        self.service = Mock()
        self.service.read = AsyncMock(return_value=self.settings)
        self.service.update = AsyncMock()
        self.service.match.side_effect = lambda guild, channel: self.settings if (guild, channel) == (53, 101) else None
        service_patch = patch.object(self.module, "honeypot_service", self.service)
        service_patch.start()
        self.addCleanup(service_patch.stop)

    def _interaction(self, *, manager=False, in_guild=True):
        return SimpleNamespace(
            guild=self.guild if in_guild else None,
            user=self.member,
            permissions=self.discord.Permissions(manage_guild=manager, moderate_members=manager),
            response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )

    async def _invoke(self, name, interaction, **kwargs):
        command = self.cog.honeypot.get_command(name)
        await command.callback(self.cog, interaction, **kwargs)

    async def test_attachment_or_sticker_without_text_uses_native_reference_without_ping(self):
        await self.cog.on_message(self.message)
        self.member.timeout.assert_awaited_once()
        self.message.to_reference.assert_called_once_with(fail_if_not_exists=True)
        args, kwargs = self.trap.send.await_args
        self.assertEqual(args, ("抓到你了！機器人🤖拉進垃圾車🗑️🚛！暫停發言 7 小時！",))
        self.assertIs(kwargs["reference"], self.reference)
        self.assertFalse(kwargs["mention_author"])
        self.assertIn("預計解除", self.notice.send.await_args.args[0])

    async def test_unrelated_channel_guild_and_non_member_messages_are_ignored(self):
        cases = (
            {"channel": self.notice}, {"guild": SimpleNamespace(id=54)}, {"guild": None},
            {"webhook_id": 31}, {"author": SimpleNamespace(id=42, bot=True)}, {"is_system": lambda: True},
        )
        for override in cases:
            with self.subTest(override=override):
                await self.cog.on_message(SimpleNamespace(**(vars(self.message) | override)))
        self.guild.fetch_member.assert_not_awaited()
        self.trap.send.assert_not_awaited()
        self.notice.send.assert_not_awaited()

    async def test_owner_admin_and_moderator_get_a_reply_and_alert_without_timeout(self):
        for owner, permissions in [(1001, {}), (1000, {"administrator": True}),
                                   (1000, {"moderate_members": True}), (1000, {"manage_guild": True})]:
            self.guild.owner_id = owner
            self.member.guild_permissions = self.discord.Permissions(**permissions)
            await self.cog.on_message(self.message)
            self.assertIn("管理成員，未禁言", self.notice.send.await_args.args[0])
            content, kwargs = self.trap.send.await_args
            self.assertEqual(content, ("抓到你了！機器人🤖偵測到這則留言，管理成員未被禁言。",))
            self.assertIs(kwargs["reference"], self.reference)
            self.assertFalse(kwargs["mention_author"])
        self.member.timeout.assert_not_awaited()

    async def test_notice_formats_trigger_and_expiry_in_taipei_24_hour_time(self):
        self.message.created_at = datetime(2026, 12, 9, 3, 25, 30, tzinfo=timezone.utc)
        until = datetime(2026, 12, 9, 16, 45, 42, tzinfo=timezone.utc)
        await self.cog._notify(self.message, self.settings, "已禁言", until)
        body = self.notice.send.await_args.args[0]
        self.assertIn("觸發時間 2026/12/09 11:25:30", body)
        self.assertIn("預計解除 2026/12/10 00:45:42", body)
        self.assertNotIn("<t:", body)

    async def test_existing_timeout_is_not_overwritten(self):
        self.member.is_timed_out.return_value = True
        await self.cog.on_message(self.message)
        self.member.timeout.assert_not_awaited()
        self.trap.send.assert_not_awaited()
        self.assertIn("保留原到期時間", self.notice.send.await_args.args[0])

    async def test_api_denial_and_unknown_outcome_never_send_public_success(self):
        self.member.timeout.side_effect = self.discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden"), "missing permissions")
        await self.cog.on_message(self.message)
        self.assertIn("未禁言", self.notice.send.await_args.args[0])
        self.member.timeout.side_effect = asyncio.TimeoutError
        await self.cog.on_message(self.message)
        self.assertIn("無法確認禁言結果", self.notice.send.await_args.args[0])
        self.trap.send.assert_not_awaited()

    async def test_deleted_original_does_not_prevent_admin_notice(self):
        self.trap.send.side_effect = self.discord.NotFound(
            SimpleNamespace(status=404, reason="Not Found"), "message deleted")
        with self.assertLogs("discord_digest_bot", level="WARNING"):
            await self.cog.on_message(self.message)
        self.trap.send.assert_awaited_once()
        self.notice.send.assert_awaited_once()

    async def test_notice_failure_does_not_prevent_public_reply(self):
        self.notice.send.side_effect = OSError
        with self.assertLogs("discord_digest_bot", level="WARNING"):
            await self.cog.on_message(self.message)
        self.trap.send.assert_awaited_once()

    async def test_in_flight_duplicate_does_not_extend_timeout(self):
        entered = asyncio.Event()
        release = asyncio.Event()

        async def timeout(*args, **kwargs):
            entered.set()
            await release.wait()

        self.member.timeout.side_effect = timeout
        first = asyncio.create_task(self.cog.on_message(self.message))
        try:
            await asyncio.wait_for(entered.wait(), timeout=2)
            await self.cog.on_message(self.message)
        finally:
            release.set()
            await first
        self.member.timeout.assert_awaited_once()
        self.notice.send.assert_awaited_once()

    async def test_permissions_and_command_schema(self):
        self.assertFalse(await self.cog.interaction_check(self._interaction(in_guild=False)))
        interaction = self._interaction()
        self.assertTrue(await self.cog.interaction_check(interaction))
        await self._invoke("設定", interaction, state=self.discord.app_commands.Choice(name="停用", value="disable"))
        self.service.update.assert_not_awaited()
        self.assertIn("管理伺服器", interaction.response.send_message.await_args.args[0])
        self.assertEqual(self.cog.honeypot.name, "抓到你了機器人")
        self.assertIsNone(self.cog.honeypot.default_permissions)
        self.assertEqual({command.name for command in self.cog.honeypot.commands}, {"設定", "狀態"})
        command = self.cog.honeypot.get_command("設定")
        hours = next(parameter for parameter in command.parameters if parameter.name == "hours")
        self.assertEqual((hours.min_value, hours.max_value, hours.default), (1, 672, None))
        self.assertIn("誘捕頻道與通知頻道必須不同。", self.module._configuration_issues(
            self.guild, self.trap, self.trap))

    async def test_configure_disables_without_overwriting_and_reenables_saved_settings(self):
        interaction = self._interaction(manager=True)
        await self._invoke("設定", interaction, state=self.discord.app_commands.Choice(name="停用", value="disable"))
        self.service.update.assert_awaited_once_with(53, 1001, None)
        self.service.read.assert_not_awaited()
        self.assertIn("已停用", interaction.followup.send.await_args.args[0])
        self.service.update.reset_mock()
        await self._invoke("設定", interaction)
        self.service.update.assert_awaited_once_with(53, 1001, self.settings)
        self.assertIn("已啟用", interaction.followup.send.await_args.args[0])

    async def test_first_configuration_defaults_to_24_hours(self):
        self.service.read.return_value = None
        interaction = self._interaction(manager=True)
        await self._invoke("設定", interaction, trap=self.trap, notice=self.notice)
        self.service.update.assert_awaited_once_with(53, 1001, self.module.HoneypotSettings(101, 102, 24))

    async def test_status_for_members_hides_the_moderation_channel_and_hidden_trap(self):
        interaction = self._interaction()
        await self._invoke("狀態", interaction)
        notice = interaction.followup.send.await_args.args[0]
        self.assertIn("目前啟用", notice)
        self.assertIn("禁言 7 小時", notice)
        self.assertIn("<#101>", notice)
        self.assertNotIn("<#102>", notice)
        self.trap.permissions_for.return_value = self.discord.Permissions.none()
        await self._invoke("狀態", interaction)
        self.assertNotIn("<#101>", interaction.followup.send.await_args.args[0])
        manager = self._interaction(manager=True)
        await self._invoke("狀態", manager)
        self.assertIn("<#102>", manager.followup.send.await_args.args[0])
        self.service.update.assert_not_awaited()

    async def test_active_trap_does_not_republish_social_links(self):
        from discord_bot.cogs import social_duplicate_cog, social_preview_cog

        self.message.content = "https://example.test/spam"
        with (
            patch.object(social_preview_cog, "honeypot_service", self.service),
            patch.object(social_duplicate_cog, "honeypot_service", self.service),
            patch.object(social_preview_cog, "extract_threads_urls") as preview,
            patch.object(social_duplicate_cog, "extract_first_x_url") as patrol,
        ):
            await social_preview_cog.SocialPreviewCog(object()).on_message(self.message)
            await social_duplicate_cog.SocialDuplicateCog(object()).on_message(self.message)
        preview.assert_not_called()
        patrol.assert_not_called()


class HoneypotPersistenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_startup_reloads_after_database_recovers(self):
        from discord_bot.db.honeypot_repository import HoneypotSettings
        from discord_bot.features.honeypot import HoneypotService

        settings = HoneypotSettings(101, 102, 24)
        repository = Mock(retry_interval_seconds=0)
        repository.load_enabled.side_effect = [RuntimeError("unavailable"), {53: settings}]
        service = HoneypotService(repository)
        try:
            with self.assertLogs("discord_digest_bot", level="WARNING"):
                await service.start()
            self.assertIsNone(service.match(53, 101))
            await asyncio.wait_for(service._recovery, timeout=2)
            self.assertEqual(service.match(53, 101), settings)
        finally:
            await service.close()

    async def test_settings_survive_reload_and_disable_stays_local(self):
        from discord_bot.db.honeypot_repository import HoneypotRepository, HoneypotSettings
        from discord_bot.features.honeypot import HoneypotService

        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "DB_TYPE": "sqlite", "SQLITE_PATH": str(Path(directory) / "settings.db"),
        }):
            service = HoneypotService(HoneypotRepository())
            settings = HoneypotSettings(101, 102, 24)
            await service.update(53, 100, settings)
            await service.update(54, 100, HoneypotSettings(201, 202, 1))
            await service.close()
            service = HoneypotService(HoneypotRepository())
            try:
                await service.start()
                self.assertEqual(service.match(53, 101), settings)
                self.assertIsNone(service.match(54, 101))
                await service.update(53, 100, None)
                self.assertIsNone(service.match(53, 101))
                self.assertFalse((await service.read(53)).enabled)
                self.assertIsNotNone(service.match(54, 201))
                with patch.object(service.repository, "get_settings", side_effect=RuntimeError("unavailable")):
                    with self.assertRaises(RuntimeError):
                        await service.read(53)
            finally:
                await service.close()


class DeepFakerHoneypotTests(unittest.IsolatedAsyncioTestCase):
    async def _invoke(self, service, channel_id=101):
        from discord_bot.cogs import fun_cog

        user = SimpleNamespace(id=1001, display_name="操作者", name="actor",
                               display_avatar=SimpleNamespace(url="https://example.com/actor"))
        target = SimpleNamespace(id=1002, display_name="測試對象", name="target",
                                 display_avatar=SimpleNamespace(url="https://example.com/target"))
        channel = Mock(spec=discord.TextChannel)
        channel.id, channel.name = channel_id, "測試頻道"
        channel.guild = SimpleNamespace(id=53, name="測試伺服器")
        user.global_name = target.global_name = None
        user.bot = target.bot = False
        interaction = SimpleNamespace(
            channel=channel, guild=channel.guild, user=user, client=object(),
            response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        cog = fun_cog.FunCog(interaction.client)
        with (
            patch.object(fun_cog, "honeypot_service", service),
            patch.object(cog, "_send_with_webhook", new_callable=AsyncMock) as send,
            patch.object(fun_cog.notification_service, "dispatch", new_callable=AsyncMock),
            patch.object(fun_cog, "write_db", new_callable=AsyncMock) as write,
            patch.object(fun_cog.random, "random", return_value=1.0),
        ):
            await cog.deepfaker.callback(cog, interaction, target, "測試")
        return interaction, send, write

    async def test_restarted_service_blocks_deepfaker_when_cache_has_not_reloaded(self):
        from discord_bot.db.honeypot_repository import HoneypotRepository, HoneypotSettings
        from discord_bot.features.honeypot import HoneypotService

        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "DB_TYPE": "sqlite", "SQLITE_PATH": str(Path(directory) / "settings.db"),
        }):
            previous = HoneypotService(HoneypotRepository())
            try:
                await previous.update(53, 1001, HoneypotSettings(101, 102, 1))
            finally:
                await previous.close()
            restarted = HoneypotService(HoneypotRepository())
            try:
                with patch.object(restarted.repository, "load_enabled", side_effect=RuntimeError("not ready")):
                    with self.assertLogs("discord_digest_bot", level="WARNING"):
                        await restarted.start()
                self.assertIsNone(restarted.match(53, 101))
                interaction, send, write = await self._invoke(restarted)
                send.assert_not_awaited()
                write.assert_not_awaited()
                interaction.followup.send.assert_awaited_once_with("誘捕頻道不開放使用 DeepFaker。", ephemeral=True)
            finally:
                await restarted.close()

    async def test_deepfaker_temporarily_stops_when_database_cannot_confirm_settings(self):
        service = Mock()
        service.match.return_value = None
        service.read = AsyncMock(side_effect=RuntimeError("unavailable"))
        with self.assertLogs("discord_digest_bot", level="WARNING"):
            interaction, send, write = await self._invoke(service)
        send.assert_not_awaited()
        write.assert_not_awaited()
        self.assertIn("暫時無法確認誘捕設定", interaction.followup.send.await_args.args[0])

    async def test_deepfaker_still_sends_in_other_channels_and_when_honeypot_disabled(self):
        from discord_bot.db.honeypot_repository import HoneypotSettings

        service = Mock()
        service.match.return_value = None
        service.read = AsyncMock()
        for settings, channel in (
            (None, 101),
            (HoneypotSettings(101, 102, 1, enabled=False), 101),
            (HoneypotSettings(101, 102, 1), 103),
        ):
            with self.subTest(channel=channel):
                service.read.return_value = settings
                _, send, write = await self._invoke(service, channel)
                send.assert_awaited_once()
                self.assertEqual(write.await_count, 2)
