"""初始化私人数据、登录和控制定时任务。任何管理命令都不会发起沟通。"""

import argparse
from contextlib import closing
from datetime import date
import json
import sqlite3

import boss_auto as runner
import boss_base as base
from boss_login import LoginTimeout, home_ready, wait_for_login
from boss_notify import notify
from boss_history import History
from boss_source import Stop


def initialize():
    """仅首次初始化全新目录。缺失任一历史库时不自动重建，防止丢掉去重记录。"""
    present = [path.is_file() for path in (base.SETTING, base.DB, base.STORE)]
    if all(present):
        print("已初始化，保留现有配置和历史。")
    elif any(present) or any(path.name != "task.lock" for path in base.DATA.iterdir()):
        raise RuntimeError("数据目录已有其他文件或缺少配置或历史库，请检查目录并恢复备份")
    else:
        with closing(sqlite3.connect(base.DB)) as db:
            db.executescript(
                """
                CREATE TABLE applied(job_id TEXT PRIMARY KEY,title TEXT,salary TEXT,
                                     company TEXT,company_size TEXT,applied_at TEXT);
                CREATE TABLE daily(date TEXT PRIMARY KEY,sent INTEGER NOT NULL);
            """
            )
        with closing(History(base.STORE, base.DB)):
            pass
        with base.SETTING.open("xb") as fp:
            fp.write((base.ROOT / "config.example.json").read_bytes())
    print("私人配置", base.SETTING)


def login():
    if not base.SETTING.is_file():
        raise RuntimeError("请先初始化")
    runner.ARM.unlink(missing_ok=True)
    runner.PREVIEW.unlink(missing_ok=True)
    with base.browser(login=True) as page:
        try:
            if not home_ready(page):
                print("请在专用窗口手动登录，最多等待 5 分钟。")
                wait_for_login(page, lambda: None, manual=True)
        except LoginTimeout:
            raise RuntimeError("等待已结束，请重新执行 login 完成登录") from None
        except Stop as exc:
            if exc.status in ("network", "blocked", "quota"):
                notify(exc.status)
            raise
    print("登录检查通过。请预览并核实结果后再启用。")


def arm():
    opt, sig = runner.checked_config()
    if not opt["enabled"]:
        raise RuntimeError("配置中 enabled 尚未打开")
    if not runner.PREVIEW.is_file() or runner.PREVIEW.read_text(encoding="ascii") != sig:
        raise RuntimeError("请先用当前配置完成一次预览并核实结果")
    if runner.SUSPEND.exists():
        why = json.loads(runner.SUSPEND.read_text(encoding="utf8"))
        if why["status"] == "quota" and why["date"] == date.today().isoformat():
            raise RuntimeError("平台今日额度已用完，不能恢复")
        runner.SUSPEND.unlink()
    runner.ARM.write_text(sig, encoding="ascii")
    runner.PAUSE.unlink(missing_ok=True)
    runner.check_control(True, sig)
    print("已允许 scheduled 模式发起真实沟通。本命令不会启动或注册任务。")


def status():
    print("私人目录", base.DATA)
    if not base.SETTING.is_file():
        print("尚未初始化")
        return
    try:
        opt, sig = runner.checked_config()
        runner.check_control(True, sig)
        print("真实沟通开关", "已启用" if opt["enabled"] else "未启用")
    except (Stop, RuntimeError, ValueError) as exc:
        print("真实沟通已停用", exc)
    if base.DB.is_file() and base.STORE.is_file():
        with closing(History(base.STORE, base.DB)) as history:
            sent, pending = history.today()
            print("今日已确认", sent, "今日待核实", pending, "累计待核实", history.pending())
    print("报告目录", base.DATA / "reports")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command", nargs="?", default="status", choices=("init", "login", "arm", "pause", "status")
    )
    action = parser.parse_args().command
    base.runtime_guard()
    if action == "status":
        status()
        return
    if action == "pause":
        if not base.SETTING.is_file():
            raise RuntimeError("尚未初始化")
        # 允许从另一个终端立即请求停止，无须等正在执行的任务释放锁。
        runner.PAUSE.touch()
        print("已暂停。已发出的请求无法撤回。")
        return
    base.DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    with runner.single_task():
        {"init": initialize, "login": login, "arm": arm}[action]()


if __name__ == "__main__":
    try:
        main()
    except (Stop, ValueError, RuntimeError, OSError, sqlite3.Error) as exc:
        raise SystemExit(str(exc)) from None
