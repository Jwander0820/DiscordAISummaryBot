import unittest

from discord_bot.features.social_preview.threads_fetch import ThreadsPost
from discord_bot.features.social_preview.threads_link_check import (
    THREADS_LAUNCH_MS,
    FUTURE_TOLERANCE_MS,
    INSTAGRAM_ID_EPOCH_MS,
    post_code_check,
    suspected_typo,
)

NOW_MS = 1796428800000  # 2026-12-05T00:00:00Z
VALID = "C7pvT4Tk0gF"


def code_for(created_ms):
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    value = (created_ms - INSTAGRAM_ID_EPOCH_MS) << 23
    chars = []
    for _ in range(11):
        value, index = divmod(value, 64)
        chars.append(alphabet[index])
    assert value == 0
    return "".join(reversed(chars))


class PostCodeCheckTests(unittest.TestCase):
    def test_table(self):
        cases = (
            (VALID, None),
            ("C7pvT4Tk0gG", None),
            ("C7pvT4Tk0gH", None),
            ("C7pvT4Tk0g", "code_length"),
            ("C7pvT4Tk0gFx", "code_length"),
            ("C7pvT4Tk0gFxyzabcdef", "code_length"),
            ("", "code_length"),
            ("C7pvT4Tk0g.", "code_charset"),
            ("C7pvT4Tk0g ", "code_charset"),
            ("Cs7UXoTk0gF", "code_time_past"),
            ("DntRwATk0gF", "code_time_future"),
        )
        for code, expected in cases:
            with self.subTest(code=code):
                self.assertEqual(post_code_check(code, now_ms=NOW_MS), expected)

    def test_time_boundaries(self):
        self.assertIsNone(post_code_check(code_for(THREADS_LAUNCH_MS), now_ms=NOW_MS))
        self.assertEqual(post_code_check(code_for(THREADS_LAUNCH_MS - 1), now_ms=NOW_MS), "code_time_past")
        self.assertIsNone(post_code_check(code_for(NOW_MS + FUTURE_TOLERANCE_MS - 1000), now_ms=NOW_MS))
        self.assertEqual(post_code_check(code_for(NOW_MS + FUTURE_TOLERANCE_MS + 10000), now_ms=NOW_MS),
                         "code_time_future")

    def test_future_within_tolerance_is_not_flagged(self):
        self.assertIsNone(post_code_check(code_for(NOW_MS + 60 * 60 * 1000), now_ms=NOW_MS))

    def test_default_clock_accepts_valid_code(self):
        self.assertIsNone(post_code_check(VALID))


class SuspectedTypoTests(unittest.TestCase):
    def check(self, url, post=None):
        return suspected_typo(url, post or ThreadsPost(url=url), now_ms=NOW_MS)

    def test_post_urls(self):
        base = "https://www.threads.com/@demo/post/"
        self.assertIsNone(self.check(base + VALID))
        self.assertIsNone(self.check(base + VALID + "/"))
        self.assertIsNone(self.check(base + VALID + "?xmt=tracking"))
        self.assertEqual(self.check(base + VALID + "x"), {"link_check": "code_length", "code_length": 12})
        self.assertEqual(self.check(base + VALID + "x/"), {"link_check": "code_length", "code_length": 12})
        self.assertEqual(self.check(base + "Cs7UXoTk0gF"), {"link_check": "code_time_past", "code_length": 11})

    def test_share_links(self):
        url = "https://www.threads.com/share/Example_share_1"
        page = ThreadsPost(url=url, preview_error="share_unresolved", debug={"share_outcome": "share_page"})
        limited = ThreadsPost(url=url, preview_error="share_unresolved", debug={"share_outcome": "rate_limited"})
        other_error = ThreadsPost(url=url, preview_error="no_content", debug={"share_outcome": "share_page"})
        self.assertEqual(self.check(url, page), {"link_check": "share_page"})
        self.assertIsNone(self.check(url, limited))
        self.assertIsNone(self.check(url, other_error))
        self.assertIsNone(self.check(url))

    def test_other_urls_are_not_flagged(self):
        self.assertIsNone(self.check("https://www.threads.com/@demo"))
        self.assertIsNone(self.check("https://example.com/post/abc"))


if __name__ == "__main__":
    unittest.main()
