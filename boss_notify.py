"""PushPlus 只发送固定类别的任务提醒，禁止转发网页、异常原文或登录数据。"""

from datetime import datetime
import getpass
import json
import os
import re
import sys
import time
import urllib.request

from boss_base import DATA, LOG, ROOT, runtime_guard


URL = "https://www.pushplus.plus/send"
KEY_FILE = DATA / "pushplus.dpapi"
PENDING = DATA / "pushplus-pending.json"
RESUME = "处理完毕后，请重新预览并执行 python manage.py arm。"
EVENTS = {
    "first_login": (
        "请在电脑上扫码登录",
        "请在任务电脑的 BOSS 直聘官网窗口，用微信扫描当前二维码并按提示确认。需要短信验证时请在原页面操作。本次只检查登录，不会投递。",
    ),
    "login_wait": (
        "定向投递正在等你登录",
        "请在任务电脑的 BOSS 官网窗口用微信扫码确认，或在原页面完成验证码登录。5 分钟内确认会自动继续，超时后下一轮先检查登录状态。",
    ),
    "blocked": (
        "安全验证或访问受限",
        "任务已暂停。请在专用浏览器检查 BOSS 官网，按页面提示手动验证。" + RESUME,
    ),
    "login": ("登录状态失效", "任务已暂停。请在专用浏览器重新登录 BOSS 直聘。" + RESUME),
    "quota": ("平台今日额度已用完", "今天已暂停，下一自然日自动检查，无需手动恢复。"),
    "uncertain": ("沟通结果待核实", "本轮已停止。请到 BOSS 消息中核对结果，该岗位不会自动重试。"),
    "network": ("岗位页面读取失败", "本轮已停止。请检查网络、浏览器和本机运行报告。"),
    "partial": ("部分公司页面读取失败", "本轮已结束，未读到的公司已跳过。请查看本机报告。"),
    "timeout": ("本轮运行超时", "本轮已停止。请检查网络和本机运行报告。"),
    "error": ("定向任务运行异常", "本轮已中止。请检查专用浏览器、配置、数据库及本机运行日志。"),
    "test": (
        "推送测试",
        "这是一条测试通知。遇到安全验证、登录失效或任务异常时会在这里提醒你。本次测试没有投递。",
    ),
}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _credential():
    if KEY_FILE.is_file():
        import win32crypt

        _, raw = win32crypt.CryptUnprotectData(KEY_FILE.read_bytes(), None, None, None, 1)
        return raw.decode("ascii")
    return os.environ.get("PUSHPLUS_TOKEN", "").strip()


def setup():
    """仅接受无回显的终端输入。用当前 Windows 用户的 DPAPI 密钥保护。"""
    if os.name != "nt" or not sys.stdin.isatty() or os.environ.get("GITHUB_ACTIONS"):
        raise RuntimeError("需要交互式 Windows 终端")
    import win32crypt

    value = getpass.getpass("PushPlus Token (hidden): ").strip()
    if not re.fullmatch(r"[0-9a-fA-F]{32}", value):
        raise ValueError("Token 格式无效")
    DATA.mkdir(parents=True, exist_ok=True)
    blob = win32crypt.CryptProtectData(value.encode("ascii"), "BOSS PushPlus", None, None, None, 1)
    if win32crypt.CryptUnprotectData(blob, None, None, None, 1)[1] != value.encode("ascii"):
        raise RuntimeError("无法验证本机密钥")
    tmp = KEY_FILE.with_suffix(".dpapi.tmp")
    tmp.write_bytes(blob)
    tmp.replace(KEY_FILE)
    print("PushPlus 已按当前 Windows 用户加密保存。")


def _post(key, event, when, uncertain):
    title, help_text = EVENTS[event]
    timestamp = datetime.fromtimestamp(when).astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
    content = f"发生时间 {timestamp}\n{help_text}"
    if uncertain and event != "uncertain":
        content += "\n本轮有沟通结果待核实，请检查 BOSS 消息，相关岗位不会自动重试。"
    if time.time() - when > 300 and event in ("first_login", "login_wait"):
        content = f"发生时间 {timestamp}\n上次登录提醒延迟发送。若尚未登录，请在任务电脑上用专用浏览器登录。"
    elif time.time() - when > 300:
        content += "\n这是延迟送达的提醒，若已处理可忽略。"
    payload = {"title": f"BOSS 直聘 · {title}", "content": content, "template": "txt"}
    payload["token"] = key
    request = urllib.request.Request(
        URL,
        method="POST",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    with urllib.request.build_opener(_NoRedirect()).open(request, timeout=12) as response:
        result = json.loads(response.read(65536))
    code = result.get("code")
    if type(code) is int and code == 200:
        LOG.info("PushPlus 已受理提醒（%s）", event)
        return True
    LOG.warning(
        "PushPlus 未受理，返回码 %s", code if type(code) is int and 100 <= code <= 999 else "无效"
    )
    return False


def notify(event, *, uncertain=False, retry_at=None):
    """一次只发一条。失败时仅缓存事件类型和时间，绝不影响投递状态。"""
    if os.environ.get("GITHUB_ACTIONS") or event not in EVENTS:
        return None
    when = time.time() if retry_at is None else retry_at
    try:
        key = _credential()
        if not key:
            return None
        if not re.fullmatch(r"[0-9a-fA-F]{32}", key):
            LOG.warning("PushPlus 凭证格式错误")
            return False
        ok = _post(key, event, when, uncertain)
    except Exception as exc:
        # 响应正文及异常信息可能带有凭证，日志仅记录类型。
        LOG.warning("PushPlus 暂不可用（%s）", type(exc).__name__)
        ok = False
    if not ok and event != "test" and retry_at is None:
        try:
            temp = PENDING.with_suffix(".tmp")
            temp.write_text(json.dumps([event, when, bool(uncertain)]), encoding="ascii")
            temp.replace(PENDING)
        except OSError:
            LOG.warning("未能保存待补发提醒")
    return ok


def retry_pending():
    """只在下次正式调度时补发一次，不重试任何岗位操作。"""
    if os.environ.get("GITHUB_ACTIONS"):
        return
    try:
        if not PENDING.is_file():
            return
        event, when, uncertain = json.loads(PENDING.read_text(encoding="ascii"))
        if (
            event in EVENTS
            and event != "test"
            and type(when) in (int, float)
            and 0 <= time.time() - when <= 12 * 3600
            and type(uncertain) is bool
        ):
            notify(event, uncertain=uncertain, retry_at=when)
        PENDING.unlink(missing_ok=True)
    except (OSError, TypeError, ValueError):
        LOG.warning("无法读取上一次待补发提醒")


def main():
    import logging

    runtime_guard()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("GitHub Actions 不读取或使用通知凭证")
    if sys.argv[1:] == ["setup"]:
        try:
            setup()
        except Exception as exc:
            raise SystemExit(f"本机配置失败（{type(exc).__name__}）") from None
    elif sys.argv[1:] == ["test"]:
        if not notify("test"):
            raise SystemExit("测试未确认受理，请检查凭证与网络。")
        print("PushPlus code=200，测试请求已受理。")
    else:
        raise SystemExit("用法：python boss_notify.py setup 或 python boss_notify.py test")


if __name__ == "__main__":
    main()
