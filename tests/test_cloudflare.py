"""Synthetic page/button tests; these do not prove a live CF challenge passes."""

import unittest
from unittest.mock import Mock, patch

from sd_spider_utils import cloudflare as cf


class Page:
    def __init__(self, challenge=False):
        """模拟可恢复的页面及默认等待。Simulate a page and its restorable default wait."""
        self.title = "Just a moment..." if challenge else "Normal page"
        self.html = "<body></body>"
        self.get = Mock()
        self.timeout = 10
        self.set = Mock()
        self.set.timeouts.side_effect = lambda *, base: setattr(self, "timeout", base)


class GuardTests(unittest.TestCase):
    def test_normal_turnstile_form_is_not_a_challenge(self):
        page = Page()
        page.html = '<input name="cf-turnstile-response"><script src="/cdn-cgi/challenge-platform"></script>'
        with patch.object(cf, "locate_cf_button") as locate:
            self.assertFalse(cf.is_cf_page(page))
            cf.ensure_cf_cleared(page)
            locate.assert_not_called()

    def test_denied_page_stops(self):
        page = Page()
        page.title = "Access denied"
        with self.assertRaisesRegex(cf.CFError, "access_denied"):
            cf.ensure_cf_cleared(page)

    @patch.object(cf.time, "sleep")
    def test_click_once_then_return_fresh_result(self, unused):
        page = Page(True)
        button = Mock()
        button.click.side_effect = lambda: setattr(page, "title", "Normal page")
        calls = []

        @cf.cf_guard()
        def read(page):
            calls.append(1)
            return page.title

        with patch.object(cf, "locate_cf_button", return_value=button):
            self.assertEqual(read(page), "Normal page")
        button.click.assert_called_once_with()
        self.assertEqual(len(calls), 2)
        self.assertEqual(read.__name__, "read")

    @patch.object(cf.time, "sleep")
    def test_persistent_challenge_times_out_after_one_click(self, unused):
        """点击后仍未通过则超时。Time out if the challenge persists after a click."""
        page = Page(True)
        button = Mock()
        with (
            patch.object(cf.time, "monotonic", side_effect=[0, 0, 0, 0, 0, 2]),
            patch.object(cf, "locate_cf_button", return_value=button),
            self.assertRaisesRegex(cf.CFError, "timeout"),
        ):
            cf.ensure_cf_cleared(page, timeout=1)
        button.click.assert_called_once_with()

    @patch.object(cf.time, "sleep")
    def test_missing_button_times_out(self, unused):
        """无按钮且未通过时正常超时。Time out normally when no button or clearance appears."""
        with (
            patch.object(cf.time, "monotonic", side_effect=[0, 0, 0, 0, 2]),
            patch.object(cf, "locate_cf_button", return_value=None),
            self.assertRaisesRegex(cf.CFError, "timeout"),
        ):
            cf.ensure_cf_cleared(Page(True), timeout=1)

    def test_manual_fallback(self):
        page = Page(True)
        with (
            patch.object(cf.time, "monotonic", side_effect=[0, 2]),
            patch(
                "builtins.input",
                side_effect=lambda _: setattr(page, "title", "Normal page"),
            ),
        ):
            cf.ensure_cf_cleared(page, timeout=1, interactive=True)

    def test_manual_eof_stops(self):
        with (
            patch.object(cf.time, "monotonic", side_effect=[0, 2]),
            patch("builtins.input", side_effect=EOFError),
            self.assertRaisesRegex(cf.CFError, "needs_manual"),
        ):
            cf.ensure_cf_cleared(Page(True), timeout=1, interactive=True)

    def test_invalid_timeout_rejected_before_action(self):
        for value in (0, -1, float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                cf.ensure_cf_cleared(Page(), timeout=value)

    def test_keyword_and_method_binding(self):
        class Reader:
            @cf.cf_guard(page_arg="tab")
            def read(self, tab):
                return "ok"

        self.assertEqual(Reader().read(tab=Page()), "ok")

    def test_api_challenge_recovers_and_retries_once(self):
        calls = Mock(
            side_effect=[cf.CFChallenge("https://example.com/data"), {"ok": True}]
        )

        @cf.cf_guard()
        def read(page):
            return calls()

        page = Page()
        self.assertEqual(read(page=page), {"ok": True})
        self.assertEqual(calls.call_count, 2)
        page.get.assert_called_once_with(
            "https://example.com/data", retry=0, timeout=25
        )

    def test_unrelated_error_is_not_retried(self):
        calls = Mock(side_effect=ValueError("bad data"))

        @cf.cf_guard()
        def read(page):
            return calls()

        with self.assertRaisesRegex(ValueError, "bad data"):
            read(Page())
        self.assertEqual(calls.call_count, 1)

    def test_original_shadow_lookup(self):
        page = Mock()
        hidden = Mock()
        hidden.attrs = {"name": "cf-turnstile-response", "type": "hidden"}
        page.eles.return_value = [hidden]
        button = (
            hidden.parent.return_value.shadow_root.child.return_value.return_value.shadow_root.return_value
        )
        self.assertIs(cf.locate_cf_button(page), button)

    def test_fallback_shadow_lookup(self):
        page = Mock()
        page.eles.return_value = []
        frame = Mock()
        frame.tag = "iframe"
        page.ele.return_value.shadow_root.child.return_value = frame
        button = frame.return_value.shadow_root.ele.return_value
        self.assertIs(cf.locate_cf_button(page), button)

    def test_auto_clear_during_scan_stops_without_button_or_manual_input(self):
        """转圈自行结束时不扫描余下节点或等待回车。Stop scanning and never prompt after automatic clearance."""
        page = Page(True)
        clock = [0.0]
        visited = []

        class Element:
            @property
            def shadow_root(self):
                """模拟默认等待期间验证自行结束。Simulate clearance during an element's default wait."""
                visited.append(page.timeout)
                clock[0] += page.timeout
                page.title = "Normal page"
                return None

            def children(self):
                """通过后不应继续读取子节点。Children must not be read after clearance."""
                raise AssertionError("continued scanning after automatic clearance")

        page.eles = Mock(return_value=[])
        page.ele = Mock(return_value=Element())
        with (
            patch.object(cf.time, "monotonic", side_effect=lambda: clock[0]),
            patch("builtins.input") as prompt,
        ):
            cf.ensure_cf_cleared(page, timeout=1, interactive=True)
        self.assertEqual(visited, [0.05])
        self.assertEqual(page.timeout, 10)
        prompt.assert_not_called()

    def test_scan_budget_stops_recursion_and_restores_default_wait(self):
        """递归扫描耗尽预算后停止并恢复默认等待。Stop recursion at the shared deadline and restore the default wait."""
        page = Page(True)
        clock = [0.0]
        visits = []

        class Element:
            @property
            def shadow_root(self):
                """每个节点按当前等待推进时钟。Advance time by the current wait per node."""
                visits.append(page.timeout)
                clock[0] += page.timeout
                return None

            def children(self):
                """提供超过预算可检查的节点数。Provide more nodes than the budget permits."""
                return [Element() for _ in range(100)]

        page.eles = Mock(return_value=[])
        page.ele = Mock(return_value=Element())
        with (
            patch.object(cf.time, "monotonic", side_effect=lambda: clock[0]),
            patch.object(
                cf.time,
                "sleep",
                side_effect=lambda n: clock.__setitem__(0, clock[0] + n),
            ),
            self.assertRaisesRegex(cf.CFError, "timeout"),
        ):
            cf.ensure_cf_cleared(page, timeout=0.1)
        self.assertLessEqual(len(visits), 2)
        self.assertEqual(page.timeout, 10)

    def test_scan_failure_restores_default_wait(self):
        """扫描异常也要恢复调用方默认等待。Restore the caller's default wait even when lookup fails."""
        page = Page(True)
        clock = [0.0]
        with (
            patch.object(cf.time, "monotonic", side_effect=lambda: clock[0]),
            patch.object(
                cf.time,
                "sleep",
                side_effect=lambda n: clock.__setitem__(0, clock[0] + n),
            ),
            patch.object(
                cf, "locate_cf_button", side_effect=RuntimeError("navigation")
            ),
            self.assertRaisesRegex(cf.CFError, "timeout"),
        ):
            cf.ensure_cf_cleared(page, timeout=0.1)
        self.assertEqual(page.timeout, 10)


if __name__ == "__main__":
    unittest.main()
