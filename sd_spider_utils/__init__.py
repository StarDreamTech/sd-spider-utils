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
_LAZY_EXPORTS["fetch_text_with_browser"] = (
    ".request_utils",
    "fetch_text_with_browser",
)
_LAZY_EXPORTS.update(
    {
        name: (".cloudflare", name)
        for name in (
            "CFChallenge",
            "CFError",
            "cf_guard",
            "ensure_cf_cleared",
            "is_cf_page",
            "locate_cf_button",
        )
    }
)

_LAZY_EXPORTS.update(
    {
        name: (".public_reader", name)
        for name in (
            "PublicReader",
            "PublicReadError",
            "read_browser_json",
        )
    }
)


def __getattr__(name):
    """按需加载工具，避免基础安装依赖可选模块。
    Load helpers lazily so a base installation does not need optional modules.
    """
    if name not in _LAZY_EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = _LAZY_EXPORTS[name]
    value = getattr(import_module(module_name, __name__), attribute_name)
    globals()[name] = value
    return value


__all__ = [
    "PublicReader",
    "PublicReadError",
    "read_browser_json",
    "BrowserManager",
    "CFChallenge",
    "CFError",
    "browser_manager",
    "cf_guard",
    "clean_text",
    "close_all_browsers",
    "close_browser",
    "contains_chinese",
    "contains_date",
    "data2excel",
    "download_page",
    "ensure_cf_cleared",
    "extract_dates",
    "fetch_text_with_browser",
    "get_browser",
    "get_html_from_chrome",
    "get_text_bs4",
    "get_text_scrapy",
    "get_text_xpath",
    "is_cf_page",
    "json2excel",
    "load_json_data",
    "locate_cf_button",
    "normalize_obj",
    "normalize_text",
    "remove_extra_spaces",
    "request_with_curl_cffi",
    "request_with_requests_go",
    "save_page",
    "singleton",
    "strtobool",
    "xpath_demo",
]
