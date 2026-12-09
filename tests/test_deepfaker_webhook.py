from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

import discord

from tests.support import isolated_discord_suite

load_tests = isolated_discord_suite(__name__)


class DeepFakerWebhookTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from discord_bot.cogs import fun_cog

        self.module = fun_cog
        self.cog = fun_cog.FunCog(SimpleNamespace(user=SimpleNamespace(id=42)))

    @staticmethod
    def hook(*, owner=42, has_token=True, kind=None):
        send = AsyncMock(side_effect=None if has_token else ValueError("Missing webhook token"))
        return SimpleNamespace(
            name="DeepFaker", user=SimpleNamespace(id=owner),
            type=discord.WebhookType.incoming if kind is None else kind,
            token="test-marker" if has_token else None, send=send,
        )

    async def test_reuses_only_a_sendable_hook_owned_by_this_bot(self):
        foreign_tokenless = self.hook(owner=43, has_token=False)
        foreign_sendable = self.hook(owner=43)
        own_tokenless = self.hook(has_token=False)
        wrong_type = self.hook(kind=discord.WebhookType.application)
        own_sendable = self.hook()
        skipped = [foreign_tokenless, foreign_sendable, own_tokenless, wrong_type]
        channel = SimpleNamespace(webhooks=AsyncMock(return_value=[*skipped, own_sendable]),
                                  create_webhook=AsyncMock())

        await self.cog._send_with_webhook(channel, "測試", "測試名稱", "https://example.com/avatar", "DeepFaker")

        for hook in skipped:
            hook.send.assert_not_awaited()
        own_sendable.send.assert_awaited_once()
        self.assertEqual(own_sendable.send.await_args.kwargs["allowed_mentions"].to_dict()["parse"], [])
        channel.create_webhook.assert_not_awaited()

    async def test_creates_its_own_hook_when_only_another_bots_hook_exists(self):
        foreign = self.hook(owner=43, has_token=False)
        own = self.hook()
        channel = SimpleNamespace(webhooks=AsyncMock(return_value=[foreign]),
                                  create_webhook=AsyncMock(return_value=own))

        await self.cog._send_with_webhook(channel, "測試", "測試名稱", "https://example.com/avatar", "DeepFaker")

        channel.create_webhook.assert_awaited_once_with(name="DeepFaker")
        foreign.send.assert_not_awaited()
        own.send.assert_awaited_once()

    async def test_webhook_created_without_token_is_rejected_before_send(self):
        tokenless = self.hook(has_token=False)
        channel = SimpleNamespace(webhooks=AsyncMock(return_value=[]),
                                  create_webhook=AsyncMock(return_value=tokenless))

        with self.assertRaises(self.module.DeepFakerWebhookUnavailable):
            await self.cog._send_with_webhook(channel, "測試", "測試名稱", "https://example.com/avatar", "DeepFaker")

        tokenless.send.assert_not_awaited()
