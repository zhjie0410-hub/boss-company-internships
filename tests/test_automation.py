import contextlib
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from unittest import TestCase
from unittest.mock import patch, Mock, MagicMock
import uuid
import boss_auto as runner
from boss_base import ROOT
from boss_detail import Decision
from boss_history import History
import boss_source as source

EXAMPLE = ROOT / "config.example.json"


def settings():
    return {**json.loads(EXAMPLE.read_text(encoding="utf8")), "per_run": 5, "per_day": 40}


def job(i):
    return dict(
        jid="testid" + str(i),
        title="数据分析实习生",
        company="示例科技集团",
        city="上海",
        salary="230-300元/天",
        company_size="10000人以上",
        score=90,
        target="示例科技",
        bid="companyid",
    )


class Setup(TestCase):
    def setUp(self):
        self.stamp = datetime(2026, 12, 15, 12, 0).timestamp()
        self.root = Path(__file__).resolve().parent / ("_mock_" + uuid.uuid4().hex)
        self.root.mkdir()
        self.addCleanup(self.clean)
        original = self.root / "state.db"
        db = sqlite3.connect(original)
        db.executescript(
            """CREATE TABLE applied(job_id text primary key,title text,salary text,
             company text,company_size text,applied_at text);
             CREATE TABLE daily(date text primary key,sent integer);
             INSERT INTO applied(job_id) VALUES('prior');
             INSERT INTO daily VALUES('2026-12-15',2);"""
        )
        db.commit()
        db.close()
        self.db = History(self.root / "new.db", original, lambda: self.stamp)
        self.addCleanup(self.db.close)

    def clean(self):
        for f in self.root.iterdir():
            if f.is_file():
                f.unlink()
        self.root.rmdir()

    def reserve(self, i):
        return self.db.reserve(job(i), 5, 40)

    def send(self, i):
        self.assertTrue(self.reserve(i))
        self.db.finish(job(i), Decision("sent", "已确认"))


class LimitTests(Setup):
    def test_existing_and_reopen(self):
        self.assertTrue(self.db.known("prior"))
        self.assertTrue(self.reserve(1))
        with contextlib.closing(
            History(self.root / "new.db", self.root / "state.db", lambda: self.stamp)
        ) as other:
            self.assertFalse(other.reserve(job(1), 5, 40))
            self.assertEqual(other.pending(), 1)
            self.assertEqual(other.remaining(5, 40), 4)

    def test_five_sliding(self):
        for i in range(5):
            self.send(i)
            self.stamp += 60
        self.assertFalse(self.reserve(5))
        self.assertEqual(self.db.today(), (7, 0))
        self.stamp += 10800 - 5 * 60
        self.assertTrue(self.reserve(5))
        self.assertFalse(self.reserve(6))

    def test_midnight(self):
        self.stamp += 11 * 3600
        for i in range(5):
            self.send(i)
        self.stamp += 3601
        self.assertEqual(self.db.today(), (0, 0))
        self.assertFalse(self.reserve(6))

    def test_daily_and_already(self):
        self.db.db.execute("UPDATE boss.daily SET sent=39")
        self.db.db.commit()
        self.db.remember(job("a"), "之前已沟通", True)
        self.assertTrue(self.db.known(job("a")["jid"]))
        self.send(1)
        self.assertEqual(self.db.today(), (40, 0))
        self.stamp += 4 * 3600
        self.assertFalse(self.reserve(2))
        self.assertEqual(self.db.remaining(99, 999), 0)

    def test_ambiguous(self):
        self.assertTrue(self.reserve(1))
        self.db.finish(job(1), Decision("uncertain", "未知"))
        self.assertEqual(self.db.today(), (2, 1))
        self.assertFalse(self.reserve(1))
        self.stamp += 86400
        self.assertFalse(self.reserve(1))
        self.assertEqual(self.db.today(), (0, 0))

    def test_no_double_count(self):
        self.send(0)
        self.assertFalse(self.reserve(0))
        with self.assertRaises(RuntimeError):
            self.db.finish(job(0), Decision("sent", "duplicated"))
        self.assertEqual(self.db.today(), (3, 0))

    def test_slot(self):
        self.assertTrue(self.db.start_slot())
        self.assertFalse(self.db.start_slot())
        self.stamp += 10800
        self.assertTrue(self.db.start_slot())


class RunTests(Setup):
    def make(self, live):
        task = runner.Round(live, settings(), "fake")
        task.history = self.db
        task.check = Mock()
        task.write = Mock()
        return task

    def test_config(self):
        opt = settings()
        runner.validate(opt)
        cfg = source.config(opt)
        self.assertFalse(cfg["job"]["city_name"])
        self.assertNotIn("运营", cfg["job"]["exclude_roles"])
        self.assertEqual(cfg["job"]["direction_words"], opt["keywords"])
        for key, bad in [("per_day", 41), ("per_run", 6), ("companies", [])]:
            with self.assertRaises(ValueError):
                runner.validate({**opt, key: bad})

    def test_prevention(self):
        with patch.object(runner, "click_and_confirm") as send:
            with self.assertRaises(RuntimeError):
                self.make(False).send(Mock(), [job(1)])
            send.assert_not_called()

    def test_flow(self):
        for f in ["visit", "load_detail", "select_jobs", "inspect_detail", "click_and_confirm"]:
            setattr(self, f, self.enterContext(patch.object(runner, f)))
        self.enterContext(patch.object(runner.time, "sleep"))
        self.select_jobs.return_value = ([job(1)], {})
        self.inspect_detail.return_value = Decision("ready", "就绪")
        self.click_and_confirm.return_value = Decision("sent", "回执")
        task = self.make(True)
        task.send(Mock(), [job(i) for i in range(8)])
        self.assertEqual(self.click_and_confirm.call_count, 5)
        self.assertEqual(task.report["sent"], 5)
        self.assertEqual(self.db.today(), (7, 0))

    def test_changed_and_uncertain(self):
        for f in ["visit", "load_detail", "select_jobs", "inspect_detail", "click_and_confirm"]:
            setattr(self, f, self.enterContext(patch.object(runner, f)))
        self.select_jobs.side_effect = [
            ([{**job(1), "salary": "100-110元/天"}], {}),
            ([job(2)], {}),
        ]
        self.inspect_detail.return_value = Decision("ready", "就绪")
        self.click_and_confirm.return_value = Decision("uncertain", "未确认")
        task = self.make(True)
        with self.assertRaises(runner.Stop):
            task.send(Mock(), [job(i) for i in (1, 2, 3)])
        self.assertEqual(self.click_and_confirm.call_count, 1)
        self.assertTrue(self.db.known(job(2)["jid"]))
        self.assertFalse(self.db.known(job(1)["jid"]))
        self.assertFalse(self.db.known(job(3)["jid"]))

    def test_revisit_confirms_without_second_click(self):
        for f in ["visit", "load_detail", "select_jobs", "inspect_detail", "click_and_confirm"]:
            setattr(self, f, self.enterContext(patch.object(runner, f)))
        self.enterContext(patch.object(runner.time, "sleep"))
        self.load_detail.return_value = job(1)
        self.select_jobs.return_value = ([job(1)], {})
        self.inspect_detail.side_effect = [
            Decision("ready", "就绪"),
            Decision("already", "继续沟通"),
        ]
        self.click_and_confirm.return_value = Decision(
            "uncertain", "未看到明确成功回执，禁止自动重试"
        )
        task = self.make(True)
        task.send(Mock(), [job(1)])
        self.assertEqual(self.visit.call_count, 2)
        self.assertEqual(self.click_and_confirm.call_count, 1)
        self.assertEqual(task.report["sent"], 1)
        self.assertEqual(self.db.today(), (3, 0))

    def test_block_after_click_never_reloads(self):
        for f in ["visit", "load_detail", "select_jobs", "inspect_detail", "click_and_confirm"]:
            setattr(self, f, self.enterContext(patch.object(runner, f)))
        self.select_jobs.return_value = ([job(1)], {})
        self.inspect_detail.return_value = Decision("ready", "就绪")
        self.click_and_confirm.return_value = Decision("uncertain", "安全验证", "blocked")
        task = self.make(True)
        with self.assertRaises(runner.Stop) as e:
            task.send(Mock(), [job(1), job(2)])
        self.assertEqual(e.exception.status, "blocked")
        self.assertEqual(self.visit.call_count, 1)
        self.assertEqual(self.click_and_confirm.call_count, 1)
        self.assertEqual(self.db.today(), (2, 1))

    def test_pause_and_arming(self):
        for attr, f in [("PAUSE", "pause"), ("ARM", "armed"), ("SUSPEND", "suspend")]:
            self.enterContext(patch.object(runner, attr, self.root / f))
        self.enterContext(patch.object(runner, "SETTING", EXAMPLE))
        sig = runner.signature()
        with self.assertRaises(runner.Stop):
            runner.check_control(True, sig)
        runner.ARM.write_text(sig)
        runner.check_control(True, sig)
        with self.assertRaises(runner.Stop):
            runner.check_control(True, "different")
        runner.PAUSE.touch()
        with self.assertRaises(runner.Stop):
            runner.check_control(True, sig)

    def test_preview_does_not_call_sender(self):
        task = runner.Round(False, settings(), "fake")
        task.check = Mock()
        task.write = Mock()
        task.scan = Mock(return_value=[job(1)])
        task.send = Mock()
        with (
            patch.object(runner, "DB", self.root / "state.db"),
            patch.object(runner, "DATA", self.root),
            patch.object(runner, "STORE", self.root / "new.db"),
            patch.object(runner, "browser", MagicMock()),
        ):
            self.assertEqual(task.run(), 0)
            task.send.assert_not_called()

    def test_paging(self):
        page = Mock()
        opt = settings()
        bid = opt["brand_ids"]["示例科技"]
        page.url = "https://www.zhipin.com/gongsi/job/" + bid + ".html"
        page.evaluate.side_effect = [
            {
                "company": "示例科技集团招聘",
                "current": str(p),
                "more": p < 3,
                "list": [
                    ("/job_detail/abcdef" + str(p) + ".html", "数据分析实习生"),
                    ("/job_detail/abcdef1.html", "数据分析实习生"),
                ],
            }
            for p in (1, 2, 3)
        ]
        stat = dict(cards=0, pages=0, matched=0, qualified=0, note="")
        with patch.object(source, "visit") as visit:
            rows = source.company_scan(
                page,
                "示例科技",
                opt,
                source.config(opt),
                Mock(),
                {},
                lambda jid: True,
                stat,
                Mock(),
            )
        self.assertEqual(visit.call_count, 3)
        self.assertEqual(stat["cards"], 3)
        self.assertEqual(stat["matched"], 3)
        self.assertFalse(rows)
