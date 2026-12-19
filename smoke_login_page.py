"""单次确认主页面跳转。仅输出分类、脱敏地址和主文档响应状态。"""

import os
import re
from contextlib import suppress
from urllib.parse import urlsplit

from playwright.sync_api import Error, TimeoutError, sync_playwright

from boss_login import SIGN_IN


def public_address(value):
    """仅保留可识别的主机和短静态路径，排除查询、片段及动态路径。"""
    if value == "about:blank":
        return "about:blank"
    if value.startswith("chrome-error://"):
        return "Chrome 加载错误页"
    try:
        url = urlsplit(value)
        host = url.hostname or ""
        if (
            url.scheme not in ("http", "https")
            or len(host) > 90
            or not re.fullmatch(r"(?:[a-z0-9-]{1,24}\.)+[a-z]{2,16}", host)
        ):
            return "无法确认公开域名"
        origin = url.scheme + "://" + host
        if url.port and url.port != (443 if url.scheme == "https" else 80):
            origin += f":{url.port}"
        parts = []
        for part in url.path.split("/"):
            if part and not re.fullmatch(r"[a-z][a-z_-]{0,22}(?:\.(?:html?|php|jsp|aspx))?", part):
                parts.append("…")
                break
            parts.append(part)
        path = "/".join(parts)
        return origin + (path if len(path) <= 90 else "/…")
    except ValueError:
        return "无效地址"


def record_response(page, response, route):
    with suppress(Error):
        if response.request.is_navigation_request() and response.frame == page.main_frame:
            destination = public_address(response.url)
            route.append(f"{response.status} {destination}")


def inspect_page(page):
    response = page.goto(SIGN_IN, wait_until="domcontentloaded", timeout=35000)
    if response and response.status in (403, 429):
        return "网站限制访问"
    if response and response.status >= 400:
        return "登录页请求失败"
    page.wait_for_timeout(3000)
    for _ in range(8):
        url = urlsplit(page.url)
        if url.scheme != "https" or url.netloc != "www.zhipin.com":
            return "协议或主机与入口不一致"
        if any(key in url.path.lower() for key in ("verify", "security", "captcha", "/safe/")):
            return "出现安全检查"
        text = page.locator("body").inner_text(timeout=3500)
        if any(
            term in text
            for term in (
                "安全验证",
                "访问受限",
                "访问异常",
                "访问过于频繁",
                "安全检查",
                "访问频繁",
                "验证你的身份",
                "环境异常",
                "滑块验证",
            )
        ):
            return "出现安全检查"
        if any(term in text for term in ("二维码已过期", "二维码加载失败", "二维码已失效")):
            return "页面提示二维码不可用"
        if any(
            term in text for term in ("微信扫码", "请使用微信扫描", "扫码登录", "扫描二维码登录")
        ):
            return "扫码登录提示可见"
        if any(term in text for term in ("短信登录", "获取验证码", "验证码登录", "手机号码登录")):
            return "仅识别到手机登录入口"
        page.wait_for_timeout(1000)
    return "没有识别出可用的登录入口"


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("此项检查只在独立的 GitHub 测试任务中运行")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            page = browser.new_page(locale="zh-CN", accept_downloads=False)
            route = []
            page.on("response", lambda response: record_response(page, response, route))
            try:
                result = inspect_page(page)
            except TimeoutError:
                result = "加载超时"
            except Error:
                result = "浏览器无法读取页面"
            target = public_address(page.url)
        finally:
            browser.close()
    print(result)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as fp:
        print("result=" + result, file=fp)
        print("target=" + target, file=fp)
        print("route=" + (" → ".join(route[:5]) or "未观察到主文档响应"), file=fp)


if __name__ == "__main__":
    main()
