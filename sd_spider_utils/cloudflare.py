"""为同步 DrissionPage 读取函数提供有限次数的 CF 验证处理。
Bounded Cloudflare handling for synchronous DrissionPage read functions.

按钮定位改编自用户此前提供的 cf_page_click.py；不创建或连接浏览器。
Button lookup is adapted from the user's earlier cf_page_click.py.
This module never launches or attaches to a browser.
"""

from functools import wraps
from inspect import signature
import math
import re
import time


class CFError(RuntimeError):
    """验证未完成，调用方应停止或报告部分结果。
    Verification failed; stop the operation or report partial data.
    """


class CFChallenge(CFError):
    """接口返回 CF 验证，需要在标签页恢复。
    An API returned a CF challenge that needs visible-tab recovery.
    """

    def __init__(self, url=None):
        """保存可信的验证地址；省略时处理当前标签页。
        Store a trusted verification URL, or use the current tab if omitted.
        """
        super().__init__("cloudflare_challenge")
        self.url = url


def is_cf_page(tab):
    """识别 CF 中间验证页，拒绝访问页则抛出 CFError。
    Detect a CF interstitial; raise CFError on an access-denied page.

    普通页面仅加载 Turnstile 脚本或表单时返回 False。
    Turnstile scripts or forms on a normal page alone return False.
    """
    title = (tab.title or "").lower()
    if "access denied" in title or "attention required" in title:
        raise CFError("access_denied")
    if any(
        mark in title
        for mark in (
            "just a moment",
            "请稍候",
            "正在验证",
            "verify you are human",
        )
    ):
        return True
    # 普通表单和脚本不表示中间验证页。Forms/scripts alone are not interstitials.
    return bool(
        re.search(
            r"""id\s*=\s*["'](?:challenge-running|challenge-stage)["']""",
            tab.html or "",
            re.I,
        )
    )


def _shadow_iframe(ele, depth=0, keep_waiting=None):
    """查找 iframe，页面通过或预算用尽时停止遍历。
    Find an iframe, stopping traversal after clearance or budget exhaustion.
    """
    if depth > 20 or (keep_waiting and not keep_waiting()):
        return None
    root = ele.shadow_root
    if keep_waiting and not keep_waiting():
        return None
    if root:
        child = root.child()
        return child if child and child.tag == "iframe" else None
    for child in ele.children():
        found = _shadow_iframe(child, depth + 1, keep_waiting)
        if found:
            return found
        if keep_waiting and not keep_waiting():
            return None
    return None


def _shadow_input(ele, depth=0, keep_waiting=None):
    """查找输入控件，页面通过或预算用尽时停止遍历。
    Find an input, stopping traversal after clearance or budget exhaustion.
    """
    if depth > 20 or (keep_waiting and not keep_waiting()):
        return None
    root = ele.shadow_root
    if keep_waiting and not keep_waiting():
        return None
    if root:
        return root.ele("tag:input", timeout=0) or None
    for child in ele.children():
        found = _shadow_input(child, depth + 1, keep_waiting)
        if found:
            return found
        if keep_waiting and not keep_waiting():
            return None
    return None


def locate_cf_button(tab, *, keep_waiting=None):
    """沿两种已知影子节点结构查找 CF 按钮，缺失时返回 None。
    Find the CF button through two known shadow-DOM paths, or return None.

    只定位，不点击；由调用方先确认这是验证页。
    This only locates; the caller must confirm a challenge page before clicking.
    keep_waiting 可让调用方在验证结束或预算耗尽后中止扫描。
    keep_waiting lets the caller cancel scanning after clearance or budget exhaustion.
    """
    for ele in tab.eles("tag:input", timeout=0):
        if keep_waiting and not keep_waiting():
            return None
        attrs = ele.attrs or {}
        if "turnstile" in (attrs.get("name") or "") and attrs.get("type") == "hidden":
            try:
                return (
                    ele.parent()
                    .shadow_root.child()("tag:body", timeout=0)
                    .shadow_root("tag:input", timeout=0)
                )
            except Exception:
                break
    if keep_waiting and not keep_waiting():
        return None
    body = tab.ele("tag:body", timeout=0)
    frame = _shadow_iframe(body, keep_waiting=keep_waiting) if body else None
    if frame:
        return _shadow_input(frame("tag:body", timeout=0), keep_waiting=keep_waiting)
    return None


def ensure_cf_cleared(tab, *, timeout=25, interactive=False):
    """等待验证完成；扫描共用等待预算，自动通过无需按钮或回车。
    Wait for clearance with a shared scan budget; automatic clearance needs no button or Enter.

    :param tab: 已有的 ChromiumTab。An existing ChromiumTab.
    :param timeout: 等待预算，单位秒。Positive finite wait budget in seconds.
    :param interactive: 超时后是否提示人工完成。Prompt a human after timeout.
    :raises CFError: 超时、拒绝访问或验证未完成。Timeout, denial or unfinished check.
    """
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("CF timeout must be a finite positive number")
    deadline = time.monotonic() + timeout
    clicked = False

    def keep_waiting():
        """页面通过或共用预算耗尽后停止查找。Stop lookup after clearance or shared-budget exhaustion."""
        return time.monotonic() < deadline and is_cf_page(tab)

    while is_cf_page(tab):
        if time.monotonic() >= deadline:
            if not interactive:
                raise CFError("cf_verification_timeout")
            try:
                input(
                    "请在浏览器完成验证后按回车。Complete verification in the browser, then press Enter: "
                )
            except EOFError:
                raise CFError("needs_manual_verification") from None
            if is_cf_page(tab):
                raise CFError("verification_not_completed")
            return
        if not clicked:
            previous_timeout = tab.timeout
            try:
                # shadow_root 默认逐元素等待；缩短本轮探测并在结束后恢复。
                # shadow_root waits per element; shorten this probe and restore afterwards.
                tab.set.timeouts(
                    base=min(0.05, max(0.001, deadline - time.monotonic()))
                )
                button = locate_cf_button(tab, keep_waiting=keep_waiting)
            except CFError:
                raise
            except Exception:
                # 导航可能销毁旧文档。Navigation can destroy the old document.
                button = None
            finally:
                tab.set.timeouts(base=previous_timeout)
            if not is_cf_page(tab):
                return
            if button:
                # 查找期间可能已通过。The check may finish during button lookup.
                if not keep_waiting():
                    continue
                clicked = True
                button.click()
        time.sleep(min(0.5, max(0, deadline - time.monotonic())))


def cf_guard(*, page_arg="page", timeout=25):
    """装饰可重复的页面读取函数，验证恢复后仅重读一次。
    Decorate an idempotent page read and retry it once after challenge recovery.

    :param page_arg: 接收 ChromiumTab 的参数名，支持实例方法。
        Name of the ChromiumTab parameter, including on bound methods.
    :param timeout: 默认验证等待秒数。Default verification wait in seconds.
    :return: 保留原函数签名和返回值的装饰器。
        A decorator preserving the wrapped function's signature and result.

    原函数可用 interactive 和 cf_timeout 参数控制手动接续及等待时间。
    The wrapped function may expose interactive and cf_timeout parameters.
    接口返回验证内容时，应主动抛出 CFChallenge(可信的同源验证地址)。
    API challenge bodies must be translated to CFChallenge(a trusted same-origin URL).
    不可用于付款、发帖或其他重复执行会有副作用的函数。
    Do not use for purchases, posts or other actions with non-idempotent side effects.
    """

    def decorate(function):
        """绑定原函数的参数契约。Bind the wrapped function's argument contract."""
        sig = signature(function)
        if page_arg not in sig.parameters:
            raise TypeError(f"{function.__name__} has no {page_arg!r} parameter")

        @wraps(function)
        def wrapped(*args, **kwargs):
            """执行读取并进行一次验证恢复。Read with at most one challenge recovery."""
            bound = sig.bind(*args, **kwargs)
            bound.apply_defaults()
            page = bound.arguments[page_arg]
            wait = bound.arguments.get("cf_timeout", timeout)
            if not math.isfinite(wait) or wait <= 0:
                raise ValueError("CF timeout must be a finite positive number")
            options = {
                "timeout": wait,
                "interactive": bound.arguments.get("interactive", False),
            }
            recovery_url = None
            try:
                result = function(*args, **kwargs)
            except CFChallenge as challenge:
                recovery_url = challenge.url
            else:
                if not is_cf_page(page):
                    return result
            if recovery_url:
                page.get(recovery_url, retry=0, timeout=25)
            ensure_cf_cleared(page, **options)
            try:
                result = function(*args, **kwargs)
            except CFChallenge:
                raise CFError("cf_challenge_persisted_after_retry") from None
            if is_cf_page(page):
                raise CFError("cf_challenge_persisted_after_retry")
            return result

        return wrapped

    return decorate
