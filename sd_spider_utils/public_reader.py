"""有界匿名网页读取，不含站点适配。Bounded anonymous page reads without site-specific adapters."""

import math
import re
import tempfile
import time
from urllib.parse import urlsplit

from .cloudflare import CFChallenge, CFError, cf_guard


class PublicReadError(CFError):
    """表示公开读取失败，禁止以空值冒充成功。Represent failed public reads rather than fabricated empty success."""


class _TrackedPage:
    """为专有标签页记录导航尝试，其他操作保持原样。Track owned-tab navigation attempts and delegate other operations."""

    def __init__(self, page, record_request):
        """保存原标签页及请求记录器。Store the original tab and request recorder."""
        self._page, self.record_request = page, record_request

    def __getattr__(self, name):
        """转发原标签页属性。Delegate attributes to the original tab."""
        return getattr(self._page, name)

    def get(self, url, **kwargs):
        """先记录导航，再调用原标签页。Record a navigation attempt before invoking the original tab."""
        self.record_request(url, "browser_navigation")
        return self._page.get(url, **kwargs)


class PublicReader:
    """运行匿名HTTP或独立Chrome请求，限制时间与响应大小。Run anonymous HTTP or isolated Chrome reads with bounded time and size."""

    def __init__(
        self,
        *,
        allowed_hosts,
        transport="chrome",
        browser_path=None,
        headless=False,
        delay=1.5,
        cf_timeout=25,
    ):
        """配置匿名传输，浏览器按需创建。Configure anonymous transport and create the browser lazily."""
        if transport not in ("http", "chrome"):
            raise ValueError("transport must be http or chrome")
        if (
            not math.isfinite(delay)
            or delay < 0
            or not math.isfinite(cf_timeout)
            or cf_timeout <= 0
        ):
            raise ValueError("delay and cf_timeout must be finite and bounded")
        self.allowed_hosts = set(allowed_hosts)
        self.transport, self.browser_path = transport, browser_path
        self.headless, self.delay, self.cf_timeout = headless, delay, cf_timeout
        self.browser = self.page = self.profile = None
        self.last_request = 0.0
        self.requests = []

    def record_request(self, url, transport):
        """记录逻辑GET尝试，不含浏览器子资源。Record logical GET attempts, excluding browser subresources."""
        self.requests.append({"url": url, "method": "GET", "transport": transport})

    def ensure_page(self):
        """创建专有匿名页面，不连接已有用户浏览器。Create an owned anonymous page without attaching to a user's browser."""
        if self.browser is None:
            from DrissionPage import Chromium, ChromiumOptions
            from DrissionPage.common import Settings

            Settings.set_browser_connect_timeout(20)
            self.profile = tempfile.TemporaryDirectory(prefix="public-reader-")
            options = ChromiumOptions(read_file=False).auto_port()
            options.set_tmp_path(self.profile.name)
            if self.browser_path:
                options.set_browser_path(str(self.browser_path))
            options.set_retry(times=0)
            options.set_timeouts(base=1, page_load=25, script=25)
            options.set_argument("--no-first-run")
            if self.headless:
                options.headless()
            self.browser = Chromium(options)
            self.page = _TrackedPage(self.browser.new_tab(), self.record_request)
        return self.page

    def get(self, url, browser=True):
        """读取允许的公开站点；验证只等自行结束，不自动点击。Read allowed public sites; only wait for automatic challenge clearance."""
        target = urlsplit(url)
        if (
            target.scheme != "https"
            or target.hostname not in self.allowed_hosts
            or target.username
            or target.password
        ):
            raise ValueError("untrusted_url")
        time.sleep(max(0, self.delay - (time.monotonic() - self.last_request)))
        self.last_request = time.monotonic()
        if self.transport == "http" or not browser:
            import requests

            self.record_request(url, "http")
            with requests.get(
                url,
                timeout=(10, 25),
                allow_redirects=False,
                stream=True,
                headers={"User-Agent": "sd-spider-utils/PublicReader"},
            ) as response:
                if response.status_code != 200:
                    raise PublicReadError(f"HTTP_{response.status_code}")
                if response.headers.get("cf-mitigated") == "challenge":
                    raise PublicReadError("verification_required")
                content = bytearray()
                for chunk in response.iter_content(65536):
                    content.extend(chunk)
                    if len(content) > 8 * 1024 * 1024:
                        raise PublicReadError("response_too_large")
                return bytes(content)
        self.ensure_page()
        self.page.get(url, retry=0, timeout=25)
        until = time.monotonic() + self.cf_timeout
        while re.search(r"just a moment|正在验证|请稍候", self.page.title or "", re.I):
            if time.monotonic() >= until:
                raise PublicReadError("verification_required")
            time.sleep(0.5)
        if urlsplit(self.page.url).hostname != target.hostname:
            raise PublicReadError("unexpected_redirect")
        # 导航到JSON/XML时读取正文，HTML保留解析结构。Read JSON/XML bodies directly and preserve HTML structure.
        body = self.page.run_js(
            """
            const type = document.contentType;
            return /json/.test(type) ? document.body.innerText : document.documentElement.outerHTML;
        """
        )
        if len(body.encode("utf-8")) > 8 * 1024 * 1024:
            raise PublicReadError("response_too_large")
        return body

    def close(self):
        """只关闭本次创建的浏览器并删除其临时目录。Close only the browser/profile owned by this run."""
        try:
            if self.browser:
                self.browser.quit(force=False, del_data=True)
        finally:
            if self.profile:
                self.profile.cleanup()


@cf_guard()
def read_browser_json(page, path, delay=0, interactive=False, cf_timeout=25, *, origin):
    """读取可信同源 JSON，显式报告 CF 验证响应。Read trusted same-origin JSON and signal CF challenges."""
    if (
        not path.startswith("/")
        or path.startswith("//")
        or "\\" in path
        or any(ord(c) < 32 for c in path)
    ):
        raise ValueError("Only same-origin relative paths are allowed")
    expected = urlsplit(origin)
    if (
        expected.scheme != "https"
        or not expected.hostname
        or expected.username
        or expected.password
        or origin != "https://" + expected.netloc
    ):
        raise ValueError("origin must be an HTTPS origin without credentials")
    if not math.isfinite(delay) or delay < 0:
        raise ValueError("delay must be finite and nonnegative")
    current = urlsplit(page.url)
    if (
        current.scheme + "://" + current.netloc != origin
        or current.path == "/login"
        or current.path.startswith("/login/")
    ):
        raise PublicReadError("unexpected_origin_or_login_required")
    time.sleep(delay)
    record = getattr(page, "record_request", None)
    if record:
        record(origin + path, "browser_fetch")
    response = page.run_js(
        """
        const path = arguments[0];
        return fetch(path, {
          credentials: "same-origin",
          redirect: "error",
          headers: {"Accept": "application/json"},
          signal: AbortSignal.timeout(20000)
        }).then(async r => {
          const text = await r.text();
          const challenge = r.headers.get("cf-mitigated") === "challenge"
            || /<title>\\s*(Just a moment|Access denied|Attention required)/i.test(text);
          if (!r.ok || challenge) return {status:r.status, challenge};
          if (text.length > 8*1024*1024) return {status:r.status, error:"response_too_large"};
          try { return {status:r.status, data:JSON.parse(text)}; }
          catch (_) { return {status:r.status, error:"not_json"}; }
        });
    """,
        path,
        timeout=25,
    )
    if response["status"] in (401, 429):
        raise PublicReadError(
            "request_stopped: HTTP {}; {}".format(response["status"], path)
        )
    if response.get("challenge"):
        raise CFChallenge(origin + path)
    if not 200 <= response["status"] < 300 or "error" in response:
        raise PublicReadError(
            "request_stopped: HTTP {} {}; {}".format(
                response["status"], response.get("error", ""), path
            )
        )
    return response["data"]
