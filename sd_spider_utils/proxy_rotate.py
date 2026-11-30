"""内存中的代理轮换。

策略与星探里使用的五种一致：轮询、随机、最少使用、最快响应、加权随机。
连续失败达到阈值后进入冷却，冷却结束会在下次取出时恢复。这里不访问网络。
"""

from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

STRATEGIES = ("round_robin", "random", "least_used", "fastest", "weighted")
_SCHEMES = {"http", "https", "socks4", "socks5", "socks5h"}


@dataclass(frozen=True)
class ProxyChoice:
    """一次取出的代理。id 与规范化后的地址相同。"""

    id: str
    url: str


@dataclass
class _Proxy:
    url: str
    weight: float = 1.0
    use_count: int = 0
    success_count: int = 0
    fail_count: int = 0
    avg_response_ms: float = 0.0
    consecutive_failures: int = 0
    healthy: bool = True
    unhealthy_until: float = 0.0


def _proxy_url(value: str) -> str:
    """把 host:port 或带协议的地址收成统一形式。不作为公开函数导出。"""
    text = str(value).strip()
    if not text:
        raise ValueError("代理地址不能为空")
    if "://" not in text:
        text = "http://" + text
    parsed = urlsplit(text)
    if parsed.scheme.lower() not in _SCHEMES:
        raise ValueError(f"不支持的代理协议：{parsed.scheme}")
    if not parsed.hostname or parsed.port is None:
        raise ValueError("代理地址需要主机和端口")
    path = "" if parsed.path in ("", "/") else parsed.path
    return urlunsplit((parsed.scheme.lower(), parsed.netloc, path, parsed.query, ""))


class ProxyRotator:
    """按策略从一组代理里取出下一个，并记录成功、失败和耗时。"""

    def __init__(
        self,
        proxies=(),
        *,
        strategy="round_robin",
        max_consecutive_failures=3,
        cooldown=300.0,
        clock=None,
        rng=None,
    ):
        """创建轮换器。

        :param proxies: 代理地址，或带 url、weight 的字典
        :param strategy: round_robin、random、least_used、fastest、weighted
        :param max_consecutive_failures: 连续失败达到该次数后进入冷却
        :param cooldown: 冷却秒数，结束后下次取出时恢复
        :param clock: 返回单调时间的函数，测试可替换
        :param rng: random.Random 实例，测试可替换
        """
        if strategy not in STRATEGIES:
            raise ValueError(f"不支持的轮换策略：{strategy}")
        if max_consecutive_failures < 1:
            raise ValueError("max_consecutive_failures 必须大于 0")
        if cooldown < 0:
            raise ValueError("cooldown 不能为负数")

        self.strategy = strategy
        self.max_consecutive_failures = max_consecutive_failures
        self.cooldown = float(cooldown)
        self._clock = clock or time.monotonic
        self._rng = rng or random.Random()
        self._lock = threading.Lock()
        self._order = []
        self._items = {}
        self._rr = 0
        for proxy in proxies:
            self.add(proxy)

    def __len__(self):
        return len(self._order)

    def add(self, proxy, weight=1.0):
        """加入或更新一个代理，返回其 id。"""
        if isinstance(proxy, dict):
            url = proxy["url"]
            weight = proxy.get("weight", weight)
        else:
            url = proxy
        url = _proxy_url(url)
        weight = float(weight)
        if weight <= 0:
            raise ValueError("weight 必须大于 0")
        with self._lock:
            item = self._items.get(url)
            if item is None:
                self._order.append(url)
                self._items[url] = _Proxy(url=url, weight=weight)
            else:
                item.weight = weight
        return url

    def next(self, strategy=None):
        """取出一个当前可用的代理，并计入使用次数。"""
        selected = strategy or self.strategy
        if selected not in STRATEGIES:
            raise ValueError(f"不支持的轮换策略：{selected}")
        with self._lock:
            candidates = self._eligible(self._clock())
            if not candidates:
                raise LookupError("没有可用代理")
            item = self._choose(candidates, selected)
            item.use_count += 1
            return ProxyChoice(item.url, item.url)

    def report(self, proxy_id, *, success, elapsed_ms=0.0):
        """记录一次使用结果。成功会清掉连续失败；耗时用 0.9/0.1 滑动平均。"""
        elapsed_ms = float(elapsed_ms)
        if elapsed_ms < 0:
            raise ValueError("elapsed_ms 不能为负数")
        with self._lock:
            item = self._items.get(proxy_id)
            if item is None:
                raise KeyError(proxy_id)
            if success:
                item.success_count += 1
                item.consecutive_failures = 0
                item.healthy = True
                if elapsed_ms > 0:
                    if item.avg_response_ms == 0:
                        item.avg_response_ms = elapsed_ms
                    else:
                        item.avg_response_ms = (
                            item.avg_response_ms * 0.9 + elapsed_ms * 0.1
                        )
                return
            item.fail_count += 1
            item.consecutive_failures += 1
            if item.consecutive_failures >= self.max_consecutive_failures:
                item.healthy = False
                item.unhealthy_until = self._clock() + self.cooldown

    def _eligible(self, now):
        ready = []
        for proxy_id in self._order:
            item = self._items[proxy_id]
            if not item.healthy and now >= item.unhealthy_until:
                item.healthy = True
                item.consecutive_failures = 0
            if item.healthy:
                ready.append(item)
        return ready

    def _choose(self, candidates, strategy):
        if strategy == "round_robin":
            item = candidates[self._rr % len(candidates)]
            self._rr += 1
            return item
        if strategy == "random":
            return self._rng.choice(candidates)
        if strategy == "least_used":
            return min(candidates, key=lambda item: (item.use_count, item.url))
        if strategy == "fastest":
            return min(
                candidates,
                key=lambda item: (
                    item.avg_response_ms if item.avg_response_ms > 0 else float("inf"),
                    item.url,
                ),
            )
        total = sum(item.weight for item in candidates)
        point = self._rng.uniform(0, total)
        covered = 0.0
        chosen = candidates[-1]
        for item in candidates:
            covered += item.weight
            if point <= covered:
                chosen = item
                break
        return chosen
