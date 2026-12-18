"""模拟同步 Playwright 的定位器。所有用例仅使用内存对象。"""

import unittest
from unittest.mock import Mock

import boss_detail as detail


JOB = {
    "jid": "Abc_123-z",
    "title": "数据分析实习生",
    "company": "示例科技",
    "city": "示例市",
    "bid": "exampleCompany001",
    "salary": "250-300元/天",
}
LINK = "https://www.zhipin.com/gongsi/exampleCompany001.html"


def fake_page():
    page = Mock(url="https://www.zhipin.com/job_detail/Abc_123-z.html?from=brand")
    head, buttons, cta, btn = Mock(), Mock(), Mock(), Mock()
    head.count.return_value = 1
    head.inner_text.return_value = "数据分析实习生\n示例市\n立即沟通"
    page.fields = {
        "body": Mock(),
        detail._HEADER: head,
        detail._COMPANY: Mock(),
        detail._DIALOG: Mock(),
        detail._AUTH: Mock(),
        detail._CAPTCHA: Mock(),
    }
    page.locator.side_effect = page.fields.__getitem__
    page.fields["body"].inner_text.return_value = "示例市 数据分析实习生 示例科技 消息 简历"
    page.fields[detail._COMPANY].evaluate_all.return_value = [("", LINK), ("示例科技", LINK)]
    page.fields[detail._AUTH].count.return_value = 1
    page.fields[detail._CAPTCHA].count.return_value = 0
    page.dialog = page.fields[detail._DIALOG]
    page.dialog.count.return_value = 0
    page.dialog.all_inner_texts.return_value = []
    page.dialog.all.return_value = []
    page.heading = Mock()
    page.heading.all_inner_texts.return_value = [JOB["title"]]
    page.city = Mock()
    page.city.all_inner_texts.return_value = [JOB["city"]]
    page.salary = Mock()
    page.salary.all_inner_texts.return_value = ["250-300元/天"]
    page.chat = Mock()
    page.chat.all_inner_texts.return_value = ["立即沟通"]
    head.locator.side_effect = {
        detail._BUTTON: buttons,
        detail._TITLE: page.heading,
        detail._CITY: page.city,
        detail._CHAT: page.chat,
        detail._SALARY: page.salary,
    }.__getitem__
    buttons.all_inner_texts.return_value = ["感兴趣", "立即沟通"]
    page.chat.filter.return_value = cta
    cta.count.return_value = 1
    cta.is_enabled.return_value = True
    cta.element_handles.return_value = [btn]
    btn.inner_text.return_value = "立即沟通"
    btn.get_attribute.return_value = None
    btn.is_enabled.return_value = btn.is_visible.return_value = True
    page.btn, page.buttons, page.cta = btn, buttons, cta
    return page


class DetailTests(unittest.TestCase):
    def rejected(self, page, status="mismatch", job=JOB):
        self.assertEqual(detail.click_and_confirm(page, job).status, status)
        page.btn.click.assert_not_called()

    def test_read_only(self):
        page = fake_page()
        self.assertEqual(detail.inspect_detail(page, JOB).status, "ready")
        page.btn.click.assert_not_called()
        page.url = "https://www.zhipin.com/"
        self.assertEqual(detail.check_session(page).status, "ready")

    def test_session(self):
        for body, status in [
            ("扫码登录", "login"),
            ("您今日的开聊次数已用完", "quota"),
            ("操作过于频繁", "blocked"),
            ("安全验证", "blocked"),
        ]:
            with self.subTest(body=body):
                page = fake_page()
                page.fields["body"].inner_text.return_value = body
                self.rejected(page, status)
        page = fake_page()
        page.fields[detail._CAPTCHA].count.return_value = 1
        self.rejected(page, "blocked")
        page = fake_page()
        page.fields[detail._AUTH].count.return_value = 0
        self.rejected(page, "login")
        page = fake_page()
        page.fields["body"].inner_text.side_effect = TimeoutError()
        self.rejected(page, "blocked")

    def test_strict_identity(self):
        for change in [
            {"jid": "Abc_123"},
            {"jid": ""},
            {"title": "数据分析"},
            {"company": "示例"},
            {"company": ""},
            {"city": "其他市"},
            {"city": ""},
            {"bid": "exampleCompany002"},
            {"bid": ""},
            {"salary": ""},
        ]:
            with self.subTest(change=change):
                self.rejected(fake_page(), job=JOB | change)
        page = fake_page()
        page.url = "https://www.zhipin.com.invalid/job_detail/Abc_123-z.html"
        self.rejected(page, "blocked")
        page = fake_page()
        page.fields[detail._COMPANY].evaluate_all.return_value = [("另一家公司", LINK)]
        self.rejected(page)  # 目标公司仍在 body 出现
        page = fake_page()
        page.city.all_inner_texts.return_value = []
        self.rejected(page)
        self.assertEqual(detail.inspect_detail(page, JOB | {"city": ""}).status, "ready")

    def test_company_id_and_destination(self):
        for url in (LINK.replace("001", "002"), LINK.replace("com/", "com.invalid/")):
            page = fake_page()
            page.fields[detail._COMPANY].evaluate_all.return_value = [(JOB["company"], url)]
            self.rejected(page)
        page = fake_page()
        page.btn.get_attribute.side_effect = lambda name: (
            "https://example.invalid" if name == "href" else None
        )
        self.rejected(page)

    def test_job_id_suffix(self):
        page = fake_page()
        page.url = "https://www.zhipin.com/job_detail/ABC_12~~.html"
        self.assertEqual(detail.inspect_detail(page, JOB | {"jid": "ABC_12~~"}).status, "ready")
        self.rejected(page, job=JOB | {"jid": "ABC_12"})

    def test_salary(self):
        page = fake_page()
        job = JOB | {"salary": "250-300元/天"}
        self.assertEqual(detail.inspect_detail(page, job).status, "ready")
        page.salary.all_inner_texts.return_value = ["100-120元/天"]
        self.rejected(page, job=job)
        page.salary.all_inner_texts.return_value = []
        self.rejected(page, job=job)

    def test_non_intern(self):
        page = fake_page()
        page.heading.all_inner_texts.return_value = ["数据分析"]
        page.fields[detail._HEADER].inner_text.return_value = "数据分析 示例市 本科"
        self.rejected(page, job=JOB | {"title": "数据分析"})

    def test_existing_contact(self):
        for label in ("继续沟通", "已沟通", "已投递"):
            page = fake_page()
            page.chat.all_inner_texts.return_value = [label]
            page.buttons.all_inner_texts.return_value = [label]
            self.rejected(page, "already")
        page = fake_page()
        page.fields[detail._HEADER].inner_text.return_value = "数据分析实习生 示例市 已投递"
        self.rejected(page, "mismatch")  # 历史提示与主按钮矛盾

    def test_preclick_guards(self):
        page = fake_page()
        page.buttons.all_inner_texts.return_value = ["沟通"]
        self.rejected(page)
        page = fake_page()
        page.dialog.count.return_value = 1
        self.rejected(page)
        page = fake_page()
        page.cta.count.return_value = 2
        self.rejected(page)
        page = fake_page()
        page.btn.inner_text.return_value = "继续沟通"
        self.rejected(page)

    def test_explicit_ack(self):
        for message in (
            "打招呼成功！留在此页 继续沟通",
            "已向BOSS发送了打招呼消息",
            "已向负责人打招呼",
        ):
            page = fake_page()
            page.dialog.all_inner_texts.side_effect = [[], [message]]
            self.assertEqual(detail.click_and_confirm(page, JOB).status, "sent")
            page.btn.click.assert_called_once()

    def test_popup_requires_both_buttons_and_new_primary_state(self):
        for changed, groups, expected in [
            (True, [["留在此页", "继续沟通"]], "sent"),
            (False, [["留在此页", "继续沟通"]], "uncertain"),
            (True, [["留在此页"], ["继续沟通"]], "uncertain"),
            (True, [], "uncertain"),
        ]:
            page = fake_page()
            dialogs = []
            for labels in groups:
                dialog = Mock()
                dialog.locator.return_value.all_inner_texts.return_value = labels
                dialogs.append(dialog)
            page.dialog.all_inner_texts.return_value = [" ".join(labels) for labels in groups]
            page.dialog.all.return_value = dialogs
            if changed:

                def followup(**kw):
                    page.chat.all_inner_texts.return_value = ["继续沟通"]

                page.btn.click.side_effect = followup
            self.assertEqual(detail.click_and_confirm(page, JOB).status, expected)
            page.btn.click.assert_called_once()

    def test_never_retry_on_ambiguous_outcome(self):
        for receipt in ("", "留在此页 继续沟通", "发送失败", "是否打招呼成功？"):
            with self.subTest(receipt=receipt):
                page = fake_page()
                page.dialog.all_inner_texts.return_value = [receipt]
                self.assertEqual(detail.click_and_confirm(page, JOB).status, "uncertain")
                page.btn.click.assert_called_once()
        page = fake_page()
        page.btn.click.side_effect = TimeoutError()
        self.assertEqual(detail.click_and_confirm(page, JOB).status, "uncertain")
        page.btn.click.assert_called_once()

    def test_job_switch_after_click(self):
        page = fake_page()
        page.btn.click.side_effect = lambda **kw: setattr(
            page, "url", page.url.replace("Abc", "xyz")
        )
        page.dialog.all_inner_texts.return_value = ["打招呼成功"]
        self.assertEqual(detail.click_and_confirm(page, JOB).status, "uncertain")
        page.btn.click.assert_called_once()


if __name__ == "__main__":
    unittest.main()
