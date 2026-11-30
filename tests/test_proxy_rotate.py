import random
import threading
import unittest

from sd_spider_utils.proxy_rotate import ProxyRotator


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class ProxyRotatorTests(unittest.TestCase):
    def test_round_robin_cycles_in_order(self):
        rotator = ProxyRotator(["1.2.3.4:8080", "http://5.6.7.8:8080"])
        self.assertEqual(
            [rotator.next().url for _ in range(4)],
            [
                "http://1.2.3.4:8080",
                "http://5.6.7.8:8080",
                "http://1.2.3.4:8080",
                "http://5.6.7.8:8080",
            ],
        )

    def test_duplicate_address_keeps_one_entry(self):
        rotator = ProxyRotator(["http://1.2.3.4:8080/", "1.2.3.4:8080"])
        self.assertEqual(len(rotator), 1)
        self.assertEqual(
            rotator.add({"url": "1.2.3.4:8080", "weight": 3}), "http://1.2.3.4:8080"
        )

    def test_random_uses_injected_rng(self):
        rotator = ProxyRotator(
            ["http://1.2.3.4:1", "http://5.6.7.8:2"],
            strategy="random",
            rng=random.Random(1),
        )
        first = rotator.next().url
        again = (
            ProxyRotator(
                ["http://1.2.3.4:1", "http://5.6.7.8:2"],
                strategy="random",
                rng=random.Random(1),
            )
            .next()
            .url
        )
        self.assertEqual(first, again)

    def test_least_used_prefers_lower_count(self):
        rotator = ProxyRotator(
            ["http://1.2.3.4:1", "http://5.6.7.8:2"],
            strategy="least_used",
        )
        self.assertEqual(rotator.next().url, "http://1.2.3.4:1")
        self.assertEqual(rotator.next().url, "http://5.6.7.8:2")

    def test_fastest_prefers_measured_lower_latency(self):
        rotator = ProxyRotator(
            ["http://1.2.3.4:1", "http://5.6.7.8:2"],
            strategy="fastest",
        )
        slow = rotator.next()
        fast = rotator.next()
        rotator.report(slow.id, success=True, elapsed_ms=800)
        rotator.report(fast.id, success=True, elapsed_ms=20)
        self.assertEqual(rotator.next().url, fast.url)

    def test_weighted_can_select_the_heavier_proxy(self):
        class EndRng:
            def uniform(self, start, end):
                return end

        rotator = ProxyRotator(
            [
                {"url": "http://1.2.3.4:1", "weight": 1},
                {"url": "http://5.6.7.8:2", "weight": 100},
            ],
            strategy="weighted",
            rng=EndRng(),
        )
        self.assertEqual(rotator.next().url, "http://5.6.7.8:2")

    def test_failures_cool_down_then_recover(self):
        clock = Clock()
        rotator = ProxyRotator(
            ["http://1.2.3.4:1", "http://5.6.7.8:2"],
            max_consecutive_failures=2,
            cooldown=10,
            clock=clock,
        )
        first = rotator.next()
        rotator.report(first.id, success=False)
        rotator.report(first.id, success=False)
        self.assertEqual(rotator.next().url, "http://5.6.7.8:2")
        clock.now = 10
        self.assertEqual(rotator.next().url, first.url)

    def test_success_clears_consecutive_failures(self):
        rotator = ProxyRotator(
            ["http://1.2.3.4:1"],
            max_consecutive_failures=2,
        )
        choice = rotator.next()
        rotator.report(choice.id, success=False)
        rotator.report(choice.id, success=True, elapsed_ms=30)
        rotator.report(choice.id, success=False)
        self.assertEqual(rotator.next().url, choice.url)

    def test_empty_and_invalid_proxy_are_rejected(self):
        rotator = ProxyRotator()
        with self.assertRaises(LookupError):
            rotator.next()
        with self.assertRaises(ValueError):
            rotator.add("ftp://1.2.3.4:1")
        with self.assertRaises(ValueError):
            rotator.add("")
        with self.assertRaises(ValueError):
            ProxyRotator(strategy="sticky")

    def test_threads_can_take_proxies_together(self):
        rotator = ProxyRotator(["http://1.2.3.4:1", "http://5.6.7.8:2"])
        errors = []

        def worker():
            try:
                choice = rotator.next()
                rotator.report(choice.id, success=True, elapsed_ms=1)
            except Exception as exc:  # noqa: BLE001 - 汇总线程失败
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
