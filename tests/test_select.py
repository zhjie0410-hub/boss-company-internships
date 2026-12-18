"""仅使用合成的公司招聘页记录。"""

import copy
import unittest

from boss_select import select_jobs


def row(
    jid="abc123~",
    company="示例科技",
    title="数据分析实习生",
    city="甲城",
    salary="250-300元/天",
    jd="SQL、Python、AB实验",
    **fields,
):
    raw = dict(
        _detail_brand=company,
        _from_page=True,
        _enrich_via="详情页",
        brandName=company,
        jobName=title,
        cityName=city,
        encryptJobId=jid,
        brandScaleName="10000人以上",
        brandIndustry="互联网",
        brandStageName="已上市",
        jobType=4,
        salaryDesc=salary,
        postDescription=jd,
    )
    raw.update(fields)
    return dict(jid=jid, company=company, title=title, salary=salary, jd=jd, raw=raw)


class SelectJobsTests(unittest.TestCase):
    def setUp(self):
        self.cfg = {
            "company": {"aliases": {"示例": ["示例科技"]}},
            "job": {
                "city_name": "",
                "city_code": "",
                "direction_words": ["数据分析", "商业分析"],
                "exclude_keywords": ["外包"],
                "exclude_roles": ["销售"],
                "scoring_exclude": ["FDE"],
                "salary_min_daily": 200,
                "salary_min_daily_tolerance": 20,
                "company_size_min": 1000,
                "only_internship": True,
            },
        }

    def select(self, *jobs):
        return select_jobs(list(jobs), self.cfg, "示例", ["数据分析"])

    def reject(self, job):
        kept, errors = self.select(job)
        self.assertFalse(kept)
        self.assertEqual(sum(errors.values()), 1)

    def test_rank_alias_and_duplicates(self):
        jobs = [row("low", jd="日常监测"), row("hi"), row("hi"), row("mid", jd="SQL")]
        original = copy.deepcopy(jobs)
        kept, errors = self.select(*jobs)
        self.assertEqual(jobs, original)
        self.assertEqual([j["jid"] for j in kept], ["hi", "mid", "low"])
        self.assertEqual(kept[0]["company"], "示例科技")
        self.assertEqual(kept[0]["city"], "甲城")
        self.assertNotIn("raw", kept[0])
        self.assertEqual(errors, {"本轮重复岗位": 1})

    def test_company_ownership(self):
        for item in (
            row(company="示例旅行"),
            row(company="示例科技子公司"),
            row(_detail_brand="示例外包"),
            row(_detail_brand=""),
            row(brandName="别家"),
        ):
            self.reject(item)
        self.assertTrue(self.select(row(company="示例科技招聘"))[0])
        self.cfg["company"].clear()
        self.reject(row())

    def test_intern_evidence(self):
        for item in (
            row(title="数据分析师", jd="在校生、实习经历优先"),
            row(title="数据分析非实习"),
            row(jobType=0),
            row(jobType="1"),
        ):
            self.reject(item)
        api_row = row(title="数据分析师", _from_page=False, _enrich_via="securityId")
        self.assertTrue(self.select(api_row)[0])

    def test_title_scope(self):
        for title in ("商业分析实习生", "外包数据分析实习", "销售数据分析实习", "fde数据分析实习"):
            self.reject(row(title=title))
        self.assertFalse(select_jobs([row()], self.cfg, "示例", [])[0])
        self.cfg["job"]["direction_words"] = ["商业分析"]
        self.reject(row())

    def test_city(self):
        self.cfg["job"].update(city_name="乙城", city_code="100000001")
        self.reject(row())
        self.reject(row(city=""))
        self.assertTrue(self.select(row(city="乙城市"))[0])

    def test_salary(self):
        for salary in (
            "",
            "面议",
            "20-30K",
            "200元/时",
            "200-?元/天",
            "150-250元/天",
            "250-200元/天",
            "180-199元/天",
        ):
            self.reject(row(salary=salary))
        self.assertTrue(self.select(row(salary="180-200元/天"))[0])

    def test_company_limits(self):
        for size in ("", "500-999人", "A轮", "10000"):
            self.reject(row(brandScaleName=size))
        self.cfg["job"].update(industries_allow=["科技"], stages_allow=["A轮"])
        self.reject(row())
        self.reject(row(brandIndustry="科技"))
        self.assertTrue(self.select(row(brandIndustry="科技", brandStageName="A轮"))[0])

    def test_unknown_or_inconsistent_fields(self):
        for item in (
            {},
            None,
            row(jid=""),
            row(jid="../other"),
            row(jd=""),
            row(encryptJobId="other"),
            row(jobName="数据运营实习"),
            row(salaryDesc="300元/天"),
        ):
            self.reject(item)

    def test_low_scores(self):
        self.reject(row(jd="重复性数据标注，纯取数，清洗，搬运"))
        self.cfg["job"]["scoring"] = {"min_score": 1000}
        self.reject(row())


if __name__ == "__main__":
    unittest.main()
