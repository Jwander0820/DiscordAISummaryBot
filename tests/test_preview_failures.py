import asyncio
import os
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

import discord

from tests.support import isolated_discord_suite
from discord_bot.features.social_preview import facebook_preview, instagram_preview, threads_preview
from discord_bot.features.social_preview import failure_notifications as failures
from discord_bot.features.social_preview.facebook_fetch import FacebookMedia, FacebookPostData
from discord_bot.features.social_preview.instagram_fetch import InstagramMedia, InstagramPost
from discord_bot.features.social_preview.threads_fetch import ThreadsMedia, ThreadsPost, ThreadsShareUnresolved

load_tests = isolated_discord_suite(__name__)

CASES = (
    ("Threads", "threads", threads_preview, threads_preview.PreviewResult, "https://www.threads.com/@demo/post/C7pvT4Tk0gF"),
    ("Facebook", "facebook", facebook_preview, facebook_preview.FacebookPreview, "https://www.facebook.com/demo/posts/123"),
    ("Instagram", "instagram", instagram_preview, instagram_preview.InstagramPreview, "https://www.instagram.com/p/Example001"),
)


def source(url):
    return types.SimpleNamespace(
        author=types.SimpleNamespace(id=10, bot=False, nick="demo", global_name="demo"),
        channel=types.SimpleNamespace(id=20, name="general"),
        guild=types.SimpleNamespace(id=1), content=f"留言 ||{url}||", reply=AsyncMock(),
    )


def successful_preview(model, platform, url):
    embed = discord.Embed(title=platform, description="正常正文", url=url)
    embed.set_author(name="demo")
    return model(embed=embed, files=[])


class PreviewFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_stalled_botlog_is_cancelled_and_public_reply_still_completes(self):
        for platform, key, module, model, url in CASES:
            cancelled = asyncio.Event()

            async def stalled_notify(**kwargs):
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()

            error_preview = successful_preview(model, platform, url)
            error_preview.embed.description = f"{platform}預覽失敗 爛meta"
            error_preview.preview_error = "no_content"
            with self.subTest(platform=platform), patch.object(
                module, f"build_{key}_preview", new=AsyncMock(return_value=error_preview)
            ), patch.object(failures, "forward_notify_to_channel", new=AsyncMock(side_effect=stalled_notify)) as notify, \
                    patch.object(failures, "NOTIFICATION_TIMEOUT_SECONDS", 0.01), \
                    patch.object(module, "send_preview_group", new_callable=AsyncMock) as send, \
                    patch.object(module, "cleanup_source_message", new_callable=AsyncMock) as cleanup, \
                    self.assertLogs("discord_digest_bot", level="WARNING") as logs:
                message = source(url)
                handled = await asyncio.wait_for(getattr(module, f"handle_{key}_in_message")(message), timeout=1)
                self.assertTrue(handled)
                self.assertTrue(cancelled.is_set())
                notify.assert_awaited_once()
                message.reply.assert_awaited_once()
                self.assertEqual(message.reply.await_args.args[0], f"||{platform}預覽失敗 爛meta||")
                send.assert_not_awaited()
                cleanup.assert_not_awaited()
                self.assertIn("TimeoutError", " ".join(logs.output))

    async def test_unexpected_prepare_error_is_private_for_every_platform(self):
        for platform, key, module, model, url in CASES:
            with self.subTest(platform=platform), patch.object(
                module, f"build_{key}_preview", new=AsyncMock(side_effect=RuntimeError("sessionid=private-marker"))
            ), patch("discord_bot.features.social_preview.sender.send_preview_as_author", new=AsyncMock(return_value=types.SimpleNamespace(id=100))) as send, \
                    patch.object(module, "cleanup_source_message", new_callable=AsyncMock) as cleanup, \
                    patch.object(failures, "forward_notify_to_channel", new_callable=AsyncMock) as notify, \
                    self.assertLogs("discord_digest_bot", level="WARNING") as logs:
                message, bot = source(url), object()
                handled = await getattr(module, f"handle_{key}_in_message")(message, bot_client=bot)
                notify.assert_awaited_once()
                self.assertIs(notify.await_args.kwargs["bot"], bot)
                self.assertIs(notify.await_args.kwargs["source_user"], message.author)
                self.assertIs(notify.await_args.kwargs["source_channel"], message.channel)
                self.assertEqual(notify.await_args.kwargs["record"]["user_id"], "10")
                self.assertEqual(notify.await_args.kwargs["record"]["channel_id"], "20")
                self.assertIn("prepare_failed", notify.await_args.kwargs["error"])
                self.assertIn("RuntimeError", notify.await_args.kwargs["record"]["summary"])
                self.assertFalse(handled)
                public = message.reply.await_args.args[0]
                send.assert_not_awaited()
                cleanup.assert_not_awaited()
                self.assertEqual(f"||{platform}預覽失敗 爛meta||", public)
                self.assertNotIn("private-marker", public + str(notify.await_args) + " ".join(logs.output))

    async def test_delivery_error_reports_once_and_preserves_source_even_if_reply_fails(self):
        for platform, key, module, model, url in CASES:
            for reply_fails in (False, True):
                with self.subTest(platform=platform, reply_fails=reply_fails), patch.object(
                    module, f"build_{key}_preview", new=AsyncMock(return_value=successful_preview(model, platform, url))
                ), patch.object(module, "send_preview_group", new=AsyncMock(side_effect=RuntimeError("private-media-url"))), \
                        patch.object(module, "cleanup_source_message", new_callable=AsyncMock) as cleanup, \
                        patch.object(failures, "forward_notify_to_channel", new_callable=AsyncMock) as notify, \
                        self.assertLogs("discord_digest_bot", level="ERROR"):
                    message = source(url)
                    if reply_fails:
                        message.reply.side_effect = RuntimeError("reply blocked")
                    self.assertFalse(await getattr(module, f"handle_{key}_in_message")(message))
                    notify.assert_awaited_once()
                    self.assertIn("send_failed", notify.await_args.kwargs["error"])
                    self.assertNotIn("private-media-url", str(notify.await_args))
                    self.assertEqual(message.reply.await_args.args[0], f"||{platform}預覽失敗 爛meta||")
                    cleanup.assert_not_awaited()

    async def test_cleanup_exception_preserves_delivered_preview_without_failure_reply(self):
        for platform, key, module, model, url in CASES:
            with self.subTest(platform=platform), patch.object(
                module, f"build_{key}_preview", new=AsyncMock(return_value=successful_preview(model, platform, url))
            ), patch.object(module, "send_preview_group", new_callable=AsyncMock), \
                    patch.object(module, "cleanup_source_message", new=AsyncMock(side_effect=RuntimeError("cleanup failed"))), \
                    patch.object(failures, "forward_notify_to_channel", new_callable=AsyncMock) as notify, \
                    self.assertLogs("discord_digest_bot", level="ERROR"):
                message = source(url)
                self.assertTrue(await getattr(module, f"handle_{key}_in_message")(message))
                notify.assert_awaited_once()
                self.assertIn("cleanup_failed", notify.await_args.kwargs["error"])
                message.reply.assert_not_awaited()

    async def test_empty_content_and_unrenderable_media_reply_and_keep_source(self):
        for platform, key, module, model, url in CASES:
            for media_fails in (False, True):
                media_url = "https://scontent.xx.fbcdn.net/photo.jpg"
                if platform == "Threads":
                    post = ThreadsPost(url=url, media=[ThreadsMedia("image", media_url)] if media_fails else [])
                elif platform == "Instagram":
                    post = InstagramPost(url=url, shortcode="Example001", media=[InstagramMedia("image", media_url)] if media_fails else [])
                else:
                    post = FacebookPostData(url=url, media=[FacebookMedia("image", media_url)] if media_fails else [])
                fetch_patch = patch.object(module, "_fetch_og_data", new=AsyncMock(return_value=post)) if platform == "Facebook" else \
                    patch.object(module.asyncio, "to_thread", new=AsyncMock(return_value=post))
                with self.subTest(platform=platform, media_fails=media_fails), fetch_patch, \
                        patch.object(module, "_download_bytes", new=AsyncMock(return_value=None)), \
                        patch.object(module, "cleanup_source_message", new_callable=AsyncMock) as cleanup, \
                        patch("discord_bot.features.social_preview.sender.send_preview_as_author", new=AsyncMock(return_value=types.SimpleNamespace(id=100))) as send, \
                        patch.object(failures, "forward_notify_to_channel", new_callable=AsyncMock) as notify:
                    message = source(url)
                    self.assertTrue(await getattr(module, f"handle_{key}_in_message")(message))
                    notify.assert_awaited_once()
                    self.assertEqual(message.reply.await_args.args[0], f"||{platform}預覽失敗 爛meta||")
                    send.assert_not_awaited()
                    cleanup.assert_not_awaited()

    async def test_success_has_no_failure_notification(self):
        for platform, key, module, model, url in CASES:
            with self.subTest(platform=platform), patch.object(
                module, f"build_{key}_preview", new=AsyncMock(return_value=successful_preview(model, platform, url))
            ), patch.object(module, "send_preview_group", new_callable=AsyncMock), \
                    patch.object(module, "cleanup_source_message", new_callable=AsyncMock), \
                    patch.object(failures, "forward_notify_to_channel", new_callable=AsyncMock) as notify:
                self.assertTrue(await getattr(module, f"handle_{key}_in_message")(source(url)))
                notify.assert_not_awaited()

    async def test_unknown_reason_and_exception_details_are_not_forwarded(self):
        for platform, _, _, _, url in CASES:
            with self.subTest(platform=platform), patch.object(failures, "forward_notify_to_channel", new_callable=AsyncMock) as notify:
                await failures.notify_preview_failure(
                    source(url), platform=platform, url=url + "?access_token=private-token&v=123#private-fragment",
                    reason="sessionid=private-cookie", exception=RuntimeError("private-response-body"),
                    trace_id="trace\nprivate-header",
                )
                notify.assert_awaited_once()
                self.assertIn("unknown_error", notify.await_args.kwargs["error"])
                self.assertNotIn("private-", str(notify.await_args))
                self.assertEqual(notify.await_args.kwargs["record"]["question"], url + "?v=123")

    async def test_all_platforms_forward_to_configured_guild_without_mentions(self):
        for platform, _, _, _, url in CASES:
            with self.subTest(platform=platform), patch.dict(os.environ, {
                "DISCORD_NOTIFY_FORWARD_CHANNEL_ID": "456", "DISCORD_NOTIFY_FORWARD_GUILD_ID": "99",
            }):
                channel = types.SimpleNamespace(send=AsyncMock())
                guild = types.SimpleNamespace(get_channel=Mock(return_value=channel))
                bot = types.SimpleNamespace(get_guild=Mock(return_value=guild))
                await failures.notify_preview_failure(source(url), platform=platform, url=url,
                                                      reason="send_failed", bot_client=bot)
                bot.get_guild.assert_called_once_with(99)
                guild.get_channel.assert_called_once_with(456)
                channel.send.assert_awaited_once()
                self.assertIn(f"{platform} 預覽", channel.send.await_args.args[0])
                self.assertIn("使用者: `demo（10）`", channel.send.await_args.args[0])
                self.assertIn("來源頻道: `general（20）`", channel.send.await_args.args[0])
                self.assertEqual(channel.send.await_args.kwargs["allowed_mentions"].to_dict()["parse"], [])

    async def _run_unresolved_share(self, outcome, statuses):
        url = "https://www.threads.com/share/Example_share_1"
        unresolved = ThreadsShareUnresolved(outcome, statuses)
        with patch.dict(os.environ, {"THREADS_COOKIE": ""}), patch("discord_bot.features.social_preview.threads_fetch._resolve_threads_share_url",
                   side_effect=unresolved), \
                patch("discord_bot.features.social_preview.threads_fetch._try_requests") as fetch_page, \
                patch("discord_bot.features.social_preview.sender.send_preview_as_author",
                      new=AsyncMock(return_value=types.SimpleNamespace(id=100))) as send, \
                patch.object(threads_preview, "cleanup_source_message", new_callable=AsyncMock) as cleanup, \
                patch.object(failures, "forward_notify_to_channel", new_callable=AsyncMock) as notify, \
                self.assertLogs("discord_digest_bot", level="WARNING") as logs:
            message = source(url)
            self.assertTrue(await threads_preview.handle_threads_in_message(message))
        fetch_page.assert_not_called()
        notify.assert_awaited_once()
        message.reply.assert_awaited_once()
        send.assert_not_awaited()
        cleanup.assert_not_awaited()
        return url, message, notify, logs

    async def test_unresolved_threads_share_page_is_reported_as_invalid_link(self):
        url, message, notify, logs = await self._run_unresolved_share("share_page", [200, 200])
        error = notify.await_args.kwargs["error"]
        self.assertTrue(error.startswith("invalid_link: "), error)
        self.assertNotIn("prepare_failed", error)
        record = notify.await_args.kwargs["record"]
        self.assertTrue(record["summary"].startswith("http_status=200 "), record["summary"])
        self.assertIn("link_check=share_page fetch_error=share_unresolved share_outcome=share_page "
                      "share_statuses=200-200 share_attempts=2", record["summary"])
        self.assertEqual(record["question"], url)
        self.assertIn("reason=invalid_link", " ".join(logs.output))
        reply = message.reply.await_args.args[0]
        self.assertTrue(reply.startswith("||") and reply.endswith("||"), reply)
        self.assertIn(reply[2:-2], failures.INVALID_LINK_MESSAGES["Threads"])

    async def test_unresolved_threads_share_rate_limited_stays_share_unresolved(self):
        url, message, notify, logs = await self._run_unresolved_share("rate_limited", [429, 429])
        error = notify.await_args.kwargs["error"]
        self.assertTrue(error.startswith("share_unresolved: "), error)
        self.assertNotIn("prepare_failed", error)
        summary = notify.await_args.kwargs["record"]["summary"]
        self.assertTrue(summary.startswith("http_status=429 "), summary)
        self.assertIn("share_outcome=rate_limited", summary)
        self.assertNotIn("link_check", summary)
        self.assertEqual(notify.await_args.kwargs["record"]["question"], url)
        self.assertEqual(message.reply.await_args.args[0], "||Threads預覽失敗 爛meta||")

    async def test_mistyped_post_code_failure_replies_invalid_link_and_keeps_source(self):
        url = "https://www.threads.com/@demo/post/C7pvT4Tk0gFx"
        failed = ThreadsPost(url=url, preview_error="cookie_fetch_failed",
                             debug={"cookie_status": 302, "cookie_redirect": "error_page"})
        with patch("discord_bot.features.social_preview.threads_cookie.fetch_with_cookie", return_value=failed), \
                patch("discord_bot.features.social_preview.threads_fetch._try_requests",
                      return_value=ThreadsPost(url=url)), \
                patch("discord_bot.features.social_preview.threads_fetch._try_embed_fill"), \
                patch("discord_bot.features.social_preview.threads_fetch._try_oembed_fill"), \
                patch.dict("os.environ", {"THREADS_COOKIE": "sessionid=synthetic-test-only"}), \
                patch("discord_bot.features.social_preview.sender.send_preview_as_author",
                      new=AsyncMock(return_value=types.SimpleNamespace(id=100))) as send, \
                patch.object(threads_preview, "cleanup_source_message", new_callable=AsyncMock) as cleanup, \
                patch.object(failures.random, "choice", side_effect=lambda seq: seq[1]) as choice, \
                patch.object(failures, "forward_notify_to_channel", new_callable=AsyncMock) as notify:
            message = source(url)
            self.assertTrue(await threads_preview.handle_threads_in_message(message))

        choice.assert_called_once_with(failures.INVALID_LINK_MESSAGES["Threads"])
        self.assertEqual(len(failures.INVALID_LINK_MESSAGES["Threads"]), 3)
        self.assertEqual(message.reply.await_args.args[0], f"||{failures.INVALID_LINK_MESSAGES['Threads'][1]}||")
        notify.assert_awaited_once()
        self.assertTrue(notify.await_args.kwargs["error"].startswith("invalid_link: "))
        summary = notify.await_args.kwargs["record"]["summary"]
        self.assertIn("link_check=code_length code_length=12 fetch_error=cookie_fetch_failed", summary)
        self.assertLess(summary.index("fetch_error=cookie_fetch_failed"), summary.index("cookie_status=302"))
        self.assertIn("cookie_status=302 cookie_redirect=error_page", summary)
        send.assert_not_awaited()
        cleanup.assert_not_awaited()

    async def test_mistyped_post_code_with_successful_fetch_renders_normal_preview(self):
        url = "https://www.threads.com/@demo/post/C7pvT4Tk0gFx"
        post = ThreadsPost(url=url, text="正常正文")
        with patch("discord_bot.features.social_preview.threads_preview.asyncio.to_thread",
                   new=AsyncMock(return_value=post)), \
                patch("discord_bot.features.social_preview.sender.send_preview_as_author",
                      new=AsyncMock(return_value=types.SimpleNamespace(id=100))) as send, \
                patch.object(threads_preview, "cleanup_source_message", new_callable=AsyncMock), \
                patch.object(failures, "forward_notify_to_channel", new_callable=AsyncMock) as notify:
            message = source(url)
            self.assertTrue(await threads_preview.handle_threads_in_message(message))
        notify.assert_not_awaited()
        message.reply.assert_not_awaited()
        send.assert_awaited_once()

    async def test_mistyped_post_code_prepare_exception_still_replies_fixed_text(self):
        url = "https://www.threads.com/@demo/post/C7pvT4Tk0gFx"
        with patch.object(threads_preview, "build_threads_preview",
                          new=AsyncMock(side_effect=RuntimeError("boom"))), \
                patch.object(failures, "forward_notify_to_channel", new_callable=AsyncMock) as notify, \
                self.assertLogs("discord_digest_bot", level="WARNING"):
            message = source(url)
            self.assertFalse(await threads_preview.handle_threads_in_message(message))
        self.assertEqual(message.reply.await_args.args[0], "||Threads預覽失敗 爛meta||")
        self.assertIn("prepare_failed", notify.await_args.kwargs["error"])

    async def test_rate_limited_threads_page_reports_429_and_keeps_source(self):
        url = "https://www.threads.com/@demo/post/C7pvT4Tk0gF"
        limited = ThreadsPost(url=url, preview_error="rate_limited",
                              debug={"requests_last_status": 429, "requests_attempts": 2,
                                     "requests_retry_after": 12, "requests_rate_limit_wait": 10})
        with patch("discord_bot.features.social_preview.threads_fetch._try_requests", return_value=limited), \
                patch("discord_bot.features.social_preview.threads_fetch._try_embed_fill") as embed, \
                patch("discord_bot.features.social_preview.threads_fetch._try_oembed_fill") as oembed, \
                patch.dict("os.environ", {"THREADS_COOKIE": ""}), \
                patch("discord_bot.features.social_preview.sender.send_preview_as_author",
                      new=AsyncMock(return_value=types.SimpleNamespace(id=100))) as send, \
                patch.object(threads_preview, "cleanup_source_message", new_callable=AsyncMock) as cleanup, \
                patch.object(failures, "forward_notify_to_channel", new_callable=AsyncMock) as notify:
            message = source(url)
            self.assertTrue(await threads_preview.handle_threads_in_message(message))

        embed.assert_not_called()
        oembed.assert_not_called()
        error = notify.await_args.kwargs["error"]
        self.assertTrue(error.startswith("rate_limited: "), error)
        self.assertEqual(notify.await_args.kwargs["record"]["summary"],
                         "http_status=429 requests_attempts=2 requests_retry_after=12 requests_rate_limit_wait=10")
        # source() wraps the link in a spoiler, so the reply is spoilered too.
        self.assertEqual(message.reply.await_args.args[0], "||Threads預覽失敗 爛meta||")
        send.assert_not_awaited()
        cleanup.assert_not_awaited()

    async def test_cookie_redirect_diagnostics_reach_botlog_summary(self):
        url = "https://www.threads.com/@demo/post/C7pvT4Tk0gF"
        failed = ThreadsPost(url=url, preview_error="cookie_fetch_failed",
                             debug={"cookie_status": 302, "cookie_redirect": "error_page",
                                    "anonymous_fallback": "no_content"})
        with patch("discord_bot.features.social_preview.threads_cookie.fetch_with_cookie", return_value=failed), \
                patch("discord_bot.features.social_preview.threads_fetch._try_requests",
                      return_value=ThreadsPost(url=url)), \
                patch("discord_bot.features.social_preview.threads_fetch._try_embed_fill"), \
                patch("discord_bot.features.social_preview.threads_fetch._try_oembed_fill"), \
                patch.dict("os.environ", {"THREADS_COOKIE": "sessionid=synthetic-test-only"}), \
                patch("discord_bot.features.social_preview.sender.send_preview_as_author",
                      new=AsyncMock(return_value=types.SimpleNamespace(id=100))) as send, \
                patch.object(threads_preview, "cleanup_source_message", new_callable=AsyncMock), \
                patch.object(failures, "forward_notify_to_channel", new_callable=AsyncMock) as notify:
            message = source(url)
            self.assertTrue(await threads_preview.handle_threads_in_message(message))

        notify.assert_awaited_once()
        self.assertTrue(notify.await_args.kwargs["error"].startswith("cookie_fetch_failed: "))
        self.assertIn("cookie_status=302 cookie_redirect=error_page anonymous_fallback=no_content",
                      notify.await_args.kwargs["record"]["summary"])
        send.assert_not_awaited()

    async def test_failure_details_only_forward_safe_fixed_codes(self):
        url = "https://www.threads.com/share/Example_share_2"
        with patch.object(failures, "forward_notify_to_channel", new_callable=AsyncMock) as notify:
            await failures.notify_preview_failure(
                source(url), platform="Threads", url=url, reason="share_unresolved", http_status=429,
                details={
                    "share_outcome": "rate_limited", "share_attempts": 2, "share_statuses": "429\nprivate-body",
                    "http_status": 999, "Bad Key": "private-key", "share_flag": True, "share_note": None,
                },
            )
        notify.assert_awaited_once()
        self.assertEqual(notify.await_args.kwargs["record"]["summary"],
                         "http_status=429 share_outcome=rate_limited share_attempts=2")
        self.assertNotIn("private-", str(notify.await_args))

    async def test_excess_tracking_parameters_do_not_prevent_failure_notification(self):
        url = "https://www.facebook.com/demo/posts/123"
        with patch.object(failures, "forward_notify_to_channel", new_callable=AsyncMock) as notify:
            await failures.notify_preview_failure(source(url), platform="Facebook", reason="login_required",
                                                  url=url + "?" + "&".join(f"tracking{i}=value" for i in range(101)))
        notify.assert_awaited_once()
        self.assertEqual(notify.await_args.kwargs["record"]["question"], url)


if __name__ == "__main__":
    unittest.main()
