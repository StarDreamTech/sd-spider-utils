"""匿名传输的边界、计数和清理测试。Test anonymous transport boundaries, counting and cleanup."""

import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sd_spider_utils.public_reader import (
    PublicReader,
    PublicReadError,
    _TrackedPage,
    read_browser_json,
)


class PublicReaderTests(unittest.TestCase):
    def test_http_is_bounded_and_never_redirects(self):
        """直接请求限大小、限时间并禁跳转。Direct reads enforce size/time bounds and disable redirects."""
        reader = PublicReader(allowed_hosts={"example.com"}, transport="http", delay=0)
        response = Mock(status_code=200, headers={})
        response.iter_content.return_value = [b"hello", b" world"]
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        with patch("requests.get", return_value=response) as get:
            self.assertEqual(reader.get("https://example.com/data"), b"hello world")
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        self.assertTrue(get.call_args.kwargs["stream"])
        self.assertEqual(get.call_args.kwargs["timeout"], (10, 25))
        self.assertEqual(
            reader.requests,
            [{"url": "https://example.com/data", "method": "GET", "transport": "http"}],
        )
        response.__exit__.assert_called_once()

    def test_failed_and_oversized_http_are_counted_and_closed(self):
        """失败尝试也计数且关闭响应。Count failed attempts and close their responses."""
        for status, headers, chunks, message in (
            (429, {}, [], "HTTP_429"),
            (200, {"cf-mitigated": "challenge"}, [], "verification_required"),
            (200, {}, [b"x" * (8 * 1024 * 1024 + 1)], "response_too_large"),
        ):
            with self.subTest(message=message):
                reader = PublicReader(
                    allowed_hosts={"example.com"}, transport="http", delay=0
                )
                response = Mock(status_code=status, headers=headers)
                response.iter_content.return_value = chunks
                response.__enter__ = Mock(return_value=response)
                response.__exit__ = Mock(return_value=False)
                with (
                    patch("requests.get", return_value=response),
                    self.assertRaisesRegex(PublicReadError, message),
                ):
                    reader.get("https://example.com/")
                self.assertEqual(len(reader.requests), 1)
                response.__exit__.assert_called_once()

    def test_untrusted_urls_do_not_issue_requests(self):
        """域名、协议、凭据不可信时不请求。Reject untrusted hosts, schemes and embedded credentials before requesting."""
        reader = PublicReader(allowed_hosts={"example.com"}, transport="http", delay=0)
        with patch("requests.get") as get:
            for url in (
                "http://example.com/",
                "https://elsewhere.com/",
                "https://user:pass@example.com/",
            ):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    reader.get(url)
        get.assert_not_called()
        self.assertEqual(reader.requests, [])

    def test_browser_navigation_reuses_one_owned_tab(self):
        """复用本次的匿名标签页，退出后删除专有目录。Reuse the owned anonymous tab and remove its profile on exit."""
        reader = PublicReader(allowed_hosts={"example.com"}, delay=0)
        page = Mock(title="Example", url="https://example.com/")
        page.run_js.return_value = "<html>ok</html>"
        browser = Mock()
        browser.new_tab.return_value = page
        with patch("DrissionPage.Chromium", return_value=browser) as chromium:
            self.assertEqual(reader.get("https://example.com/"), "<html>ok</html>")
            reader.get("https://example.com/")
            profile = reader.profile.name
            reader.close()
        from pathlib import Path

        self.assertFalse(Path(profile).exists())
        chromium.assert_called_once()
        browser.new_tab.assert_called_once()
        browser.quit.assert_called_once_with(force=False, del_data=True)
        self.assertEqual(
            [r["transport"] for r in reader.requests], ["browser_navigation"] * 2
        )

    def test_browser_redirect_and_quit_failure_cleanup(self):
        """拒绝跨域结果，退出异常仍清理目录。Reject cross-origin results and clean profiles after shutdown errors."""
        reader = PublicReader(allowed_hosts={"example.com"}, delay=0)
        reader.browser = Mock()
        reader.page = _TrackedPage(
            SimpleNamespace(get=Mock(), title="Example", url="https://elsewhere.com/"),
            reader.record_request,
        )
        reader.profile = Mock()
        with self.assertRaisesRegex(PublicReadError, "unexpected_redirect"):
            reader.get("https://example.com/")
        reader.browser.quit.side_effect = RuntimeError("test")
        with self.assertRaises(RuntimeError):
            reader.close()
        reader.profile.cleanup.assert_called_once()
        self.assertEqual(len(reader.requests), 1)

    def test_json_challenge_recovery_counts_navigation_and_retry(self):
        """恢复包含接口重试及中间导航，三次都记录。Count the original fetch, recovery navigation and retried fetch."""
        reader = PublicReader(allowed_hosts={"example.com"}, delay=0)
        page = Mock(url="https://example.com/", title="Example", html="<html></html>")
        page.run_js.side_effect = [
            {"status": 403, "challenge": True},
            {"status": 200, "data": {"ok": True}},
        ]
        page = _TrackedPage(page, reader.record_request)
        self.assertEqual(
            read_browser_json(page, "/api", origin="https://example.com"), {"ok": True}
        )
        self.assertEqual(
            [r["transport"] for r in reader.requests],
            ["browser_fetch", "browser_navigation", "browser_fetch"],
        )

    def test_json_429_and_invalid_origin_never_retry(self):
        """限流只请求一次，非法来源不请求。Rate limits stop after one attempt and invalid origins never fetch."""
        reader = PublicReader(allowed_hosts={"example.com"}, delay=0)
        raw = Mock(url="https://example.com/", title="Example", html="<html></html>")
        raw.run_js.return_value = {"status": 429, "challenge": True}
        page = _TrackedPage(raw, reader.record_request)
        with self.assertRaisesRegex(PublicReadError, "HTTP 429"):
            read_browser_json(page, "/api", origin="https://example.com")
        self.assertEqual(len(reader.requests), 1)
        raw.run_js.reset_mock()
        for path, origin in (
            ("//evil.test/", "https://example.com"),
            ("/api", "https://user@example.com"),
            ("/api", "https://example.com/"),
        ):
            with self.assertRaises(ValueError):
                read_browser_json(page, path, origin=origin)
        raw.run_js.assert_not_called()
        raw.get.assert_not_called()

    def test_public_imports_do_not_load_optional_transports(self):
        """基础导入不加载HTTP或浏览器可选依赖。Base imports do not load optional HTTP/browser dependencies."""
        subprocess.run(
            [
                sys.executable,
                "-c",
                "from sd_spider_utils import PublicReader, read_browser_json; import sys; assert 'requests' not in sys.modules and 'DrissionPage' not in sys.modules",
            ],
            check=True,
        )


if __name__ == "__main__":
    unittest.main()
