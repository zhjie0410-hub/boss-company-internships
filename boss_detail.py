"""使用同步 Playwright 核实独立职位详情页。

check_session 和 inspect_detail 仅读取已加载页面。仅 click_and_confirm 可以
点击主按钮，调用方必须先取得授权、检查配额并持久化去重记录。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Decision:
    status: str
    reason: str
    halt: str = ""


_AUTH = (
    ".nav-figure:visible, .user-nav .user-info:visible, "
    "#header .user-nav a[href*='/web/geek/chat']:visible, "
    "#header .user-nav a[href*='/web/geek/resume']:visible, "
    "header a[href*='/web/geek/chat']:visible"
)
_CAPTCHA = (
    "iframe[src*='captcha']:visible, iframe[src*='yidun']:visible, "
    ".yidun-panel:visible, #captcha:visible, .verify-wrap:visible"
)
_LIMIT = re.compile(
    r"(?:开聊|沟通|打招呼|招呼|联系|投递).{0,13}(?:上限|已满|用完|用尽|已达限|不足|已耗尽)"
)
_BLOCK = re.compile(
    r"安全验证|安全检查|请完成验证|验证码|访问受限|(?:操作|访问|请求)(?:过于|太)?频繁|账号异常|环境异常|滑块验证"
)
_LOGIN = re.compile(
    r"扫码登录|请先登录|登录已失效|登录状态已过期|登录[后才可]{1,3}沟通|登录\s*[/／]\s*注册"
)
_HEADER = ".job-primary.detail-box:visible, .job-primary.detail-banner:visible"
_TITLE = ".info-primary .name h1:visible"
_SALARY = ".info-primary .name .salary:visible"
_CITY = ".text-city:visible"
_COMPANY = ".sider-company .company-info a[href*='/gongsi/']:visible"
_BUTTON = "a:visible, button:visible, [role='button']:visible"
_CHAT = ".job-op .btn-container a.btn.btn-startchat:visible"
_ALREADY = {"继续沟通", "已沟通", "已投递", "已申请", "已打招呼"}
_DIALOG = (
    "[role='dialog']:visible, .dialog-wrap:visible, .dialog-container:visible, "
    ".boss-dialog:visible, .dialog-con:visible, .toast:visible, [role='alert']:visible"
)
_ACK = re.compile(
    r"(?:打招呼|发起沟通|发送招呼|消息发送)成功|(?:打招呼|招呼语?|消息)已(?:成功)?发送"
    r"|已成功(?:向.{1,30}?)?(?:打招呼|发起沟通|发送招呼|发送消息)"
    r"|已向[^。！？]{1,35}?(?:发送了?打招呼消息|打(?:了)?招呼)"
)
_NEGATIVE = re.compile(
    r"失败|未成功|未发送|不成功|不能|不可|无法|稍后|请确认|是否|请先|即将|剩余|[?？]"
)


def _clean(value) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).split())


def _visible(root, selector):
    return [_clean(t) for t in root.locator(selector).all_inner_texts() if t.strip()]


def _origin(url) -> bool:
    return url.scheme == "https" and url.netloc == "www.zhipin.com"


def _same_job(page, jid: str) -> bool:
    url = urlsplit(page.url)
    return bool(
        re.fullmatch(r"[A-Za-z0-9_~-]{6,100}", jid)
        and _origin(url)
        and url.path == f"/job_detail/{jid}.html"
    )


def _same_company(page, name: str, bid: str) -> bool:
    # 同名公司不能互相替代。只看该职位侧栏上的企业链接，排除推荐岗位和页脚。
    links = page.locator(_COMPANY).evaluate_all("links => links.map(a => [a.innerText, a.href])")
    ids = set()
    names = set()
    for label, href in links:
        url = urlsplit(href)
        match = re.fullmatch(r"/gongsi/([A-Za-z0-9_~-]{12,80})\.html", url.path)
        if not _origin(url) or not match:
            return False
        ids.add(match.group(1))
        if _clean(label):  # 同一公司可能同时有图片和文字链接。
            names.add(_clean(label))
    return names == {name} and len(ids) == 1 and (not bid or bid in ids)


def check_session(page) -> Decision:
    """用于已加载的首页、公司页和详情页。登录检查只读页面，不接触凭据。"""
    try:
        url = urlsplit(page.url)
        if not _origin(url):
            return Decision("blocked", "页面不在预期的 BOSS 站点")
        if re.search(r"/web/user/|/login|ka=header-login", page.url, re.I):
            return Decision("login", "已跳转到登录页")
        if re.search(r"/(?:safe|verify|captcha|security)(?:[/._-]|$)", url.path, re.I):
            return Decision("blocked", "已跳转到验证页")
        body = page.locator("body").inner_text(timeout=2500)
        if _LIMIT.search(body):
            return Decision("quota", "平台提示沟通次数受限")
        if _BLOCK.search(body) or page.locator(_CAPTCHA).count():
            return Decision("blocked", "遇到安全验证或访问限制")
        if _LOGIN.search(body) or not page.locator(_AUTH).count():
            return Decision("login", "未确认已登录，请在专用浏览器检查账号状态")
        if not body.strip():
            return Decision("blocked", "页面内容为空")
        return Decision("ready", "登录状态正常")
    except Exception as exc:
        return Decision("blocked", f"无法检查登录状态（{type(exc).__name__}）")


def _check_identity(page, job: dict) -> Decision:
    jid = str(job.get("jid") or "")
    title, company, city = (_clean(job.get(k)) for k in ("title", "company", "city"))
    if not _same_job(page, jid):
        return Decision("mismatch", "详情页职位 ID 不匹配")
    head = page.locator(_HEADER)
    if head.count() != 1 or not title or _visible(head, _TITLE) != [title]:
        return Decision("mismatch", "未能唯一核实职位标题")
    if not company or not _same_company(page, company, job.get("bid", "")):
        return Decision("mismatch", "公司基本信息与目标企业不一致或缺失")
    if city and _visible(head, _CITY) != [city]:
        return Decision("mismatch", "职位城市不匹配或缺失")
    salary = _clean(job.get("salary"))
    if salary and _visible(head, _SALARY) != [salary]:
        return Decision("mismatch", "职位日薪已变更或缺失")
    text = _clean(head.inner_text(timeout=1800))
    if re.search(
        r"已关闭|停止招聘|已下线|已结束|已失效|不再招聘|非实习|不招实习|不接受实习|实习勿扰|全职|兼职|社招|正式岗",
        text,
    ):
        return Decision("mismatch", "职位已关闭或非实习岗")
    if not re.search(r"实习|(?<![a-z])intern(?:ship)?(?![a-z])", title, re.I):
        return Decision("mismatch", "职位标题缺少实习标记")
    return Decision("ready", "详情一致")


def _apply_button(page):
    return page.locator(_HEADER).locator(_CHAT).filter(has_text=re.compile(r"^\s*立即沟通\s*$"))


def _confirmed_popup(page) -> bool:
    """没有明确成功文案时，同时要求主按钮变化和同一浮层中的两个操作。"""
    if _visible(page.locator(_HEADER), _CHAT) != ["继续沟通"]:
        return False
    for dialog in page.locator(_DIALOG).all():
        labels = set(_visible(dialog, _BUTTON))
        if {"留在此页", "继续沟通"}.issubset(labels):
            return True
    return False


def inspect_detail(page, job: dict) -> Decision:
    """仅检查独立详情。推荐职位、页面正文或不可见元素均不作为投递依据。"""
    try:
        state = check_session(page)
        if state.status != "ready":
            return state
        identity = _check_identity(page, job)
        if identity.status != "ready":
            return identity
        head = page.locator(_HEADER)
        buttons = _visible(head, _BUTTON)
        heading_text = head.inner_text(timeout=1800)
        if _ALREADY.intersection(_visible(head, _CHAT)):
            return Decision("already", "目标岗位已沟通或已投递")
        if _ALREADY.intersection(buttons) or any(t in heading_text for t in _ALREADY):
            return Decision("mismatch", "详情页出现历史沟通提示，跳过")
        if page.locator(_DIALOG).count():
            return Decision("mismatch", "详情页有未处理的浮层")
        btn = _apply_button(page)
        if (
            _visible(head, _CHAT) != ["立即沟通"]
            or buttons.count("立即沟通") != 1
            or btn.count() != 1
            or not btn.is_enabled(timeout=1200)
        ):
            return Decision("mismatch", "未找到唯一可用的立即沟通按钮")
        return Decision("ready", "职位与沟通按钮已核实")
    except Exception as exc:
        return Decision("mismatch", f"无法核实职位详情（{type(exc).__name__}）")


def click_and_confirm(page, job: dict) -> Decision:
    """单次操作，无重试。调用前应持久化预留记录，uncertain 必须留待人工核实。"""
    if not all(
        isinstance(job.get(k), str) and job[k].strip()
        for k in ("jid", "bid", "title", "company", "city", "salary")
    ):
        return Decision("mismatch", "投递前缺少职位或企业核验字段")
    state = inspect_detail(page, job)
    if state.status != "ready":
        return state
    try:
        # 固定本次检查过的元素，避免导航或重渲染后 locator 自动匹配另一岗位。
        handles = _apply_button(page).element_handles()
        if len(handles) != 1:
            return Decision("mismatch", "沟通按钮发生变化")
        btn = handles[0]
        # 仅允许页面事件触发的原地操作，不跟随任意跳转链接。
        href = (btn.get_attribute("href") or "").strip().lower()
        if href not in {"", "#", "javascript:;", "javascript:void(0)", "javascript:void(0);"}:
            return Decision("mismatch", "沟通按钮含未知跳转地址")
        state = inspect_detail(page, job)
        if state.status != "ready":
            return state
        if (
            not btn.is_visible()
            or not btn.is_enabled()
            or _clean(btn.inner_text()) != "立即沟通"
            or btn.get_attribute("disabled") is not None
            or btn.get_attribute("aria-disabled") == "true"
            or "disabled" in (btn.get_attribute("class") or "").lower()
            or not _same_job(page, job["jid"])
        ):
            return Decision("mismatch", "点击前页面或按钮发生变化")
    except Exception as exc:
        return Decision("mismatch", f"点击前未能完成核验（{type(exc).__name__}）")

    try:
        btn.click(timeout=2500)
        for _ in range(12):
            page.wait_for_timeout(350)
            state = check_session(page)
            if state.status != "ready":
                return Decision("uncertain", f"点击后无法确认，{state.reason}", state.status)
            if not _same_job(page, str(job["jid"])):
                return Decision("uncertain", "点击后页面跳转，未核实回执")
            dialogs = _visible(page, _DIALOG)
            if any(_NEGATIVE.search(t) for t in dialogs):
                return Decision("uncertain", "点击后出现异常提示或额外确认")
            if any(_ACK.search(t) for t in dialogs) or (dialogs and _confirmed_popup(page)):
                if _check_identity(page, job).status == "ready":
                    return Decision("sent", "原职位详情页显示沟通成功回执")
                return Decision("uncertain", "回执所在职位已变化")
        return Decision("uncertain", "未看到明确成功回执，禁止自动重试")
    except Exception as exc:
        return Decision("uncertain", f"沟通结果待核实（{type(exc).__name__}）")
