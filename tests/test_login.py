"""用模拟官网页面测试本人扫码、超时和中断流程。"""

from contextlib import nullcontext
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import boss_auto as runner
import boss_login as auth
from boss_detail import Decision
from boss_source import Stop


class LoginTests(unittest.TestCase):
    def setUp(self):
        self.push = self.enterContext(patch.object(auth, "notify"))
        self.page = Mock(url=auth.SIGN_IN)
        self.page.is_closed.return_value = False
        self.page.goto.return_value = None
        self.status = self.enterContext(patch.object(auth, "check_session"))
        self.check = Mock()
        self.task = Mock(
            live=True,
            attempted=False,
            opt={},
            jobs={"old": {}},
            cache={"old": "item"},
            report={"companies": [{"stale": True}], "sent": 0, "unknown": 0},
        )

    def sequence(self, *events):
        self.status.side_effect = [Decision(event, "mock") for event in events]

    def test_first_login_waits_with_no_image_or_credentials(self):
        self.page.url = auth.HOME
        self.sequence("login", "login", "ready", "login", "ready", "ready")
        auth.wait_for_login(self.page, self.check, manual=True)
        self.push.assert_called_once_with("first_login")
        self.assertEqual(self.page.goto.call_args.args[0], auth.SIGN_IN)
        self.page.goto.assert_called_once()
        self.page.screenshot.assert_not_called()
        self.page.context.cookies.assert_not_called()
        self.assertEqual(self.status.call_count, 6)

    def test_logged_in_session_is_not_interrupted(self):
        self.page.url = auth.HOME
        self.sequence("ready", "ready")
        self.assertTrue(auth.home_ready(self.page))
        self.push.assert_not_called()

    def test_scan_restarts_with_fresh_jobs_only(self):
        self.sequence("login", "ready", "ready")
        self.task.scan.side_effect = [Stop("login", "expired"), ["new"]]
        self.assertEqual(auth.process_jobs(self.task, self.page), ["new"])
        self.task.send.assert_called_once_with(self.page, ["new"])
        self.push.assert_called_once_with("login_wait")
        self.assertEqual(self.task.report["companies"], [])
        self.assertFalse(self.task.jobs)
        self.assertFalse(self.task.cache)
        self.page.goto.assert_not_called()

    def test_second_loss_does_not_loop(self):
        self.sequence("login", "ready", "ready")
        self.task.scan.side_effect = Stop("login", "expired")
        with self.assertRaises(Stop):
            auth.process_jobs(self.task, self.page)
        self.push.assert_called_once()
        self.assertEqual(self.task.scan.call_count, 2)
        self.task.send.assert_not_called()

    def test_no_restart_after_click_or_during_preview(self):
        for live, attempted, headless, event in (
            (True, True, False, "login"),
            (False, False, False, "login"),
            (True, False, True, "login"),
            (True, False, False, "blocked"),
            (True, False, False, "quota"),
        ):
            self.task.live = live
            self.task.attempted = attempted
            self.task.opt = {"headless": headless}
            self.task.scan.side_effect = Stop(event, "stop")
            with self.assertRaises(Stop):
                auth.process_jobs(self.task, self.page)
        self.task.send.assert_not_called()
        self.push.assert_not_called()

    def test_timeout_never_sends(self):
        self.sequence("login")
        self.task.scan.side_effect = Stop("login", "expired")
        with (
            patch.object(auth, "monotonic", side_effect=[0, 301]),
            self.assertRaises(auth.LoginTimeout),
        ):
            auth.process_jobs(self.task, self.page)
        self.task.send.assert_not_called()
        self.push.assert_called_once()

    def test_manual_pause_during_wait(self):
        self.sequence("login")
        self.check.side_effect = [None, None, Stop("paused", "manual")]
        with self.assertRaises(Stop) as stop:
            auth.wait_for_login(self.page, self.check)
        self.assertEqual(stop.exception.status, "paused")
        self.page.goto.assert_not_called()

    def test_security_challenge_never_continues(self):
        self.sequence("login", "blocked")
        with self.assertRaises(Stop) as stop:
            auth.wait_for_login(self.page, self.check)
        self.assertEqual(stop.exception.status, "blocked")
        self.page.goto.assert_not_called()
        self.page.click.assert_not_called()

    def test_unexpected_origin_rejected(self):
        self.page.url = "https://www.zhipin.com.invalid/web/user/"
        with self.assertRaises(Stop) as stop:
            auth.wait_for_login(self.page, self.check)
        self.assertEqual(stop.exception.status, "blocked")
        self.status.assert_not_called()
        self.push.assert_not_called()

    def test_timeout_marker_rechecked_before_resuming(self):
        temp = Path(__file__).resolve().parent / ("_mock_" + uuid4().hex)
        temp.mkdir()
        self.addCleanup(temp.rmdir)
        for key in ("SUSPEND", "ARM", "PAUSE", "PREVIEW", "SOURCE"):
            path = temp / key
            self.enterContext(patch.object(runner, key, path, create=True))
            self.addCleanup(path.unlink, missing_ok=True)
        runner.ARM.write_text("same", encoding="ascii")
        self.enterContext(patch.object(runner, "signature", return_value="same"))
        self.enterContext(patch.object(runner, "browser", return_value=nullcontext(self.page)))
        self.enterContext(patch.object(runner, "notify"))
        record = {"status": "login", "reason": "expired", "recheck_signature": "same"}
        runner.save_json(runner.SUSPEND, record)
        with self.assertRaises(Stop):
            runner.check_control(True, "same")
        self.assertTrue(runner.check_control(True, "same", allow_recheck=True))
        runner.PAUSE.touch()
        with self.assertRaises(Stop):
            runner.check_control(True, "same", allow_recheck=True)
        runner.PAUSE.unlink()
        with self.assertRaises(Stop):
            runner.check_control(True, "changed", allow_recheck=True)
        self.sequence("login", "ready", "ready")
        with self.assertRaises(Stop):
            runner.recheck_login("same")
        self.assertTrue(runner.SUSPEND.exists())
        runner.recheck_login("same")
        self.assertFalse(runner.SUSPEND.exists())
        self.push.assert_not_called()
        for state in ("blocked", "login"):
            runner.save_json(runner.SUSPEND, {"status": state, "reason": "manual"})
            with self.assertRaises(Stop):
                runner.check_control(True, "same", allow_recheck=True)
