import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

from discord_bot.features.social_preview.threads_fetch import (
    RATE_LIMIT_DEFAULT_WAIT,
    RETRY_BACKOFF,
    UA_MOBILE,
    ThreadsMedia,
    ThreadsPost,
    ThreadsShareUnresolved,
    _best_src_from_srcset,
    _extract_dom_text,
    _is_probable_profile_image,
    _rate_limit_wait,
    _resolve_threads_share_url,
    _retry_after_seconds,
    _try_requests,
    _video_mime_from_url,
    fetch_threads_post,
)

SLEEP = "discord_bot.features.social_preview.threads_fetch.time.sleep"


def share_response(url, status, location=None):
    return SimpleNamespace(url=url, status_code=status, headers={"Location": location} if location else {},
                           close=Mock())


class FakeNode:
    def __init__(self, name="span", attrs=None, children=None):
        self.name = name
        self.attrs = attrs or {}
        self.parent = None
        self._children = []
        for child in children or []:
            self.add_child(child)

    def add_child(self, child):
        self._children.append(child)
        if isinstance(child, FakeNode):
            child.parent = self

    def get(self, key, default=None):
        return self.attrs.get(key, default)

    @property
    def parents(self):
        current = self.parent
        while current is not None:
            yield current
            current = current.parent

    @property
    def children(self):
        return iter(self._children)

    def get_text(self, sep=" ", strip=False):
        parts = []

        def walk(node):
            for child in node._children:
                if isinstance(child, FakeNode):
                    if child.name == "br":
                        parts.append("\n")
                    else:
                        walk(child)
                else:
                    parts.append(str(child))

        walk(self)
        text = "".join(parts)
        if strip:
            text = " ".join(text.split())
        return text


class FakeSoup:
    def __init__(self, nodes):
        self.nodes = nodes

    def select(self, selector):
        if selector != "span[dir='auto']":
            return []
        return self.nodes


class ThreadsFetchTests(unittest.TestCase):
    def setUp(self):
        cookie_env = patch.dict("os.environ", {"THREADS_COOKIE": ""})
        cookie_env.start()
        self.addCleanup(cookie_env.stop)

    def test_first_page_attempt_uses_mobile_ua_on_www_host(self):
        url = "https://threads.net/@demo/post/abc"
        get = Mock(return_value=SimpleNamespace(status_code=200, url="https://www.threads.com/@demo/post/abc",
                                                text="<html>post</html>"))
        with patch.dict("sys.modules", {"requests": SimpleNamespace(get=get)}), patch(
            "discord_bot.features.social_preview.threads_fetch._parse_html",
            side_effect=lambda parsed_url, _html: ThreadsPost(url=parsed_url, text="正文"),
        ):
            post = _try_requests(url)
        self.assertEqual(post.text, "正文")
        get.assert_called_once()
        self.assertEqual(get.call_args.args[0], "https://www.threads.com/@demo/post/abc")
        self.assertEqual(get.call_args.kwargs["headers"]["User-Agent"], UA_MOBILE)

    def test_page_rate_limit_waits_then_repeats_same_request_once(self):
        url = "https://www.threads.com/@demo/post/abc"
        limited = lambda **headers: SimpleNamespace(status_code=429, url=url, text="", headers=headers)
        for earlier in ([], [SimpleNamespace(status_code=403, url=url, text="")]):
            with self.subTest(earlier_attempts=len(earlier)):
                get = Mock(side_effect=[*earlier, limited(), limited(),
                                        SimpleNamespace(status_code=200, url=url, text="<html>post</html>")])
                with patch.dict("sys.modules", {"requests": SimpleNamespace(get=get)}),                         patch(SLEEP) as sleep,                         self.assertLogs("discord_digest_bot", level="INFO") as logs:
                    post = _try_requests(url)
                self.assertEqual(get.call_count, len(earlier) + 2)
                retry_call, first_call = get.call_args_list[-1], get.call_args_list[-2]
                self.assertEqual(retry_call.args, first_call.args)
                self.assertEqual(retry_call.kwargs["headers"], first_call.kwargs["headers"])
                sleep.assert_called_once_with(RATE_LIMIT_DEFAULT_WAIT)
                self.assertEqual(post.preview_error, "rate_limited")
                self.assertEqual(post.debug["requests_last_status"], 429)
                self.assertEqual(post.debug["requests_attempts"], len(earlier) + 2)
                self.assertEqual(post.debug["requests_retry_after"], "none")
                self.assertEqual(post.debug["requests_rate_limit_wait"], RATE_LIMIT_DEFAULT_WAIT)
                self.assertNotIn("demo", " ".join(logs.output))

    def test_page_rate_limit_retry_can_succeed(self):
        url = "https://www.threads.com/@demo/post/abc"
        get = Mock(side_effect=[
            SimpleNamespace(status_code=429, url=url, text="", headers={"Retry-After": "4"}),
            SimpleNamespace(status_code=200, url=url, text="<html>post</html>"),
        ])
        with patch.dict("sys.modules", {"requests": SimpleNamespace(get=get)}), patch(SLEEP) as sleep,                 patch("discord_bot.features.social_preview.threads_fetch._parse_html",
                      side_effect=lambda parsed_url, _html: ThreadsPost(url=parsed_url, text="正文")),                 self.assertLogs("discord_digest_bot", level="INFO") as logs:
            post = _try_requests(url)
        self.assertEqual(post.text, "正文")
        sleep.assert_called_once_with(4)
        self.assertEqual(get.call_count, 2)
        self.assertIn("fetched after rate-limit retry: attempts=2", " ".join(logs.output))

    def test_page_rate_limit_with_long_retry_after_stops_without_waiting(self):
        url = "https://www.threads.com/@demo/post/abc"
        get = Mock(return_value=SimpleNamespace(status_code=429, url=url, text="", headers={"Retry-After": "60"}))
        with patch.dict("sys.modules", {"requests": SimpleNamespace(get=get)}), patch(SLEEP) as sleep,                 self.assertLogs("discord_digest_bot", level="WARNING") as logs:
            post = _try_requests(url)
        get.assert_called_once()
        sleep.assert_not_called()
        self.assertEqual(post.preview_error, "rate_limited")
        self.assertEqual(post.debug["requests_retry_after"], 60)
        self.assertNotIn("requests_rate_limit_wait", post.debug)
        self.assertIn("retry_after=60", " ".join(logs.output))

    def test_retry_after_parsing_and_wait_rule(self):
        future = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=20), usegmt=True)
        cases = (
            ({}, "none", RATE_LIMIT_DEFAULT_WAIT),
            ({"Retry-After": "7"}, 7, 7),
            ({"retry-after": "0"}, 0, 1),
            ({"Retry-After": "15"}, 15, 15),
            ({"Retry-After": "16"}, 16, None),
            ({"Retry-After": "soon"}, "invalid", RATE_LIMIT_DEFAULT_WAIT),
        )
        for headers, parsed, wait in cases:
            with self.subTest(headers=headers):
                value = _retry_after_seconds(SimpleNamespace(headers=headers))
                self.assertEqual(value, parsed)
                self.assertEqual(_rate_limit_wait(value), wait)
        from_date = _retry_after_seconds(SimpleNamespace(headers={"Retry-After": future}))
        self.assertTrue(18 <= from_date <= 21, from_date)
        self.assertIsNone(_rate_limit_wait(from_date))

    def test_rate_limited_page_skips_anonymous_embed_and_oembed(self):
        url = "https://www.threads.com/@demo/post/abc"
        get = Mock(return_value=SimpleNamespace(status_code=429, url=url, text="", close=Mock()))
        with patch.dict("sys.modules", {"requests": SimpleNamespace(get=get)}), patch(SLEEP):
            post = fetch_threads_post(url)
        self.assertEqual(get.call_count, 2)  # The page request and its single slow retry.
        self.assertTrue(all("/embed" not in c.args[0] and "oembed" not in c.args[0] for c in get.call_args_list))
        self.assertEqual(post.preview_error, "rate_limited")

    def test_configured_cookie_skips_anonymous_page_requests(self):
        url = "https://www.threads.com/@demo/post/abc"
        get = Mock(return_value=SimpleNamespace(status_code=429, url=url, text="", close=Mock()))
        authenticated = ThreadsPost(url=url, text="登入後正文")
        with patch.dict("sys.modules", {"requests": SimpleNamespace(get=get)}), patch(SLEEP),                 patch.dict("os.environ", {"THREADS_COOKIE": "sessionid=example"}),                 patch("discord_bot.features.social_preview.threads_cookie.try_cookie_fallback",
                      return_value=authenticated) as cookie:
            post = fetch_threads_post(url)
        self.assertEqual(get.call_count, 0)
        cookie.assert_called_once()
        self.assertEqual(post.text, "登入後正文")
        self.assertNotIn("requests_last_status", post.debug)

    def test_page_attempt_budget_limits_retryable_statuses_and_exceptions(self):
        url = "https://www.threads.com/@demo/post/abc"
        for result in (503, RuntimeError("network unavailable")):
            with self.subTest(result=result):
                get = Mock(side_effect=result) if isinstance(result, Exception) else Mock(
                    return_value=SimpleNamespace(status_code=result, url=url, text="")
                )
                with patch.dict("sys.modules", {"requests": SimpleNamespace(get=get)}), patch(
                    "discord_bot.features.social_preview.threads_fetch.time.sleep"
                ) as sleep:
                    post = _try_requests(url)
                self.assertEqual(get.call_count, 6)
                self.assertIsNone(post.text)
                self.assertEqual(sleep.call_count, 5)

    def test_page_budget_preserves_every_url_variant_success(self):
        from discord_bot.features.social_preview.threads_fetch import build_candidate_urls

        url = "https://www.threads.com/@demo/post/abc"
        for wanted in build_candidate_urls(url):
            with self.subTest(wanted=wanted):
                def respond(request_url, *, wanted=wanted, **_kwargs):
                    return SimpleNamespace(
                        status_code=200 if request_url == wanted else 403,
                        url=request_url,
                        text="<html>post</html>" if request_url == wanted else "",
                    )
                get = Mock(side_effect=respond)
                with patch.dict("sys.modules", {"requests": SimpleNamespace(get=get)}), patch(
                    "discord_bot.features.social_preview.threads_fetch._parse_html",
                    side_effect=lambda parsed_url, _html: ThreadsPost(url=parsed_url, text="正文"),
                ), patch("discord_bot.features.social_preview.threads_fetch._save_debug_html"):
                    post = _try_requests(url)
                self.assertEqual(post.text, "正文")
                self.assertLessEqual(get.call_count, 6)

    def test_exhausted_page_budget_keeps_single_oembed_fallback(self):
        url = "https://www.threads.com/@demo/post/abc"
        get = Mock(return_value=SimpleNamespace(status_code=503, url=url, text="", close=Mock()))
        with patch.dict("sys.modules", {"requests": SimpleNamespace(get=get)}), patch(
            "discord_bot.features.social_preview.threads_fetch.time.sleep"
        ):
            post = fetch_threads_post(url)
        self.assertEqual(post.debug["requests_attempts"], 6)
        self.assertEqual(get.call_count, 8)  # Six page attempts + one embed + one oEmbed.
        self.assertEqual(get.call_args_list[-2].args[0], url + "/embed")
        self.assertIn("/oembed?", get.call_args.args[0])

    def test_normal_variants_still_try_all_user_agents(self):
        from discord_bot.features.social_preview.threads_fetch import UA_DESKTOP, UA_MOBILE, UA_INSTAGRAM

        url = "https://www.threads.com/@demo/post/abc"
        for wanted in (UA_DESKTOP, UA_MOBILE, UA_INSTAGRAM):
            with self.subTest(user_agent=wanted):
                def respond(request_url, *, headers, wanted=wanted, **_kwargs):
                    success = headers["User-Agent"] == wanted
                    return SimpleNamespace(status_code=200 if success else 403, url=request_url,
                                           text="<html>post</html>" if success else "")
                get = Mock(side_effect=respond)
                with patch.dict("sys.modules", {"requests": SimpleNamespace(get=get)}), patch(
                    "discord_bot.features.social_preview.threads_fetch._parse_html",
                    side_effect=lambda parsed_url, _html: ThreadsPost(url=parsed_url, text="正文"),
                ):
                    self.assertEqual(_try_requests(url).text, "正文")
                self.assertLessEqual(get.call_count, 6)

    def test_normal_variants_retry_transient_primary_failure(self):
        url = "https://www.threads.com/@demo/post/abc"
        calls = {}
        def respond(request_url, *, headers, **_kwargs):
            pair = (request_url, headers["User-Agent"])
            calls[pair] = calls.get(pair, 0) + 1
            if pair == next(iter(calls)):
                status = 503 if calls[pair] == 1 else 200
            else:
                status = 403
            return SimpleNamespace(status_code=status, url=request_url, text="<html>post</html>" if status == 200 else "")
        get = Mock(side_effect=respond)
        with patch.dict("sys.modules", {"requests": SimpleNamespace(get=get)}), patch(
            "discord_bot.features.social_preview.threads_fetch.time.sleep"
        ), patch("discord_bot.features.social_preview.threads_fetch._parse_html",
                 side_effect=lambda parsed_url, _html: ThreadsPost(url=parsed_url, text="正文")):
            self.assertEqual(_try_requests(url).text, "正文")
        self.assertEqual(get.call_count, 5)
        self.assertEqual(max(calls.values()), 2)

    def test_single_candidate_transient_failure_can_retry_and_succeed(self):
        url = "https://www.threads.com/@demo/post/abc"
        get = Mock(side_effect=[
            SimpleNamespace(status_code=503, url=url, text=""),
            SimpleNamespace(status_code=403, url=url, text=""),
            SimpleNamespace(status_code=403, url=url, text=""),
            SimpleNamespace(status_code=200, url=url, text="<html>post</html>"),
        ])
        with patch.dict("sys.modules", {"requests": SimpleNamespace(get=get)}), patch(
            "discord_bot.features.social_preview.threads_fetch.build_candidate_urls", return_value=[url]
        ), patch("discord_bot.features.social_preview.threads_fetch.time.sleep"), patch(
            "discord_bot.features.social_preview.threads_fetch._parse_html", return_value=ThreadsPost(url=url, text="正文")
        ):
            post = _try_requests(url)
        self.assertEqual(post.text, "正文")
        self.assertEqual(get.call_count, 4)

    def test_resolve_threads_share_url_returns_canonical_post_url(self):
        share_url = "https://www.threads.com/share/BATCH_yt4N"
        canonical_url = (
            "https://www.threads.com/@waiteryoshie/post/DavTjGCEwon"
            "?xmt=tracking&slof=1"
        )
        response = SimpleNamespace(
            url=share_url,
            status_code=302,
            headers={"Location": canonical_url},
            close=Mock(),
        )
        requests_stub = SimpleNamespace(get=Mock(return_value=response))

        with patch.dict("sys.modules", {"requests": requests_stub}):
            resolved = _resolve_threads_share_url(share_url)

        self.assertEqual(
            resolved,
            "https://www.threads.com/@waiteryoshie/post/DavTjGCEwon",
        )
        requests_stub.get.assert_called_once_with(
            share_url,
            headers=unittest.mock.ANY,
            timeout=unittest.mock.ANY,
            allow_redirects=False,
            stream=True,
        )
        self.assertNotIn("User-Agent", requests_stub.get.call_args.kwargs["headers"])
        response.close.assert_called_once()

    def test_resolve_threads_share_url_rejects_non_post_redirect(self):
        share_url = "https://www.threads.com/share/BATCH_invalid"
        response = SimpleNamespace(
            url=share_url,
            status_code=302,
            headers={"Location": "https://example.com/not-a-threads-post"},
            close=Mock(),
        )
        requests_stub = SimpleNamespace(get=Mock(return_value=response))

        with patch.dict("sys.modules", {"requests": requests_stub}), patch(SLEEP) as sleep, \
                self.assertLogs("discord_digest_bot", level="WARNING"):
            with self.assertRaises(ThreadsShareUnresolved) as raised:
                _resolve_threads_share_url(share_url)

        self.assertEqual(raised.exception.outcome, "external_redirect")
        self.assertEqual(raised.exception.statuses, (302,))
        requests_stub.get.assert_called_once()
        sleep.assert_not_called()
        response.close.assert_called_once()

    def test_resolve_threads_share_url_retries_transient_response_with_mobile_ua(self):
        share_url = "https://www.threads.com/share/TEST_retry_1"
        for status, outcome in ((200, "share_page"), (429, "rate_limited"), (503, "server_error")):
            transient = share_response(share_url, status)
            redirect = share_response(share_url, 302, "https://www.threads.com/@example_user/post/TEST_post_1?xmt=t")
            requests_stub = SimpleNamespace(get=Mock(side_effect=[transient, redirect]))
            with self.subTest(status=status), patch.dict("sys.modules", {"requests": requests_stub}), \
                    patch(SLEEP) as sleep, self.assertLogs("discord_digest_bot", level="INFO") as logs:
                resolved = _resolve_threads_share_url(share_url)

            self.assertEqual(resolved, "https://www.threads.com/@example_user/post/TEST_post_1")
            first, second = requests_stub.get.call_args_list
            self.assertNotIn("User-Agent", first.kwargs["headers"])
            self.assertEqual(second.kwargs["headers"]["User-Agent"], UA_MOBILE)
            self.assertEqual(second.args[0], share_url)
            # A 429 waits the rate-limit pause; other transient outcomes keep the short backoff.
            sleep.assert_called_once_with(RATE_LIMIT_DEFAULT_WAIT if status == 429 else RETRY_BACKOFF)
            transient.close.assert_called_once()
            redirect.close.assert_called_once()
            output = " ".join(logs.output)
            self.assertIn(f"first_outcome={outcome}", output)
            self.assertIn(f"statuses={status}-302", output)
            self.assertNotIn("TEST_retry_1", output)

    def test_resolve_threads_share_url_reports_statuses_after_retry_is_exhausted(self):
        share_url = "https://www.threads.com/share/TEST_retry_2"
        responses = [share_response(share_url, 429), share_response(share_url, 200)]
        requests_stub = SimpleNamespace(get=Mock(side_effect=responses))

        with patch.dict("sys.modules", {"requests": requests_stub}), patch(SLEEP), \
                self.assertLogs("discord_digest_bot", level="WARNING") as logs:
            with self.assertRaises(ThreadsShareUnresolved) as raised:
                _resolve_threads_share_url(share_url)

        error = raised.exception
        self.assertIsInstance(error, ValueError)
        self.assertEqual(error.outcome, "share_page")
        self.assertEqual(error.statuses, (429, 200))
        self.assertEqual(error.status, 200)
        self.assertEqual(error.diagnostics(), {
            "share_outcome": "share_page", "share_statuses": "429-200",
            "share_attempts": 2, "share_http_status": 200,
            "share_retry_after": "none", "share_rate_limit_wait": RATE_LIMIT_DEFAULT_WAIT,
        })
        self.assertEqual(requests_stub.get.call_count, 2)
        for response in responses:
            response.close.assert_called_once()
        output = " ".join(logs.output)
        self.assertIn("outcome=share_page attempts=2 statuses=429-200 retry_after=none", output)
        self.assertNotIn("TEST_retry_2", output + str(error))

    def test_resolve_threads_share_url_follows_retry_after_for_rate_limits(self):
        share_url = "https://www.threads.com/share/TEST_retry_4"
        limited = lambda value: SimpleNamespace(url=share_url, status_code=429, headers={"Retry-After": value},
                                                close=Mock())
        responses = [limited("3"), limited("12")]
        requests_stub = SimpleNamespace(get=Mock(side_effect=responses))
        with patch.dict("sys.modules", {"requests": requests_stub}), patch(SLEEP) as sleep, \
                self.assertLogs("discord_digest_bot", level="INFO") as logs:
            with self.assertRaises(ThreadsShareUnresolved) as raised:
                _resolve_threads_share_url(share_url)

        sleep.assert_called_once_with(3)
        diagnostics = raised.exception.diagnostics()
        self.assertEqual(diagnostics["share_statuses"], "429-429")
        self.assertEqual(diagnostics["share_retry_after"], 12)  # The latest 429 wins.
        self.assertEqual(diagnostics["share_rate_limit_wait"], 3)
        self.assertIn("rate limited, retrying once: retry_after=3 wait=3s", " ".join(logs.output))

    def test_resolve_threads_share_url_long_retry_after_gives_up_without_waiting(self):
        share_url = "https://www.threads.com/share/TEST_retry_5"
        response = SimpleNamespace(url=share_url, status_code=429, headers={"Retry-After": "120"}, close=Mock())
        requests_stub = SimpleNamespace(get=Mock(return_value=response))
        with patch.dict("sys.modules", {"requests": requests_stub}), patch(SLEEP) as sleep, \
                self.assertLogs("discord_digest_bot", level="WARNING"):
            with self.assertRaises(ThreadsShareUnresolved) as raised:
                _resolve_threads_share_url(share_url)

        requests_stub.get.assert_called_once()
        sleep.assert_not_called()
        diagnostics = raised.exception.diagnostics()
        self.assertEqual(diagnostics["share_statuses"], "429")
        self.assertEqual(diagnostics["share_retry_after"], 120)
        self.assertNotIn("share_rate_limit_wait", diagnostics)

    def test_resolve_threads_share_url_retries_transport_errors_without_url_details(self):
        class ReadTimeout(Exception):
            pass

        share_url = "https://www.threads.com/share/TEST_retry_3"
        cases = (
            ([ReadTimeout(share_url), ConnectionError(share_url)], "network_error", "none-none"),
            ([share_response(share_url, 503), ReadTimeout(share_url)], "timeout", "503-none"),
        )
        for side_effect, outcome, statuses in cases:
            requests_stub = SimpleNamespace(get=Mock(side_effect=side_effect))
            with self.subTest(outcome=outcome), patch.dict("sys.modules", {"requests": requests_stub}), \
                    patch(SLEEP), self.assertLogs("discord_digest_bot", level="WARNING") as logs:
                with self.assertRaises(ThreadsShareUnresolved) as raised:
                    _resolve_threads_share_url(share_url)
            self.assertEqual(raised.exception.outcome, outcome)
            self.assertEqual(raised.exception.status_text, statuses)
            self.assertEqual(requests_stub.get.call_count, 2)
            self.assertNotIn("TEST_retry_3", " ".join(logs.output) + str(raised.exception))

    def test_resolve_threads_share_url_does_not_retry_definitive_redirects(self):
        share_url = "https://www.threads.com/share/TEST_final_1"
        cases = (
            ("https://www.threads.com/login?next=%2Fshare%2FTEST_final_1", "login_redirect"),
            ("https://www.threads.com/?error=invalid_post", "error_redirect"),
            ("https://www.threads.com/explore", "unexpected_redirect"),
        )
        for location, outcome in cases:
            response = share_response(share_url, 302, location)
            requests_stub = SimpleNamespace(get=Mock(return_value=response))
            with self.subTest(outcome=outcome), patch.dict("sys.modules", {"requests": requests_stub}), \
                    patch(SLEEP) as sleep, self.assertLogs("discord_digest_bot", level="WARNING"):
                with self.assertRaises(ThreadsShareUnresolved) as raised:
                    _resolve_threads_share_url(share_url)
            self.assertEqual(raised.exception.outcome, outcome)
            self.assertEqual(raised.exception.statuses, (302,))
            requests_stub.get.assert_called_once()
            sleep.assert_not_called()
            response.close.assert_called_once()

    def test_resolve_threads_share_url_does_not_retry_unexpected_status(self):
        share_url = "https://www.threads.com/share/TEST_final_2"
        requests_stub = SimpleNamespace(get=Mock(return_value=share_response(share_url, 404)))
        with patch.dict("sys.modules", {"requests": requests_stub}), patch(SLEEP) as sleep, \
                self.assertLogs("discord_digest_bot", level="WARNING"):
            with self.assertRaises(ThreadsShareUnresolved) as raised:
                _resolve_threads_share_url(share_url)
        self.assertEqual((raised.exception.outcome, raised.exception.status), ("unexpected_status", 404))
        requests_stub.get.assert_called_once()
        sleep.assert_not_called()

    @patch("discord_bot.features.social_preview.threads_fetch._try_oembed_fill")
    @patch("discord_bot.features.social_preview.threads_fetch._try_requests")
    @patch("discord_bot.features.social_preview.threads_fetch._resolve_threads_share_url")
    def test_fetch_threads_post_classifies_unresolved_share_url_without_cookie(
        self, mock_resolve_share_url, mock_try_requests, mock_try_oembed_fill,
    ):
        share_url = "https://www.threads.com/share/TEST_final_3"
        mock_resolve_share_url.side_effect = ThreadsShareUnresolved("rate_limited", [429, 429])

        with patch.dict("os.environ", {"THREADS_COOKIE": ""}), \
                patch("discord_bot.features.social_preview.threads_cookie.try_cookie_fallback") as cookie:
            post = fetch_threads_post(share_url + "/?xmt=tracking")

        self.assertEqual(post.url, share_url)
        self.assertEqual(post.preview_error, "share_unresolved")
        self.assertEqual(post.debug, {
            "share_outcome": "rate_limited", "share_statuses": "429-429",
            "share_attempts": 2, "share_http_status": 429,
        })
        mock_try_requests.assert_not_called()
        mock_try_oembed_fill.assert_not_called()
        cookie.assert_not_called()

    def test_resolve_threads_share_url_stops_before_canonical_post_redirects_to_error(self):
        share_url = "https://www.threads.com/share/TEST_share_123"
        canonical_url = (
            "https://www.threads.com/@example_user/post/TEST_post_456"
            "?xmt=tracking"
        )
        share_response = SimpleNamespace(
            url=share_url,
            status_code=302,
            headers={"Location": canonical_url},
            close=Mock(),
        )
        requests_stub = SimpleNamespace(get=Mock(return_value=share_response))

        with patch.dict("sys.modules", {"requests": requests_stub}):
            resolved = _resolve_threads_share_url(share_url)

        self.assertEqual(
            resolved,
            "https://www.threads.com/@example_user/post/TEST_post_456",
        )
        requests_stub.get.assert_called_once()
        share_response.close.assert_called_once()

    @patch("discord_bot.features.social_preview.threads_fetch._try_oembed_fill")
    @patch("discord_bot.features.social_preview.threads_fetch._try_requests")
    @patch("discord_bot.features.social_preview.threads_fetch._resolve_threads_share_url")
    def test_fetch_threads_post_resolves_share_url_before_parsing(
        self,
        mock_resolve_share_url,
        mock_try_requests,
        mock_try_oembed_fill,
    ):
        share_url = "https://www.threads.com/share/BATCH_yt4N"
        canonical_url = "https://www.threads.com/@waiteryoshie/post/DavTjGCEwon"
        mock_resolve_share_url.return_value = canonical_url
        mock_try_requests.return_value = ThreadsPost(
            url=canonical_url,
            text="分享連結貼文",
            media=[ThreadsMedia("video", "https://cdn.example.com/video.mp4")],
        )

        post = fetch_threads_post(share_url)

        self.assertEqual(post.url, canonical_url)
        mock_resolve_share_url.assert_called_once_with(share_url)
        mock_try_requests.assert_called_once_with(canonical_url)
        mock_try_oembed_fill.assert_not_called()

    def test_best_src_from_srcset_prefers_largest_width(self):
        srcset = ",".join(
            [
                "https://img.example.com/s320.jpg 320w",
                "https://img.example.com/s640.jpg 640w",
                "https://img.example.com/s1080.jpg 1080w",
            ]
        )

        self.assertEqual(
            _best_src_from_srcset(srcset),
            "https://img.example.com/s1080.jpg",
        )

    def test_is_probable_profile_image_detects_threads_avatar_cdn(self):
        item = ThreadsMedia(
            "image",
            "https://scontent.cdninstagram.com/v/t51.82787-19/12345_n.jpg?profile_pic=1",
        )

        self.assertTrue(_is_probable_profile_image(item))

    def test_video_mime_from_url_detects_mp4_with_querystring(self):
        self.assertEqual(
            _video_mime_from_url("https://cdn.example.com/path/video.mp4?token=abc"),
            "video/mp4",
        )

    def test_extract_dom_text_keeps_multiple_lines(self):
        first = FakeNode("span", {"dir": "auto"}, ["第一段"])
        second = FakeNode("span", {"dir": "auto"}, ["第二段"])
        soup = FakeSoup([first, second])
        post = ThreadsPost(url="https://www.threads.com/@demo/post/abc", author_username="demo")

        found = _extract_dom_text(post, soup)

        self.assertTrue(found)
        self.assertEqual(post.text, "第一段\n第二段")

    def test_extract_dom_text_marks_spoiler_ranges(self):
        spoiler = FakeNode("span", {"aria-label": "spoiler"}, ["雷文"])
        line = FakeNode("span", {"dir": "auto"}, ["前半段 ", spoiler, " 後半段"])
        soup = FakeSoup([line])
        post = ThreadsPost(url="https://www.threads.com/@demo/post/abc", author_username="demo")

        found = _extract_dom_text(post, soup)

        self.assertTrue(found)
        self.assertEqual(post.text, "前半段 雷文 後半段")
        self.assertEqual([(s.text, s.spoiler) for s in post.text_spans], [("前半段 ", False), ("雷文", True), (" 後半段", False)])

    def test_extract_dom_text_skips_inline_translate_control(self):
        translate_button = FakeNode("span", {"role": "button"}, ["Translate"])
        line = FakeNode("span", {"dir": "auto"}, ["做人不要那麼急拔 ", translate_button])
        soup = FakeSoup([line])
        post = ThreadsPost(url="https://www.threads.com/@demo/post/abc", author_username="demo")

        found = _extract_dom_text(post, soup)

        self.assertTrue(found)
        self.assertEqual(post.text, "做人不要那麼急拔")

    def test_extract_dom_text_skips_footer_legal_lines(self):
        content = FakeNode("span", {"dir": "auto"}, ["揠苗助長的故事告訴我們什麼？"])
        footer_1 = FakeNode("span", {"dir": "auto"}, ["© 2026"])
        footer_2 = FakeNode("span", {"dir": "auto"}, ["Threads Terms"])
        footer_3 = FakeNode("span", {"dir": "auto"}, ["Privacy Policy"])
        footer_4 = FakeNode("span", {"dir": "auto"}, ["Cookies Policy"])
        soup = FakeSoup([content, footer_1, footer_2, footer_3, footer_4])
        post = ThreadsPost(url="https://www.threads.com/@demo/post/abc", author_username="demo")

        found = _extract_dom_text(post, soup)

        self.assertTrue(found)
        self.assertEqual(post.text, "揠苗助長的故事告訴我們什麼？")

    @patch("discord_bot.features.social_preview.threads_fetch._parse_html")
    @patch(
        "discord_bot.features.social_preview.threads_fetch.build_candidate_urls",
        return_value=["https://www.threads.com/@demo/post/abc"],
    )
    def test_try_requests_marks_invalid_post_redirect_without_parsing_error_page(
        self,
        _mock_build_candidate_urls,
        mock_parse_html,
    ):
        url = "https://www.threads.com/@demo/post/abc"
        requests_stub = SimpleNamespace(
            get=Mock(
                return_value=SimpleNamespace(
                    status_code=200,
                    url="https://www.threads.com/?error=invalid_post",
                    text="<html><meta name='description' content='unrelated error page'></html>",
                )
            )
        )

        with patch.dict("sys.modules", {"requests": requests_stub}):
            post = _try_requests(url)

        self.assertEqual(post.preview_error, "invalid_post")
        self.assertIsNone(post.text)
        self.assertEqual(post.media, [])
        mock_parse_html.assert_not_called()

    @patch("discord_bot.features.social_preview.threads_fetch._parse_html")
    @patch(
        "discord_bot.features.social_preview.threads_fetch.build_candidate_urls",
        return_value=["https://www.threads.com/@demo/post/abc"],
    )
    def test_try_requests_strips_tracking_from_final_response_url(
        self,
        _mock_build_candidate_urls,
        mock_parse_html,
    ):
        clean_url = "https://www.threads.com/@demo/post/abc"
        tracked_url = f"{clean_url}?xmt=tracking&slof=1"
        requests_stub = SimpleNamespace(
            get=Mock(
                return_value=SimpleNamespace(
                    status_code=200,
                    url=tracked_url,
                    text="<html>post</html>",
                )
            )
        )
        mock_parse_html.side_effect = lambda url, _html: ThreadsPost(url=url, text="正常貼文")

        with patch.dict("sys.modules", {"requests": requests_stub}):
            post = _try_requests(clean_url)

        self.assertEqual(post.url, clean_url)
        mock_parse_html.assert_called_once_with(clean_url, "<html>post</html>")

    @patch("discord_bot.features.social_preview.threads_fetch._parse_html")
    @patch(
        "discord_bot.features.social_preview.threads_fetch.build_candidate_urls",
        return_value=["https://www.threads.com/@demo/post/abc"],
    )
    def test_try_requests_uses_later_success_after_invalid_post_redirect(
        self,
        _mock_build_candidate_urls,
        mock_parse_html,
    ):
        url = "https://www.threads.com/@demo/post/abc"
        requests_stub = SimpleNamespace(
            get=Mock(
                side_effect=[
                    SimpleNamespace(
                        status_code=200,
                        url="https://www.threads.com/?error=invalid_post",
                        text="<html>error</html>",
                    ),
                    SimpleNamespace(
                        status_code=200,
                        url=url,
                        text="<html>post</html>",
                    ),
                ]
            )
        )
        mock_parse_html.return_value = ThreadsPost(url=url, text="正常貼文")

        with patch.dict("sys.modules", {"requests": requests_stub}):
            post = _try_requests(url)

        self.assertIsNone(post.preview_error)
        self.assertEqual(post.text, "正常貼文")

    @patch("discord_bot.features.social_preview.threads_fetch._parse_html")
    @patch(
        "discord_bot.features.social_preview.threads_fetch.build_candidate_urls",
        return_value=["https://www.threads.com/@demo/post/abc"],
    )
    def test_try_requests_does_not_treat_invalid_post_text_in_normal_html_as_redirect(
        self,
        _mock_build_candidate_urls,
        mock_parse_html,
    ):
        url = "https://www.threads.com/@demo/post/abc"
        requests_stub = SimpleNamespace(
            get=Mock(
                return_value=SimpleNamespace(
                    status_code=200,
                    url=url,
                    text=r"<html><script>const route='?error\u003dinvalid_post'</script></html>",
                )
            )
        )
        mock_parse_html.return_value = ThreadsPost(url=url, text="正常貼文")

        with patch.dict("sys.modules", {"requests": requests_stub}):
            post = _try_requests(url)

        self.assertIsNone(post.preview_error)
        self.assertEqual(post.text, "正常貼文")
        mock_parse_html.assert_called_once()

    @patch("discord_bot.features.social_preview.threads_fetch._try_oembed_fill")
    @patch("discord_bot.features.social_preview.threads_fetch._try_requests")
    def test_fetch_threads_post_skips_oembed_after_invalid_post_redirect(
        self,
        mock_try_requests,
        mock_try_oembed_fill,
    ):
        url = "https://www.threads.com/@demo/post/abc"
        mock_try_requests.return_value = ThreadsPost(url=url, preview_error="invalid_post")

        post = fetch_threads_post(url)

        self.assertEqual(post.preview_error, "invalid_post")
        mock_try_oembed_fill.assert_not_called()

    @patch("discord_bot.features.social_preview.threads_fetch._save_debug_html")
    @patch("discord_bot.features.social_preview.threads_fetch._parse_html")
    @patch(
        "discord_bot.features.social_preview.threads_fetch.build_candidate_urls",
        return_value=["https://www.threads.com/@demo/post/abc"],
    )
    def test_try_requests_does_not_save_html_after_invalid_post_redirect(
        self,
        _mock_build_candidate_urls,
        mock_parse_html,
        mock_save_debug_html,
    ):
        url = "https://www.threads.com/@demo/post/abc"
        requests_stub = SimpleNamespace(
            get=Mock(
                side_effect=[
                    SimpleNamespace(status_code=200, url=url, text="<html>empty post</html>"),
                    SimpleNamespace(
                        status_code=200,
                        url="https://www.threads.com/?error=invalid_post",
                        text="<html>error</html>",
                    ),
                    SimpleNamespace(
                        status_code=200,
                        url="https://www.threads.com/?error=invalid_post",
                        text="<html>error</html>",
                    ),
                ]
            )
        )
        mock_parse_html.return_value = ThreadsPost(url=url)

        with patch.dict("sys.modules", {"requests": requests_stub}):
            post = _try_requests(url)

        self.assertEqual(post.preview_error, "invalid_post")
        mock_save_debug_html.assert_not_called()

    @patch("discord_bot.features.social_preview.threads_fetch._try_oembed_fill")
    @patch("discord_bot.features.social_preview.threads_fetch._try_requests")
    def test_fetch_threads_post_clears_fallback_media(
        self,
        mock_try_requests,
        mock_try_oembed_fill,
    ):
        url = "https://www.threads.com/@aa6301102/post/DWS_66xE__F"
        mock_try_requests.return_value = ThreadsPost(
            url=url,
            text="好期待啊啊",
            media=[
                ThreadsMedia(
                    "image",
                    "https://scontent.cdninstagram.com/v/t51.82787-19/12345_n.jpg",
                    150,
                    150,
                )
            ],
        )

        with patch("discord_bot.features.social_preview.threads_fetch._try_embed_fill"):
            post = fetch_threads_post(url)

        mock_try_oembed_fill.assert_not_called()
        self.assertEqual(post.media, [])
        self.assertEqual(post.text, "好期待啊啊")

    @patch("discord_bot.features.social_preview.threads_fetch._try_oembed_fill")
    @patch("discord_bot.features.social_preview.threads_fetch._try_requests")
    def test_fetch_threads_post_calls_oembed_without_thumbnail_for_text_only_post(
        self,
        mock_try_requests,
        mock_try_oembed_fill,
    ):
        url = "https://www.threads.com/@andy__meme/post/DWTm_hcFNwi"
        mock_try_requests.return_value = ThreadsPost(url=url, text="這篇只有文字")

        with patch("discord_bot.features.social_preview.threads_fetch._try_embed_fill"):
            post = fetch_threads_post(url)

        mock_try_oembed_fill.assert_called_once_with(mock_try_requests.return_value, allow_thumbnail=False)
        self.assertEqual(post.media, [])
        self.assertEqual(post.text, "這篇只有文字")

    @patch("discord_bot.features.social_preview.threads_fetch._try_oembed_fill")
    @patch("discord_bot.features.social_preview.threads_fetch._try_requests")
    def test_fetch_threads_post_clears_fallback_thumbnail_added_by_oembed(
        self,
        mock_try_requests,
        mock_try_oembed_fill,
    ):
        url = "https://www.threads.com/@andy__meme/post/DWTm_hcFNwi"
        mock_try_requests.return_value = ThreadsPost(url=url)

        def fill_with_avatar(post, *, allow_thumbnail):
            self.assertTrue(allow_thumbnail)
            post.media.append(
                ThreadsMedia(
                    "image",
                    "https://scontent.cdninstagram.com/v/t51.82787-19/12345_n.jpg?profile_pic=1",
                    150,
                    150,
                )
            )

        mock_try_oembed_fill.side_effect = fill_with_avatar

        with patch("discord_bot.features.social_preview.threads_fetch._try_embed_fill"):
            post = fetch_threads_post(url)

        mock_try_oembed_fill.assert_called_once()
        self.assertEqual(post.media, [])


if __name__ == "__main__":
    unittest.main()
