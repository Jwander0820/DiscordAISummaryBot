import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

from tests.support import install_discord_stub, reload_module

install_discord_stub()
history = reload_module("discord_bot.features.chat.history")


class FakeAuthor:
    def __init__(self, *, name: str, display_name: str, bot: bool = False):
        self.name = name
        self.display_name = display_name
        self.bot = bot


class FakeMessage:
    def __init__(self, *, name: str, display_name: str, content: str, created_at: datetime, bot: bool = False):
        self.author = FakeAuthor(name=name, display_name=display_name, bot=bot)
        self.content = content
        self.created_at = created_at


class FakeChannel:
    def __init__(self, messages):
        self._messages = list(messages)
        self.requested_limits = []

    async def history(self, *, limit, after=None, oldest_first=False):
        self.requested_limits.append(limit)
        emitted = 0
        for message in self._messages:
            if after and message.created_at <= after:
                continue
            yield message
            emitted += 1
            if emitted >= limit:
                break


class ChatHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_limits_reject_before_history_fetch(self):
        for limit in (0, -1, 20001, 10**100, True, 1.5, "100", None):
            with self.subTest(limit=limit):
                channel = SimpleNamespace(history=Mock())
                with self.assertRaises(ValueError):
                    await history.collect_non_bot_messages(channel, limit=limit)
                channel.history.assert_not_called()

    async def test_generous_limits_preserve_small_results_and_bound_overfetch(self):
        now = datetime.now(timezone.utc)
        for limit in (1, 1000, 5000, 10000, 20000):
            with self.subTest(limit=limit):
                channel = FakeChannel([
                    FakeMessage(name="user", display_name="User", content="hello", created_at=now),
                ])
                messages = await history.collect_non_bot_messages(channel, limit=limit, fetch_multiplier=1.1)
                self.assertEqual([m.content for m in messages], ["hello"])
                self.assertEqual(channel.requested_limits, [min(20000, max(limit, int(limit * 1.1)))])

    async def test_twenty_message_flow_keeps_existing_overfetch(self):
        channel = FakeChannel([])
        await history.collect_non_bot_messages(channel, limit=20, fetch_multiplier=2.5)
        self.assertEqual(channel.requested_limits, [50])

    async def test_collect_non_bot_messages_skips_bots_and_respects_limit(self):
        now = datetime.now(timezone.utc)
        channel = FakeChannel(
            [
                FakeMessage(name="bot1", display_name="Bot 1", content="ignore", created_at=now, bot=True),
                FakeMessage(name="u1", display_name="User 1", content="first", created_at=now),
                FakeMessage(name="u2", display_name="User 2", content="second", created_at=now),
                FakeMessage(name="u3", display_name="User 3", content="third", created_at=now),
            ]
        )

        messages = await history.collect_non_bot_messages(channel, limit=2, fetch_multiplier=2.0)

        self.assertEqual([message.content for message in messages], ["first", "second"])

    async def test_collect_non_bot_messages_applies_after_filter(self):
        older = datetime(2026, 4, 10, 8, 0, tzinfo=timezone.utc)
        newer = datetime(2026, 4, 10, 9, 0, tzinfo=timezone.utc)
        channel = FakeChannel(
            [
                FakeMessage(name="u1", display_name="User 1", content="old", created_at=older),
                FakeMessage(name="u2", display_name="User 2", content="new", created_at=newer),
            ]
        )

        messages = await history.collect_non_bot_messages(channel, limit=5, after=older)

        self.assertEqual([message.content for message in messages], ["new"])

    def test_format_message_history_can_include_author_id(self):
        messages = [
            FakeMessage(
                name="alpha",
                display_name="Alpha",
                content="第一句",
                created_at=datetime(2026, 4, 10, 10, 5, tzinfo=timezone.utc),
            ),
            FakeMessage(
                name="beta",
                display_name="Beta",
                content="第二句",
                created_at=datetime(2026, 4, 10, 10, 6, tzinfo=timezone.utc),
            ),
        ]

        formatted = history.format_message_history(messages, include_author_id=True)

        self.assertIn("[id:alpha] Alpha: 第一句", formatted)
        self.assertIn("[id:beta] Beta: 第二句", formatted)

    def test_truncate_for_discord_preserves_suffix_within_limit(self):
        text = "x" * 30

        result = history.truncate_for_discord(text, limit=20, suffix="...(cut)")

        self.assertEqual(result, ("x" * 12) + "...(cut)")
        self.assertEqual(len(result), 20)


class HistoryCommandGateTests(unittest.IsolatedAsyncioTestCase):
    async def test_same_channel_queues_and_other_channels_do_not_wait(self):
        import asyncio

        active, peak, running, overall_peak = {}, {}, 0, 0

        async def command(channel_id):
            nonlocal running, overall_peak
            async with history.history_command_gate(channel_id):
                active[channel_id] = active.get(channel_id, 0) + 1
                peak[channel_id] = max(peak.get(channel_id, 0), active[channel_id])
                running += 1
                overall_peak = max(overall_peak, running)
                await asyncio.sleep(0.01)
                running -= 1
                active[channel_id] -= 1

        await asyncio.gather(command(10), command(10), command(10), command(20))

        self.assertEqual(peak, {10: 1, 20: 1})
        self.assertEqual(overall_peak, 2)

    async def test_idle_channel_gate_is_not_retained(self):
        import gc

        async with history.history_command_gate(30):
            self.assertIn(30, history._history_gates)
        gc.collect()
        self.assertNotIn(30, history._history_gates)


if __name__ == "__main__":
    unittest.main()
