import asyncio
import importlib
import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock

from tests.support import install_discord_stub


class FakeAuthor:
    def __init__(self, *, bot=False):
        self.bot = bot


class FakeMessage:
    def __init__(self, content, *, bot_author=False, guild_id=123):
        self.content = content
        self.author = FakeAuthor(bot=bot_author)
        self.guild = types.SimpleNamespace(id=guild_id) if guild_id is not None else None
        self.channel = types.SimpleNamespace(id=456)


class SocialPreviewCogTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        install_discord_stub()
        self.original_modules = {
            name: sys.modules.get(name)
            for name in (
                "discord_bot.features.social_preview.threads_preview",
                "discord_bot.features.social_preview.instagram_preview",
                "discord_bot.features.social_preview.facebook_preview",
                "discord_bot.cogs.social_preview_cog",
            )
        }

        self.threads_stub = types.ModuleType("discord_bot.features.social_preview.threads_preview")
        self.threads_stub.extract_threads_urls = Mock(return_value=[])
        self.threads_stub.handle_threads_in_message = AsyncMock(return_value=False)

        self.facebook_stub = types.ModuleType("discord_bot.features.social_preview.facebook_preview")
        self.facebook_stub.extract_facebook_urls = Mock(return_value=[])
        self.facebook_stub.handle_facebook_in_message = AsyncMock(return_value=False)

        self.instagram_stub = types.ModuleType("discord_bot.features.social_preview.instagram_preview")
        self.instagram_stub.extract_instagram_urls = Mock(return_value=[])
        self.instagram_stub.handle_instagram_in_message = AsyncMock(return_value=False)

        sys.modules["discord_bot.features.social_preview.threads_preview"] = self.threads_stub
        sys.modules["discord_bot.features.social_preview.instagram_preview"] = self.instagram_stub
        sys.modules["discord_bot.features.social_preview.facebook_preview"] = self.facebook_stub
        sys.modules.pop("discord_bot.cogs.social_preview_cog", None)
        self.cog_module = importlib.import_module("discord_bot.cogs.social_preview_cog")
        self.cog = self.cog_module.SocialPreviewCog(bot=object())

    def tearDown(self):
        for name, module in self.original_modules.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module

    async def test_bot_author_message_is_ignored_before_settings_lookup(self):
        self.cog_module.is_social_preview_enabled = Mock(return_value=True)

        await self.cog.on_message(FakeMessage("https://facebook.com/demo", bot_author=True))

        self.cog_module.is_social_preview_enabled.assert_not_called()
        self.threads_stub.extract_threads_urls.assert_not_called()
        self.instagram_stub.extract_instagram_urls.assert_not_called()
        self.facebook_stub.extract_facebook_urls.assert_not_called()

    async def test_message_without_social_url_skips_settings_lookup(self):
        self.cog_module.is_social_preview_enabled = Mock(return_value=False)

        await self.cog.on_message(FakeMessage("ordinary chat message"))

        self.cog_module.is_social_preview_enabled.assert_not_called()
        self.threads_stub.extract_threads_urls.assert_called_once()
        self.instagram_stub.extract_instagram_urls.assert_called_once()
        self.facebook_stub.extract_facebook_urls.assert_called_once()

    async def test_disabled_facebook_url_only_checks_facebook_setting(self):
        self.cog_module.is_social_preview_enabled = Mock(return_value=False)
        self.facebook_stub.extract_facebook_urls.return_value = ["https://facebook.com/demo"]

        await self.cog.on_message(FakeMessage("https://facebook.com/demo"))

        self.cog_module.is_social_preview_enabled.assert_called_once_with("123", "facebook")
        self.facebook_stub.handle_facebook_in_message.assert_not_awaited()

    async def test_threads_disabled_facebook_enabled_only_handles_facebook(self):
        def enabled(_guild_id, platform):
            return platform == "facebook"

        self.cog_module.is_social_preview_enabled = Mock(side_effect=enabled)
        self.facebook_stub.extract_facebook_urls.return_value = ["https://facebook.com/demo"]
        self.facebook_stub.handle_facebook_in_message.return_value = True

        message = FakeMessage("https://facebook.com/demo")
        await self.cog.on_message(message)

        self.assertEqual(self.cog_module.is_social_preview_enabled.call_count, 1)
        self.facebook_stub.extract_facebook_urls.assert_called_once()
        self.threads_stub.handle_threads_in_message.assert_not_awaited()
        self.instagram_stub.handle_instagram_in_message.assert_not_awaited()
        self.facebook_stub.handle_facebook_in_message.assert_awaited_once_with(message, bot_client=self.cog.bot)

    async def test_instagram_enabled_handles_instagram_before_facebook(self):
        def enabled(_guild_id, platform):
            return platform in {"instagram", "facebook"}

        self.cog_module.is_social_preview_enabled = Mock(side_effect=enabled)
        self.instagram_stub.extract_instagram_urls.return_value = ["https://www.instagram.com/p/abc"]
        self.instagram_stub.handle_instagram_in_message.return_value = True
        self.facebook_stub.extract_facebook_urls.return_value = ["https://facebook.com/demo"]

        message = FakeMessage("https://www.instagram.com/p/abc https://facebook.com/demo")
        await self.cog.on_message(message)

        self.threads_stub.extract_threads_urls.assert_called_once()
        self.instagram_stub.extract_instagram_urls.assert_called_once()
        self.facebook_stub.extract_facebook_urls.assert_called_once()
        self.instagram_stub.handle_instagram_in_message.assert_awaited_once_with(message, bot_client=self.cog.bot)
        self.facebook_stub.handle_facebook_in_message.assert_not_awaited()
        self.assertEqual(self.cog_module.is_social_preview_enabled.call_count, 1)

    async def test_threads_handler_short_circuits_facebook(self):
        self.cog_module.is_social_preview_enabled = Mock(return_value=True)
        self.threads_stub.extract_threads_urls.return_value = ["https://threads.com/@demo/post/abc"]
        self.facebook_stub.extract_facebook_urls.return_value = ["https://facebook.com/demo"]
        self.threads_stub.handle_threads_in_message.return_value = True

        message = FakeMessage("https://threads.com/@demo/post/abc https://facebook.com/demo")
        await self.cog.on_message(message)

        self.threads_stub.handle_threads_in_message.assert_awaited_once_with(message, bot_client=self.cog.bot)
        self.instagram_stub.handle_instagram_in_message.assert_not_awaited()
        self.facebook_stub.handle_facebook_in_message.assert_not_awaited()
        self.assertEqual(self.cog_module.is_social_preview_enabled.call_count, 1)

    async def test_setting_lookup_timeout_uses_env_default(self):
        self.facebook_stub.extract_facebook_urls.return_value = ["https://facebook.com/demo"]
        lookups = []

        async def timed_out(operation, *args, timeout):
            lookups.append((operation, args, timeout))
            raise asyncio.TimeoutError

        self.cog_module.run_db_call = timed_out
        for env_default in (True, False):
            with self.subTest(env_default=env_default):
                self.cog_module.env_platform_enabled = Mock(return_value=env_default)
                self.facebook_stub.handle_facebook_in_message.reset_mock()
                with self.assertLogs("discord_digest_bot", level="WARNING"):
                    await self.cog.on_message(FakeMessage("https://facebook.com/demo"))
                self.cog_module.env_platform_enabled.assert_called_once_with("facebook")
                self.assertEqual(self.facebook_stub.handle_facebook_in_message.await_count, int(env_default))
        self.assertEqual(lookups[0], (self.cog_module.is_social_preview_enabled, ("123", "facebook"), 5.0))

    async def test_setting_lookup_runs_on_the_database_worker(self):
        import threading

        self.facebook_stub.extract_facebook_urls.return_value = ["https://facebook.com/demo"]
        lookup_threads = []
        self.cog_module.is_social_preview_enabled = Mock(
            side_effect=lambda guild_id, platform: lookup_threads.append(threading.get_ident()) or True)

        await self.cog.on_message(FakeMessage("https://facebook.com/demo"))

        self.assertEqual(len(lookup_threads), 1)
        self.assertNotEqual(lookup_threads[0], threading.get_ident())
        self.facebook_stub.handle_facebook_in_message.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
