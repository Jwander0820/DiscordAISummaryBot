import importlib
import sys
import threading
import types
import unittest
from unittest.mock import patch

from tests.support import install_discord_stub


class NotificationServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        install_discord_stub()
        self.gmail_stub = types.ModuleType("discord_bot.integrations.gmail_gateway")
        self.gmail_stub.gmail_notify_enabled = lambda: False
        self.gmail_stub.send_sarn_notify = lambda record, to: "sarn-id"
        self.gmail_stub.send_error_notify = lambda error, record, to: "error-id"
        self.gmail_stub.send_deepfaker_notify = lambda record, to, subject: "deepfaker-id"

        self.forward_calls = []
        self.forwarder_stub = types.ModuleType("discord_bot.features.notifications.discord_forwarder")

        async def forward_notify_to_channel(**kwargs):
            self.forward_calls.append(kwargs)
            return True

        self.forwarder_stub.forward_notify_to_channel = forward_notify_to_channel

        self.original_modules = {
            "discord_bot.integrations.gmail_gateway": sys.modules.get("discord_bot.integrations.gmail_gateway"),
            "discord_bot.features.notifications.discord_forwarder": sys.modules.get("discord_bot.features.notifications.discord_forwarder"),
            "discord_bot.features.notifications.service": sys.modules.get("discord_bot.features.notifications.service"),
        }

        sys.modules["discord_bot.integrations.gmail_gateway"] = self.gmail_stub
        sys.modules["discord_bot.features.notifications.discord_forwarder"] = self.forwarder_stub
        sys.modules.pop("discord_bot.features.notifications.service", None)
        self.service_module = importlib.import_module("discord_bot.features.notifications.service")

    def tearDown(self):
        for name, module in self.original_modules.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module

    async def test_dispatch_without_gmail_still_forwards(self):
        await self.service_module.notification_service.dispatch(record={"command": "解答之書"})

        self.assertEqual(len(self.forward_calls), 1)
        self.assertIsNone(self.forward_calls[0]["email_sent"])
        self.assertEqual(self.forward_calls[0]["notify_type"], "success")

    async def test_dispatch_uses_success_mailer_when_enabled(self):
        self.gmail_stub.gmail_notify_enabled = lambda: True
        self.service_module = importlib.reload(self.service_module)

        with patch.dict("os.environ", {"GMAIL_SEND_TO": "demo@example.com"}, clear=False):
            await self.service_module.notification_service.dispatch(record={"command": "解答之書"})

        self.assertEqual(self.forward_calls[-1]["email_sent"], True)
        self.assertEqual(self.forward_calls[-1]["email_message_id"], "sarn-id")

    async def test_dispatch_uses_error_mailer_for_error_notifications(self):
        self.gmail_stub.gmail_notify_enabled = lambda: True
        captured_records = []
        self.gmail_stub.send_error_notify = lambda error, record, to: captured_records.append(record) or "error-id"
        self.service_module = importlib.reload(self.service_module)

        with patch.dict("os.environ", {"GMAIL_SEND_TO": "demo@example.com"}, clear=False):
            await self.service_module.notification_service.dispatch(
                record={},
                error=RuntimeError("boom"),
            )

        self.assertEqual(self.forward_calls[-1]["notify_type"], "error")
        self.assertEqual(self.forward_calls[-1]["email_message_id"], "error-id")
        self.assertEqual(captured_records[0]["command"], "unknown")
        self.assertEqual(captured_records[0]["channel_id"], "unknown")

    async def test_gmail_runs_off_the_event_loop_thread(self):
        self.gmail_stub.gmail_notify_enabled = lambda: True
        sender_threads = []
        self.gmail_stub.send_sarn_notify = lambda record, to: sender_threads.append(threading.get_ident()) or "sarn-id"
        self.service_module = importlib.reload(self.service_module)

        with patch.dict("os.environ", {"GMAIL_SEND_TO": "demo@example.com"}, clear=False):
            await self.service_module.notification_service.dispatch(record={"command": "解答之書"})

        self.assertEqual(len(sender_threads), 1)
        self.assertNotEqual(sender_threads[0], threading.get_ident())
        self.assertEqual(self.forward_calls[-1]["email_message_id"], "sarn-id")

    async def test_gmail_timeout_is_reported_as_failed_and_still_forwards(self):
        release = threading.Event()
        self.gmail_stub.gmail_notify_enabled = lambda: True
        self.gmail_stub.send_sarn_notify = lambda record, to: release.wait(5) and "late-id"
        self.service_module = importlib.reload(self.service_module)

        try:
            with patch.object(self.service_module, "GMAIL_SEND_TIMEOUT_SECONDS", 0.05),                  patch.dict("os.environ", {"GMAIL_SEND_TO": "demo@example.com"}, clear=False),                  self.assertLogs("discord_digest_bot", level="ERROR"):
                await self.service_module.notification_service.dispatch(record={"command": "解答之書"})
        finally:
            release.set()

        self.assertIs(self.forward_calls[-1]["email_sent"], False)
        self.assertIsNone(self.forward_calls[-1]["email_message_id"])

    async def test_disabled_gmail_never_starts_a_sender_thread(self):
        with patch.object(self.service_module.asyncio, "to_thread") as to_thread,              patch.dict("os.environ", {"GMAIL_SEND_TO": "demo@example.com"}, clear=False):
            await self.service_module.notification_service.dispatch(record={"command": "解答之書"})

        to_thread.assert_not_called()
        self.assertIsNone(self.forward_calls[-1]["email_sent"])


if __name__ == "__main__":
    unittest.main()
