"""sd_spider_utils 的常用公开 API。"""

from importlib import import_module

from .common_utils import strtobool
from .data_utils import data2excel, json2excel, load_json_data
from .datetime_utils import extract_dates
from .parse_utils import get_text_bs4, get_text_scrapy, get_text_xpath
from .spider_demos import xpath_demo
from .text_utils import (
    clean_text,
    contains_chinese,
    contains_date,
    normalize_obj,
    normalize_text,
    remove_extra_spaces,
)

_LAZY_EXPORTS = {
    name: (".dp_utils", name)
    for name in (
        "BrowserManager",
        "browser_manager",
        "close_all_browsers",
        "close_browser",
        "download_page",
        "get_browser",
        "get_html_from_chrome",
        "save_page",
        "singleton",
    )
}
_LAZY_EXPORTS["request_with_requests_go"] = (
    ".request_utils",
    "request_with_requests_go",
)
_LAZY_EXPORTS["request_with_curl_cffi"] = (
    ".request_utils",
    "request_with_curl_cffi",
)
_LAZY_EXPORTS["request_with_client"] = (".request_utils", "request_with_client")
_LAZY_EXPORTS["request_with_rotation"] = (".request_utils", "request_with_rotation")
_LAZY_EXPORTS["ProxyRotationError"] = (".request_utils", "ProxyRotationError")
_LAZY_EXPORTS["ProxyRotator"] = (".proxy_rotate", "ProxyRotator")
_LAZY_EXPORTS["ProxyChoice"] = (".proxy_rotate", "ProxyChoice")
_LAZY_EXPORTS["fetch_text_with_browser"] = (
    ".request_utils",
    "fetch_text_with_browser",
)


def __getattr__(name):
    """按需加载可选依赖工具，避免基础安装被额外依赖绑死。"""
    if name not in _LAZY_EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = _LAZY_EXPORTS[name]
    value = getattr(import_module(module_name, __name__), attribute_name)
    globals()[name] = value
    return value


__all__ = [
    "BrowserManager",
    "browser_manager",
    "clean_text",
    "close_all_browsers",
    "close_browser",
    "contains_chinese",
    "contains_date",
    "data2excel",
    "download_page",
    "extract_dates",
    "fetch_text_with_browser",
    "get_browser",
    "get_html_from_chrome",
    "get_text_bs4",
    "get_text_scrapy",
    "get_text_xpath",
    "json2excel",
    "load_json_data",
    "normalize_obj",
    "normalize_text",
    "remove_extra_spaces",
    "ProxyChoice",
    "ProxyRotationError",
    "ProxyRotator",
    "request_with_client",
    "request_with_curl_cffi",
    "request_with_requests_go",
    "request_with_rotation",
    "save_page",
    "singleton",
    "strtobool",
    "xpath_demo",
]
