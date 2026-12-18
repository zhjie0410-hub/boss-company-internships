"""等待本人在目标浏览器中登录。不会读取或转发登录凭据、二维码或截图。"""

from contextlib import suppress
from time import monotonic
from urllib.parse import urlsplit

from boss_base import LOG
from boss_detail import check_session
from boss_notify import notify
from boss_source import Stop

HOME = "https://www.zhipin.com/"
SIGN_IN = "https://www.zhipin.com/web/user/?ka=header-login"
WAIT_SECONDS = 300


class LoginTimeout(Stop):
    """仅普通登录超时允许下个时段做一次只读复核。"""

    def __init__(self):
        super().__init__("login", "尚未确认登录，本轮已停止。下次调度会先检查登录状态。")


def _status(page):
    url = urlsplit(page.url)
    if url.scheme != "https" or url.netloc != "www.zhipin.com":
        raise Stop("blocked", "当前页面不是预期的 BOSS 官网，停止登录检查")
    state = check_session(page)
    if state.status not in ("ready", "login"):
        raise Stop(state.status, state.reason)
    return state.status


def _open(page, url):
    response = page.goto(url, wait_until="domcontentloaded", timeout=30000)
    if response and response.status in (403, 429):
        raise Stop("blocked", "网站限制访问，停止本轮")
    if response and response.status >= 400:
        raise Stop("network", "官网页面读取失败")
    page.wait_for_timeout(2500)
    return _status(page)


def home_ready(page):
    """只检查一次官网首页，不触发登录或沟通。"""
    if _open(page, HOME) != "ready":
        return False
    page.wait_for_timeout(1500)
    return _status(page) == "ready"


def wait_for_login(page, check, *, manual=False):
    """仅在确认需要登录时提醒一次。等待期间不刷新，不代点登录按钮。"""
    check()
    if _status(page) == "ready":
        page.wait_for_timeout(1500)
        check()
        if _status(page) == "ready":
            return
    url = urlsplit(page.url)
    if not url.path.startswith(("/web/user/", "/login")):
        if _open(page, SIGN_IN) == "ready":
            page.wait_for_timeout(1500)
            check()
            if _status(page) == "ready":
                return
    check()
    with suppress(Exception):
        page.bring_to_front()
    notify("first_login" if manual else "login_wait")
    LOG.info("等待本人在专用窗口完成登录，最长 5 分钟。")
    deadline = monotonic() + WAIT_SECONDS
    ready = 0
    while monotonic() < deadline:
        check()
        try:
            if page.is_closed():
                break
            page.wait_for_timeout(3000)
        except Exception:
            break
        check()
        if monotonic() >= deadline:
            break
        ready = ready + 1 if _status(page) == "ready" else 0
        if ready >= 2:
            LOG.info("已连续两次确认官网登录状态。")
            return
    raise LoginTimeout()


def process_jobs(task, page):
    """一轮最多恢复一次。已预留过名额或无法显示登录窗口时不自动恢复。"""

    def run():
        candidates = task.scan(page)
        if task.live:
            task.send(page, candidates)
        return candidates

    try:
        return run()
    except Stop as exc:
        if (
            exc.status != "login"
            or not task.live
            or task.opt.get("headless", False)
            or task.attempted
            or task.report["unknown"]
            or task.report["sent"]
        ):
            raise
    task.write("需要本人在专用浏览器中登录，最多等待 5 分钟。", "等待登录")
    wait_for_login(page, task.check)
    task.check()
    task.report["companies"].clear()
    task.jobs.clear()
    task.cache.clear()
    task.partial = False
    task.write("登录已确认，正在重新读取公司和岗位。")
    return run()


def verify_late_login(page, check):
    """超时后必须在新一轮由同一配置、同一个专用浏览器复核。"""
    check()
    if not home_ready(page):
        raise Stop("paused", "仍未登录，保留暂停状态。")
    check()
