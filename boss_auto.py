"""公司定向投递。默认预览。只有已启用的计划任务路径允许真实沟通。"""

from datetime import datetime, date
import contextlib
import hashlib
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import re
import sqlite3
import sys
import time

from boss_base import DATA, DB, LOG, SETTING, STORE, browser, runtime_guard
from boss_detail import Decision, click_and_confirm, inspect_detail
from boss_history import History
from boss_login import LoginTimeout, process_jobs, verify_late_login
from boss_notify import notify, retry_pending
from boss_report import write_report
from boss_source import (
    company_scan,
    config,
    decision_or_stop,
    detail_url,
    load_detail,
    Stop,
    visit,
    select_jobs,
)

PREVIEW = DATA / "preview-ok"
PAUSE = DATA / "pause"
ARM = DATA / "armed"
SUSPEND = DATA / "暂停原因.json"


def stamp():
    return datetime.now().isoformat(" ", timespec="seconds")


def signature():
    return hashlib.sha256(SETTING.read_bytes()).hexdigest()


def validate(opt):
    if not isinstance(opt, dict) or not all(
        type(opt.get(k)) is bool for k in ("enabled", "headless")
    ):
        raise ValueError("enabled 和 headless 必须是布尔值")
    limits = {
        "per_run": (1, 5),
        "per_day": (1, 40),
        "pages": (1, 10),
        "details_per_company": (1, 50),
        "salary_min_daily": (200, 100000),
        "salary_tolerance": (0, 20),
        "company_size_min": (1000, 10000000),
    }
    for key, (low, high) in limits.items():
        if type(opt.get(key)) is not int or not low <= opt[key] <= high:
            raise ValueError(f"{key} 必须是 {low} 至 {high} 的整数")

    def valid_list(items):
        return (
            isinstance(items, list)
            and all(
                isinstance(x, str) and x.strip() and x.strip() == x and x not in ("*", "?")
                for x in items
            )
            and len(set(items)) == len(items)
        )

    for key in ("companies", "keywords", "exclude_roles"):
        if not valid_list(opt.get(key)) or (key != "exclude_roles" and not opt[key]):
            raise ValueError(f"请检查 {key} 的列表内容")
    names = set(opt["companies"])
    ids = opt.get("brand_ids")
    if (
        not isinstance(ids, dict)
        or set(ids) != names
        or not all(
            isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_~-]{12,80}", x) for x in ids.values()
        )
        or len(set(ids.values())) != len(names)
    ):
        raise ValueError("每家公司需要一个独立的公司编号")
    aliases = opt.get("aliases")
    if (
        not isinstance(aliases, dict)
        or not set(aliases) <= names
        or not all(map(valid_list, aliases.values()))
    ):
        raise ValueError("公司别名应按目标公司分别填写")


def save_json(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)


def check_control(live, sig, *, allow_recheck=False):
    if live and PAUSE.exists():
        raise Stop("paused", "已手动暂停")
    if live and (
        not ARM.exists() or sig != ARM.read_text(encoding="ascii").strip() or sig != signature()
    ):
        raise Stop("paused", "任务未启用或定向配置已变化")
    if live and SUSPEND.exists():
        reason = json.loads(SUSPEND.read_text(encoding="utf8"))
        if allow_recheck and reason["status"] == "login" and reason.get("recheck_signature") == sig:
            return True
        if reason["status"] != "quota" or reason["date"] == date.today().isoformat():
            raise Stop("paused", reason["reason"])
    return False


def recheck_login(sig):
    def guard():
        if not check_control(True, sig, allow_recheck=True):
            raise Stop("paused", "等待登录状态已改变，停止复核")

    try:
        with browser() as page:
            verify_late_login(page, guard)
    except Stop as exc:
        if exc.status in ("quota", "blocked"):
            save_json(
                SUSPEND, dict(date=date.today().isoformat(), status=exc.status, reason=str(exc))
            )
            notify(exc.status)
        elif exc.status == "network":
            notify("network")
        raise
    guard()
    SUSPEND.unlink()
    LOG.info("已确认登录恢复，即将检查定向任务。")


@contextlib.contextmanager
def single_task():
    with (DATA / "task.lock").open("a+b") as fp:
        fp.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Stop("busy", "另一个定向任务正在运行") from exc
        # 文件关闭后，操作系统会释放锁。
        yield


class Round:
    def __init__(self, live, opt, sig):
        self.live, self.opt, self.sig = live, opt, sig
        self.start = time.time()
        self.cfg = config(opt)
        self.jobs = {}
        self.partial = False
        self.attempted = False
        self.cache = {}
        self.report = dict(
            mode="scheduled" if live else "preview",
            started=stamp(),
            status="运行中",
            message="准备检查公司招聘页",
            today=0,
            limit=opt["per_day"],
            target_count=len(opt["companies"]),
            direction_count=len(opt["keywords"]),
            per_run=opt["per_run"],
            companies=[],
            jobs=[],
            sent=0,
            unknown=0,
        )
        self.history = None
        self.seen = set()
        self.output = DATA / ("自动投递记录.html" if live else "预览记录.html")

    def check(self):
        check_control(self.live, self.sig)
        if time.time() - self.start > 45 * 60:
            raise Stop("timeout", "本轮已到时间上限，停止执行")

    def write(self, msg, status="运行中"):
        LOG.info(msg)
        if self.history:
            self.report["today"] = self.history.today()[0]
        self.report.update(
            message=msg, status=status, updated=stamp(), jobs=list(self.jobs.values())
        )
        write_report(self.output, self.report)
        if status != "运行中":
            d = DATA / "reports"
            d.mkdir(exist_ok=True)
            name = (
                datetime.fromtimestamp(self.start).strftime("%Y%m%d-%H%M%S-")
                + self.report["mode"]
                + ".html"
            )
            write_report(d / name, self.report)

    def observe(self, j, status, reason):
        labels = {
            "ready": "候选",
            "already": "已沟通",
            "mismatch": "跳过",
            "sent": "已发起沟通",
            "uncertain": "待核实",
            "pending": "预留中",
            "login": "登录失效",
            "quota": "达到上限",
            "blocked": "已暂停",
        }
        self.jobs[j["jid"]] = {
            **{k: j[k] for k in ("jid", "company", "title", "salary", "city", "score")},
            "status": labels.get(status, status),
            "reason": reason,
        }
        if self.history:
            self.history.remember(j, reason, already=status == "already")
        if status == "already":
            self.seen.add(j["jid"])

    def known(self, jid):
        return jid in self.seen or (self.history and self.history.known(jid))

    def remaining(self):
        return self.history.remaining(self.opt["per_run"], self.opt["per_day"])

    def scan(self, page):
        candidates = {}
        failures = 0
        for target in self.opt["companies"]:
            self.check()
            stat = dict(company=target, pages=0, cards=0, matched=0, qualified=0, note="")
            self.report["companies"].append(stat)
            try:
                rows = company_scan(
                    page,
                    target,
                    self.opt,
                    self.cfg,
                    self.check,
                    self.cache,
                    self.known,
                    stat,
                    self.observe,
                )
                for j in rows:
                    self.observe(j, "ready", "符合定向筛选，按评分排序")
                    candidates[j["jid"]] = j
                failures = 0
            except Stop:
                stat["note"] = "检查时中止"
                raise
            except Exception as e:
                self.partial = True
                stat["note"] = f"页面读取失败（{type(e).__name__}），跳过本公司"
                LOG.warning("%s %s", target, stat["note"])
                failures += 1
                if failures >= 3:
                    raise Stop("network", "连续三家公司读取失败，本轮停止")
            self.write(
                f"{target} · {stat['pages']} 页，{stat['cards']} 个岗位，命中 {stat['matched']} 个，合格 {stat['qualified']} 个。{stat['note']}"
            )
        if not any(c["cards"] for c in self.report["companies"]):
            raise Stop("network", "所有公司都没有读到岗位，检查登录状态或页面结构")
        return sorted(candidates.values(), key=lambda x: -x["score"])

    def send(self, page, ranked):
        if not self.live or self.history is None:
            raise RuntimeError("预览禁止投递")
        attempts = 0
        for j in ranked:
            self.check()
            if attempts >= self.opt["per_run"] or self.remaining() <= 0:
                break
            if self.known(j["jid"]):
                continue
            visit(page, detail_url(j["jid"]), self.check)
            # 重新读取详情，防止扫描之后标题、雇主、薪资等变化。
            row = load_detail(page, j["jid"], j["bid"], j["title"])
            match, _ = select_jobs(
                [row] if row else [], self.cfg, j["target"], self.opt["keywords"]
            )
            if not match or any(
                match[0][k] != j[k] for k in ("company", "title", "salary", "city", "company_size")
            ):
                self.observe(j, "mismatch", "职位或雇主信息发生变化")
                continue
            d = decision_or_stop(inspect_detail(page, j))
            if d.status != "ready":
                self.observe(j, d.status, d.reason)
                continue
            self.check()
            if not self.history.reserve(j, self.opt["per_run"], self.opt["per_day"]):
                continue
            attempts += 1
            self.attempted = True
            self.observe(j, "pending", "已预留名额，若中断则不自动重试")
            self.write("核实后发起沟通 · " + j["company"] + " " + j["title"])
            self.check()
            result = click_and_confirm(page, j)
            # 部分页面没有弹层。只重新读取同一职位，查看服务端是否已将
            # 本次点击前的「立即沟通」更新为「继续沟通」。绝不再次点击。
            if (
                result.status == "uncertain"
                and not result.halt
                and result.reason.startswith("未看到明确成功回执")
            ):
                try:
                    visit(page, detail_url(j["jid"]), self.check)
                    after = decision_or_stop(inspect_detail(page, j))
                    fresh = load_detail(page, j["jid"], j["bid"], j["title"])
                    if (
                        after.status == "already"
                        and fresh
                        and all(fresh.get(k) == j[k] for k in ("company", "jid", "title", "salary"))
                    ):
                        result = Decision("sent", "点击前未沟通，重新打开同一岗位后平台确认已沟通")
                except Stop as exc:
                    result = Decision("uncertain", str(exc), exc.status)
                except Exception:
                    LOG.warning("无法复核此次沟通，不再重试")
            self.history.finish(j, result)
            self.observe(j, result.status, result.reason)
            LOG.info("%s %s %s", j["company"], j["title"], result.reason)
            if result.status == "sent":
                self.report["sent"] += 1
                self.write("已确认沟通 · " + j["company"] + " " + j["title"])
                time.sleep(12)
            elif result.status == "uncertain":
                self.report["unknown"] += 1
                raise Stop(
                    result.halt or "uncertain", result.reason + "。本岗位不再自动重试，本轮已停止。"
                )
            else:
                decision_or_stop(result)

    def run(self):
        self.check()
        if self.live:
            self.history = History(STORE, DB)
            if not self.history.start_slot():
                LOG.info("该时段已执行，跳过")
                return 0
            if not self.remaining():
                self.write("本时段或今日额度已满，无需扫描", "完成")
                return 0
        else:
            with contextlib.closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)) as db:
                self.seen.update(r[0] for r in db.execute("select job_id from applied"))
                daily = db.execute(
                    "select sent from daily where date=?", (date.today().isoformat(),)
                ).fetchone()
                self.report["today"] = daily[0] if daily else 0
            local = STORE
            if local.exists():
                with contextlib.closing(
                    sqlite3.connect(local.as_uri() + "?mode=ro", uri=True)
                ) as db:
                    self.seen.update(
                        r[0]
                        for r in db.execute(
                            "select jid from contacts where status in ('already','sent','pending','uncertain')"
                        )
                    )
        self.write("正在核对专用浏览器和目标公司")
        with browser() as page:
            candidates = process_jobs(self, page)
        total = sum(c["cards"] for c in self.report["companies"])
        msg = f"已读取 {total} 个岗位，筛选出 {len(candidates)} 个候选。"
        msg += (
            f"本轮确认新沟通 {self.report['sent']} 个。"
            if self.live
            else "本次只预览，未点击沟通。"
        )
        self.write(msg, "完成")
        if self.live and self.partial:
            notify("partial")
        return 0


def checked_config():
    if not SETTING.is_file():
        raise RuntimeError("请先运行 python manage.py init")
    raw = SETTING.read_bytes()
    opt = json.loads(raw.decode("utf-8-sig"))
    sig = hashlib.sha256(raw).hexdigest()
    validate(opt)
    if "exampleCompany001" in opt["brand_ids"].values():
        raise ValueError("请先替换示例公司编号")
    if not DB.is_file() or not STORE.is_file():
        raise RuntimeError("找不到投递历史，请恢复本机数据库")
    return opt, sig


def execute(live):
    runtime_guard()
    opt, sig = checked_config()
    if live and not opt["enabled"]:
        raise Stop("paused", "真实沟通开关未启用")
    with single_task():
        if live:
            if not PAUSE.exists():
                retry_pending()
            if check_control(True, sig, allow_recheck=True) is True:
                recheck_login(sig)
            check_control(True, sig)
        else:
            PREVIEW.unlink(missing_ok=True)
        task = Round(live, opt, sig)
        try:
            code = task.run()
            companies = task.report["companies"]
            if (
                not live
                and code == 0
                and sig == signature()
                and len(companies) == len(opt["companies"])
                and all(c.get("verified") for c in companies)
            ):
                PREVIEW.write_text(sig, encoding="ascii")
                LOG.info("所有目标公司均通过预览检查")
            elif not live:
                LOG.warning("未能核实所有目标公司或配置已变更，请核对配置和页面后重新预览")
                return 2
            return code
        except Stop as e:
            if live and e.status in ("login", "blocked", "quota"):
                record = dict(date=date.today().isoformat(), status=e.status, reason=str(e))
                if isinstance(e, LoginTimeout):
                    record["recheck_signature"] = sig
                save_json(SUSPEND, record)
                if e.status != "quota" and not isinstance(e, LoginTimeout):
                    PREVIEW.unlink(missing_ok=True)
            task.write(
                str(e), "暂停" if e.status in ("blocked", "login", "paused", "quota") else "已停止"
            )
            if live and e.status not in ("paused", "busy") and not isinstance(e, LoginTimeout):
                notify(e.status, uncertain=bool(task.report["unknown"]))
            if live and e.status not in ("paused", "quota"):
                LOG.warning(str(e) + " 请查看 " + str(task.output))
            return 2
        except Exception as exc:
            reason = f"本轮中断（{type(exc).__name__}），不会自动重发已预留的岗位。"
            task.write(reason, "出错")
            raise
        finally:
            if task.history:
                task.history.close()


def main():
    runtime_guard()
    if not SETTING.is_file():
        if sys.argv[1:] == ["scheduled"]:
            notify("error")
        raise SystemExit("请先运行 python manage.py init 并编辑私人配置")
    handlers = [
        RotatingFileHandler(
            DATA / "运行日志.txt", maxBytes=1024 * 1024, backupCount=3, encoding="utf8"
        )
    ]
    if sys.stdout:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, handlers=handlers, format="%(asctime)s %(message)s")
    if sys.argv[1:] not in ([], ["preview"], ["scheduled"]):
        raise SystemExit("允许的模式为 preview 或 scheduled")
    live = sys.argv[1:] == ["scheduled"]
    try:
        return execute(live)
    except Stop as e:
        LOG.info("跳过执行 %s", e)
        return 0
    except Exception as e:
        LOG.exception("本轮异常 %s", type(e).__name__)
        if live:
            notify("error")
            LOG.error("定向任务已中止，请查看运行日志。")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
