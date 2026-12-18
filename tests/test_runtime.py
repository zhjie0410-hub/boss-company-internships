"""验证公开版本的运行边界。只使用临时目录、模拟的扫描结果和浏览器。"""

from contextlib import redirect_stdout
from datetime import date
import io
import json
import os
from pathlib import Path
from uuid import uuid4
import unittest
from unittest.mock import patch

import boss_auto as runner
import boss_base as base
from boss_report import write_report
import manage


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(__file__).resolve().parent / ("_mock_" + uuid4().hex)
        self.home.mkdir()
        self.addCleanup(self.clean)
        self.enterContext(redirect_stdout(io.StringIO()))
        for module, files in (
            (base, ("DATA", "DB", "STORE", "SETTING", "PROFILE")),
            (runner, ("DATA", "DB", "STORE", "SETTING", "ARM", "PAUSE", "PREVIEW", "SUSPEND")),
        ):
            for field in files:
                value = self.home if field == "DATA" else self.home / getattr(module, field).name
                self.enterContext(patch.object(module, field, value))
        self.browser = self.enterContext(patch.object(runner, "browser"))
        self.enterContext(patch.object(base, "browser", self.browser))
        self.send = self.enterContext(patch.object(runner.Round, "send"))
        manage.initialize()

    def clean(self):
        for file in self.home.rglob("*"):
            if file.is_file():
                file.unlink()
        if (self.home / "reports").is_dir():
            (self.home / "reports").rmdir()
        self.home.rmdir()

    def configure(self, **changes):
        opt = base.settings()
        opt.update(enabled=True, brand_ids={"示例科技": "companyTest123"})
        opt.update(changes)
        runner.SETTING.write_text(json.dumps(opt), encoding="utf-8")

    def test_initialization_preserves_history_and_config(self):
        self.assertFalse(base.settings()["enabled"])
        with self.assertRaises(ValueError):
            runner.checked_config()
        self.configure()
        current = runner.signature()
        manage.initialize()
        self.assertEqual(runner.signature(), current)
        base.STORE.unlink()
        with self.assertRaises(RuntimeError):
            manage.initialize()
        with self.assertRaises(RuntimeError):
            runner.checked_config()
        self.assertFalse(base.STORE.exists())

    def test_no_live_account_in_actions(self):
        self.configure()
        with patch.dict(os.environ, GITHUB_ACTIONS="true"):
            for live in (False, True):
                with self.assertRaises(RuntimeError):
                    runner.execute(live)
        self.browser.assert_not_called()
        self.send.assert_not_called()

    def test_runtime_data_outside_checkout(self):
        with (
            patch.dict(os.environ, GITHUB_ACTIONS=""),
            patch.object(base, "DATA", base.ROOT / "local"),
        ):
            with self.assertRaises(RuntimeError):
                base.runtime_guard()

    def test_init_and_arming_never_send(self):
        self.configure()
        with self.assertRaises(RuntimeError):
            manage.arm()
        with patch.object(runner, "runtime_guard"):
            with self.assertRaises(runner.Stop):
                runner.execute(True)
            self.browser.assert_not_called()

            def fake_scan(page, target, opt, cfg, check, cache, known, stat, observe):
                stat.update(verified=True, cards=3, pages=1)
                return []

            with patch.object(runner, "company_scan", side_effect=fake_scan):
                self.assertEqual(runner.execute(False), 0)
            self.assertTrue((self.home / "预览记录.html").exists())
            manage.arm()
            runner.check_control(True, runner.signature())
            self.configure(per_day=4)
            with self.assertRaises(runner.Stop):
                runner.execute(True)
            with self.assertRaises(RuntimeError):
                manage.arm()
            self.configure(enabled=False)
            with self.assertRaises(runner.Stop):
                runner.execute(True)
        self.send.assert_not_called()

    def test_manual_pause_and_quota(self):
        self.configure()
        runner.PREVIEW.write_text(runner.signature(), encoding="ascii")
        runner.PAUSE.touch()
        runner.save_json(
            runner.SUSPEND, dict(status="quota", date=date.today().isoformat(), reason="已满")
        )
        with self.assertRaises(RuntimeError):
            manage.arm()
        self.assertTrue(runner.PAUSE.exists())
        self.assertFalse(runner.ARM.exists())

    def test_exclusive_lock(self):
        with runner.single_task():
            with self.assertRaises(runner.Stop):
                with runner.single_task():
                    self.fail("并发任务不应获得锁")
        with runner.single_task():
            pass

    def test_report_escapes_untrusted_text(self):
        path = self.home / "report.html"
        write_report(
            path,
            dict(
                mode="preview",
                target_count=2,
                direction_count=3,
                per_run=1,
                limit=4,
                jobs=[dict(title="<script>alert(1)</script>", jid="../other", reason="<img>")],
            ),
        )
        html = path.read_text(encoding="utf8")
        self.assertNotIn("<script>", html)
        self.assertNotIn("<img>", html)
        self.assertNotIn('href="https://', html)
        self.assertIn("2 家公司 · 3 个方向", html)
        self.assertIn("每 3 小时最多 1 个岗位，每天最多 4 个", html)

    def test_invalid_preferences(self):
        for changes in (
            {"per_run": True},
            {"per_day": 0},
            {"keywords": ["*"]},
            {"companies": []},
            {"aliases": {"其他公司": ["示例科技"]}},
            {"brand_ids": {"示例科技": "../not-a-brand"}},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                runner.validate(base.settings() | changes)
