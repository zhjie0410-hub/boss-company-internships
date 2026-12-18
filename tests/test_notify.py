"""通知测试仅用合成数据、临时文件及模拟 HTTP。"""

from contextlib import nullcontext
import json
import os
from pathlib import Path
import time
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch
import uuid

import boss_auto as runner
import boss_notify as push


class PushPlusTests(TestCase):
    def setUp(self):
        self.private = Path(__file__).resolve().parent / ("_mock_" + uuid.uuid4().hex)
        self.private.mkdir()
        self.addCleanup(self.clean)
        self.enterContext(patch.dict(os.environ, GITHUB_ACTIONS=""))
        self.enterContext(patch.object(push, "PENDING", self.private / "pending.json"))
        self.key = uuid.uuid4().hex
        self.read = self.enterContext(patch.object(push, "_credential", return_value=self.key))
        opener = self.enterContext(patch.object(push.urllib.request, "build_opener"))
        self.post = opener.return_value.open
        self.response = self.post.return_value.__enter__.return_value
        self.response.read.return_value = b'{"code":200}'

    def clean(self):
        for path in self.private.iterdir():
            path.unlink()
        self.private.rmdir()

    def test_utf8_post(self):
        self.assertTrue(push.notify("blocked", uncertain=True))
        self.post.assert_called_once()
        req = self.post.call_args.args[0]
        self.assertEqual(req.full_url, "https://www.pushplus.plus/send")
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.get_header("Content-type"), "application/json; charset=utf-8")
        body = json.loads(req.data.decode("utf8"))
        self.assertEqual(body["token"], self.key)
        self.assertEqual(body["template"], "txt")
        self.assertIn("验证", body["title"])
        self.assertIn("待核实", body["content"])
        self.assertNotIn(self.key, body["content"])
        self.assertNotIn(str(push.ROOT), body["content"])
        self.assertFalse(push.PENDING.exists())

    def test_no_notification_for_skipped_runs_or_ci(self):
        for event in ("paused", "busy", "ready", "sent", "unknown text"):
            self.assertIsNone(push.notify(event))
        with patch.dict(os.environ, GITHUB_ACTIONS="true"):
            self.assertIsNone(push.notify("blocked"))
        self.read.assert_not_called()
        self.post.assert_not_called()

    def test_unconfigured(self):
        self.read.return_value = ""
        self.assertIsNone(push.notify("error"))
        self.post.assert_not_called()

    def test_rejected_by_service(self):
        self.response.read.return_value = json.dumps({"code": 999, "msg": self.key}).encode()
        with self.assertLogs(push.LOG, level="WARNING") as captured:
            self.assertFalse(push.notify("login"))
            push.retry_pending()
            push.retry_pending()
        self.assertNotIn(self.key, str(captured.output))
        self.assertEqual(self.post.call_count, 2)
        self.assertFalse(push.PENDING.exists())

    def test_network_error_never_leaks_values(self):
        self.post.side_effect = TimeoutError(self.key)
        with self.assertLogs(push.LOG, level="WARNING") as captured:
            self.assertFalse(push.notify("network"))
        self.assertNotIn(self.key, str(captured.output))
        self.assertNotIn(self.key, push.PENDING.read_text(encoding="ascii"))
        self.post.side_effect = None
        push.retry_pending()
        self.assertEqual(self.post.call_count, 2)
        self.assertFalse(push.PENDING.exists())

    def test_expired_notice(self):
        push.PENDING.write_text(
            json.dumps(["blocked", time.time() - 13 * 3600, False]), encoding="ascii"
        )
        push.retry_pending()
        self.post.assert_not_called()
        self.assertFalse(push.PENDING.exists())

    def test_sender_never_follows_redirects(self):
        self.assertIsNone(
            push._NoRedirect().redirect_request(None, None, 307, "", {}, "https://example.invalid")
        )

    def test_scheduled_stop_alerts_once_and_preview_is_silent(self):
        opt = {"enabled": True}
        self.enterContext(
            patch.object(runner, "checked_config", return_value=(opt, "mock"), create=True)
        )
        self.enterContext(patch.object(runner, "settings", return_value=opt, create=True))
        self.enterContext(patch.object(runner, "validate"))
        self.enterContext(patch.object(runner, "signature", return_value="mock"))
        self.enterContext(patch.object(runner, "runtime_guard", create=True))
        self.enterContext(patch.object(runner, "single_task", side_effect=nullcontext))
        self.enterContext(patch.object(runner, "check_control"))
        self.enterContext(patch.object(runner, "alert", create=True))
        self.enterContext(patch.object(runner, "retry_pending"))
        for attr in ("PAUSE", "PREVIEW", "SUSPEND"):
            self.enterContext(patch.object(runner, attr, self.private / attr, create=True))
        task = self.enterContext(patch.object(runner, "Round")).return_value
        task.history = None
        task.report = {"unknown": 0}
        for event in ("login", "blocked", "quota", "network", "timeout", "uncertain", "paused"):
            with self.subTest(event=event):
                task.run.side_effect = runner.Stop(event, "private message")
                self.post.reset_mock()
                with patch.object(runner.LOG, "warning"):
                    self.assertEqual(runner.execute(False), 2)
                    self.post.assert_not_called()
                    self.assertEqual(runner.execute(True), 2)
                if event == "paused":
                    self.post.assert_not_called()
                else:
                    self.post.assert_called_once()
                    self.assertNotIn(b"private message", self.post.call_args.args[0].data)
                if event in ("login", "blocked", "quota"):
                    info = json.loads(runner.SUSPEND.read_text(encoding="utf8"))
                    self.assertEqual(info["status"], event)
