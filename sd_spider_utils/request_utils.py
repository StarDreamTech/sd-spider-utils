import logging
import time

logger = logging.getLogger(__name__)

# Vercel 安全验证页的提示文案（中英文）
CHECKPOINT_WAITING = ("我们正在验证您的浏览器", "We're verifying your browser")
CHECKPOINT_FAILED = ("无法验证您的浏览器", "Failed to verify your browser")


def request_with_requests_go(
    url,
    method="GET",
    headers=None,
    proxy=None,
    timeout=30,
    tls_config=None,
    **kwargs,
):
    """使用 requests-go 发起带浏览器 TLS 指纹的 HTTP 请求。

    :param url: 请求地址
    :param method: HTTP 请求方法
    :param headers: 请求头字典
    :param proxy: HTTP/HTTPS 共用的代理链接
    :param timeout: 请求超时秒数
    :param tls_config: TLS 指纹配置，默认使用最新版 Chrome
    :param kwargs: 传给 requests-go 的其他请求参数
    :return: requests-go Response 对象
    """
    if timeout <= 0:
        raise ValueError("timeout 必须大于 0")

    import requests_go

    if tls_config is None:
        tls_config = requests_go.tls_config.TLS_CHROME_LATEST
    if proxy:
        kwargs["proxies"] = {"http": proxy, "https": proxy}
    return requests_go.request(
        method=method.upper(),
        url=url,
        headers=headers,
        timeout=timeout,
        tls_config=tls_config,
        **kwargs,
    )


def request_with_curl_cffi(
    url,
    method="GET",
    headers=None,
    proxy=None,
    timeout=30,
    impersonate="chrome",
    **kwargs,
):
    """使用 curl_cffi 发起支持浏览器指纹模拟的 HTTP 请求。

    :param url: 请求地址
    :param method: HTTP 请求方法
    :param headers: 请求头字典
    :param proxy: HTTP/HTTPS 共用的代理链接
    :param timeout: 请求超时秒数
    :param impersonate: 浏览器指纹，chrome 表示当前版本支持的最新版 Chrome
    :param kwargs: 传给 curl_cffi.requests 的其他请求参数
    :return: curl_cffi Response 对象
    """
    if timeout <= 0:
        raise ValueError("timeout 必须大于 0")

    from curl_cffi import requests

    return requests.request(
        method=method.upper(),
        url=url,
        headers=headers,
        proxy=proxy,
        timeout=timeout,
        impersonate=impersonate,
        **kwargs,
    )


CLIENTS = ("requests", "curl_cffi", "requests_go")
_RETRY_STATUSES = (429, 500, 502, 503, 504)


class ProxyRotationError(RuntimeError):
    """一轮代理都没有得到可接受的响应。"""

    def __init__(self, attempts):
        self.attempts = tuple(attempts)
        super().__init__(f"代理轮换 {len(self.attempts)} 次后仍失败")


def request_with_client(
    url,
    client="requests",
    method="GET",
    headers=None,
    proxy=None,
    timeout=30,
    **kwargs,
):
    """用指定请求库发请求。

    :param url: 请求地址
    :param client: requests、curl_cffi 或 requests_go
    :param method: HTTP 方法
    :param headers: 请求头
    :param proxy: HTTP/HTTPS 共用的代理链接；不传则直连
    :param timeout: 超时秒数
    :param kwargs: 交给对应请求库的其他参数
    :return: 该请求库的 Response
    """
    selected = str(client).strip().lower().replace("-", "_")
    if selected not in CLIENTS:
        raise ValueError(f"不支持的请求库：{client}")
    if selected == "requests":
        return _request_with_requests(
            url,
            method=method,
            headers=headers,
            proxy=proxy,
            timeout=timeout,
            **kwargs,
        )
    if selected == "curl_cffi":
        return request_with_curl_cffi(
            url,
            method=method,
            headers=headers,
            proxy=proxy,
            timeout=timeout,
            **kwargs,
        )
    return request_with_requests_go(
        url,
        method=method,
        headers=headers,
        proxy=proxy,
        timeout=timeout,
        **kwargs,
    )


def _request_with_requests(
    url,
    method="GET",
    headers=None,
    proxy=None,
    timeout=30,
    **kwargs,
):
    if timeout <= 0:
        raise ValueError("timeout 必须大于 0")
    import requests

    proxies = None
    if proxy:
        proxies = {"http": proxy, "https": proxy}
    return requests.request(
        method=method.upper(),
        url=url,
        headers=headers,
        proxies=proxies,
        timeout=timeout,
        **kwargs,
    )


def request_with_rotation(
    url,
    proxies,
    client="curl_cffi",
    strategy="round_robin",
    attempts=None,
    retry_statuses=_RETRY_STATUSES,
    **kwargs,
):
    """按轮换策略换代理重试。

    传输异常、429 和 5xx 会换下一个代理。其他 HTTP 状态视为代理可用，直接返回。
    传入已经创建的 ProxyRotator 时沿用它的计数；传入地址列表则只在本次调用内轮换。

    :param url: 请求地址
    :param proxies: 代理地址列表，或 ProxyRotator
    :param client: requests、curl_cffi 或 requests_go
    :param strategy: 地址列表使用的轮换策略
    :param attempts: 最多尝试几个不同代理，默认每个代理一次
    :param retry_statuses: 需要换代理的状态码
    :param kwargs: 交给 request_with_client 的其他参数
    :return: 请求库的 Response
    """
    from .proxy_rotate import ProxyRotator

    rotator = proxies
    if not isinstance(proxies, ProxyRotator):
        rotator = ProxyRotator(proxies, strategy=strategy)
    limit = len(rotator) if attempts is None else int(attempts)
    if limit < 1:
        raise ValueError("attempts 必须大于 0")

    seen = set()
    failures = []
    spins = 0
    while len(seen) < limit:
        spins += 1
        if spins > limit * 3:
            break
        choice = rotator.next()
        if choice.id in seen:
            continue
        seen.add(choice.id)
        started = time.perf_counter()
        try:
            response = request_with_client(
                url, client=client, proxy=choice.url, **kwargs
            )
        except Exception as exc:
            rotator.report(
                choice.id,
                success=False,
                elapsed_ms=(time.perf_counter() - started) * 1000,
            )
            failures.append((choice.url, exc))
            continue
        status = getattr(response, "status_code", None)
        elapsed_ms = (time.perf_counter() - started) * 1000
        if status in retry_statuses:
            rotator.report(choice.id, success=False, elapsed_ms=elapsed_ms)
            failures.append((choice.url, status))
            continue
        rotator.report(choice.id, success=True, elapsed_ms=elapsed_ms)
        return response
    raise ProxyRotationError(failures)


def fetch_text_with_browser(
    url,
    retries=10,
    interval=1,
    browser_type="default",
    headless=True,
):
    """用浏览器打开页面，等待通过 Vercel 安全验证后返回页面文本。

    :param url: 目标网页地址
    :param retries: 最多检查次数
    :param interval: 每次检查间隔秒数
    :param browser_type: 浏览器类型；同一类型复用同一个实例
    :param headless: 首次创建浏览器时是否使用无头模式
    :return: 页面 body 文本；未通过验证时返回 None
    """
    from .dp_utils import get_browser

    tab = get_browser(browser_type, headless=headless).new_tab()
    try:
        tab.get(url)
        for _ in range(retries):
            text = tab.ele("tag:body").text
            if any(tip in text for tip in CHECKPOINT_FAILED):
                tab.refresh()
            elif not any(tip in text for tip in CHECKPOINT_WAITING):
                return text
            time.sleep(interval)
        logger.warning("未通过浏览器验证: %s", url)
        return None
    finally:
        tab.close()
