import asyncio
import importlib
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

from discord_bot.db import worker
from discord_bot.db.health import DatabaseHealth


class DbWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.release = threading.Event()

    async def asyncTearDown(self):
        # Free a deliberately slow call, then wait until the single worker is idle again.
        self.release.set()
        await worker.run_db_call(lambda: None, timeout=5)

    async def test_call_runs_off_the_event_loop_thread(self):
        self.assertNotEqual(await worker.run_db_call(threading.get_ident), threading.get_ident())
        self.assertEqual(await worker.run_db_call(lambda a, *, b: a + b, 1, b=2), 3)

    async def test_slow_call_times_out_and_queued_call_never_starts(self):
        started = []
        with self.assertRaises(asyncio.TimeoutError):
            await worker.run_db_call(self.release.wait, 5, timeout=0.05)
        # Queued behind the running call: its timeout cancels it before it starts.
        with self.assertRaises(asyncio.TimeoutError):
            await worker.run_db_call(started.append, "late", timeout=0.05)
        self.release.set()
        self.assertTrue(await worker.run_db_call(lambda: True, timeout=5))
        self.assertEqual(started, [])

    async def test_write_db_reports_timeout_as_not_saved(self):
        with self.assertLogs("discord_digest_bot", level="WARNING") as logs:
            self.assertFalse(await worker.write_db(self.release.wait, 5, timeout=0.05))
        self.assertIn("outcome unknown", logs.output[0])
        self.release.set()
        self.assertTrue(await worker.write_db(lambda: 1))
        self.assertFalse(await worker.write_db(lambda: None))

    async def test_sqlite_repositories_created_at_startup_work_from_the_worker(self):
        record = {"channel_id": "1001", "user_id": "2001", "command": "synthetic", "question": "q",
                  "prompt": "p", "summary": "a", "call_time": "2026-11-16T00:00:00+00:00"}
        with tempfile.TemporaryDirectory() as temp, \
             patch.dict(os.environ, {"DB_TYPE": "sqlite", "SQLITE_PATH": os.path.join(temp, "test.db")}):
            summaries = importlib.import_module("discord_bot.db.repository")
            settings = importlib.import_module("discord_bot.db.social_preview_settings_repository")
            with patch.object(summaries, "database_health", DatabaseHealth()), \
                 patch.object(settings, "database_health", DatabaseHealth()):
                summary_repository = summaries.SummaryRepository()
                settings_repository = settings.SocialPreviewSettingsRepository()
                try:
                    # Connections are opened on this thread, as bootstrap does.
                    self.assertTrue(summary_repository.init())
                    self.assertTrue(settings_repository.init())
                    self.assertTrue(await worker.write_db(summary_repository.insert_summary, record))
                    self.assertTrue(await worker.run_db_call(
                        settings_repository.set_setting, "1001", "threads", False, updated_by="42"))
                    self.assertIs(await worker.run_db_call(settings_repository.get_setting, "1001", "threads"), False)
                finally:
                    summary_repository.close()
                    settings_repository.close()

    async def test_worker_thread_health_event_reaches_the_bound_loop(self):
        health = DatabaseHealth()
        health.bind_loop(asyncio.get_running_loop())
        await worker.run_db_call(health.failed, "summaries", "sqlite", "write", error=OSError("secret"))
        event = await asyncio.wait_for(health.events.get(), timeout=2)
        self.assertEqual((event.repository, event.operation, event.recovered), ("summaries", "write", False))
        await worker.run_db_call(health.succeeded, "summaries", "sqlite", "write")
        self.assertTrue((await asyncio.wait_for(health.events.get(), timeout=2)).recovered)


class DatabaseHealthThreadingTests(unittest.TestCase):
    def test_unbound_or_closed_loop_keeps_events_for_a_later_consumer(self):
        health = DatabaseHealth()
        health.failed("summaries", "sqlite", "initialize")
        self.assertFalse(health.events.get_nowait().recovered)
        loop = asyncio.new_event_loop()
        health.bind_loop(loop)
        loop.close()
        health.succeeded("summaries", "sqlite", "initialize")
        self.assertTrue(health.events.get_nowait().recovered)


if __name__ == "__main__":
    unittest.main()
