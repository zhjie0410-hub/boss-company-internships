"""独立运行时。所有账号相关文件都保存在源码目录之外。"""

import contextlib
import json
import logging
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = (
    Path(os.environ.get("BOSS_HOME") or Path.home() / ".boss-company-internships")
    .expanduser()
    .resolve()
)
DB = DATA / "state.db"
STORE = DATA / "定向记录.db"
SETTING = DATA / "config.json"
PROFILE = DATA / "browser-profile"
LOG = logging.getLogger("boss_company")


def runtime_guard():
    if os.environ.get("GITHUB_ACTIONS"):
        raise RuntimeError("GitHub Actions 仅执行离线检查，禁止访问账号")
    if DATA.is_relative_to(ROOT):
        raise RuntimeError("请将 BOSS_HOME 设在仓库外")


def settings():
    if not SETTING.is_file():
        raise RuntimeError("请先运行 python manage.py init 并填写私人配置")
    return json.loads(SETTING.read_text(encoding="utf-8-sig"))


@contextlib.contextmanager
def browser(*, login=False):
    runtime_guard()
    if not login and not PROFILE.is_dir():
        raise RuntimeError("请先运行 python manage.py login 并登录")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(
            str(PROFILE),
            headless=False if login else settings()["headless"],
            accept_downloads=False,
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.set_default_timeout(5000)
            yield page
        finally:
            context.close()
