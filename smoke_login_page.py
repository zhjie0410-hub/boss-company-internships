"""一次性检查登录入口。只输出固定分类，不保存网页、二维码或浏览器数据。"""

import os
from urllib.parse import urlsplit

from playwright.sync_api import Error, TimeoutError, sync_playwright

from boss_login import SIGN_IN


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
            return "跳转到其他站点"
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
            try:
                result = inspect_page(page)
            except TimeoutError:
                result = "加载超时"
            except Error:
                result = "浏览器无法读取页面"
        finally:
            browser.close()
    print(result)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as fp:
        print("result=" + result, file=fp)


if __name__ == "__main__":
    main()
