"""只读配置中指定的公司招聘页与职位详情。此模块不会点击沟通按钮。"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
import re
from urllib.parse import urlencode, urlsplit

from boss_detail import check_session, inspect_detail
from boss_select import _allowed_brands, _brand, select_jobs


ORIGIN = "https://www.zhipin.com"
BRAND_ID = r"[A-Za-z0-9_~-]{12,80}"
JOB_ID = r"[A-Za-z0-9_~-]{6,100}"
JOB_PATH = re.compile(rf"/job_detail/({JOB_ID})\.html")
BRAND_PATH = re.compile(rf"/gongsi/job/(?:c[0-9]+/)?(?:[0-9]+/)?{BRAND_ID}\.html")


class Stop(Exception):
    def __init__(self, status, reason):
        self.status = status
        super().__init__(reason)


def config(opt: dict) -> dict:
    """将定向配置转换为匹配模块所需的格式。"""
    return {
        "company": {"aliases": opt.get("aliases", {})},
        "job": {
            "city_code": "",
            "city_name": "",
            "only_internship": True,
            "apply_mianshi": False,
            "keywords": opt["keywords"],
            "direction_words": opt["keywords"],
            "salary_min_daily": opt["salary_min_daily"],
            "salary_min_daily_tolerance": opt["salary_tolerance"],
            "company_size_min": opt["company_size_min"],
            "exclude_roles": opt.get("exclude_roles", []),
            "exclude_keywords": opt.get("exclude_keywords", []),
            "scoring_exclude": opt.get("scoring_exclude", []),
            "industries_allow": opt.get("industries_allow", []),
            "stages_allow": opt.get("stages_allow", []),
            "scoring": opt.get("scoring", {}),
        },
    }


def build_brand_page_url(
    brand_id: str,
    filters_qs: str = "",
    page_no: int = 1,
    city_code: str = "",
    position_code: str = "",
) -> str:
    if not isinstance(brand_id, str) or not re.fullmatch(BRAND_ID, brand_id):
        raise ValueError("公司编号无效")
    if filters_qs and not re.fullmatch(r"experience=[0-9]+", filters_qs):
        raise ValueError("工作经验参数无效")
    if type(page_no) is not int or page_no < 1:
        raise ValueError("页码无效")
    parts = [ORIGIN, "gongsi", "job"]
    if city_code:
        if not re.fullmatch(r"c?[0-9]+", str(city_code)):
            raise ValueError("城市编号无效")
        parts.append("c" + str(city_code).removeprefix("c"))
    if position_code:
        if not re.fullmatch(r"[0-9]+", str(position_code)):
            raise ValueError("职位编号无效")
        parts.append(str(position_code))
    parts.append(brand_id + ".html")
    params = {"experience": filters_qs.split("=")[1]} if filters_qs else {}
    return "/".join(parts) + "?" + urlencode({**params, "page": page_no})


def detail_url(jid: str) -> str:
    if not isinstance(jid, str) or not re.fullmatch(JOB_ID, jid):
        raise ValueError("岗位编号无效")
    return f"{ORIGIN}/job_detail/{jid}.html"


def _official(url: str) -> bool:
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.netloc == "www.zhipin.com"


def decision_or_stop(decision):
    if decision.status in ("login", "blocked", "quota"):
        raise Stop(decision.status, decision.reason)
    return decision


def visit(page, url, check):
    check()
    path = urlsplit(url).path
    if not _official(url) or not (BRAND_PATH.fullmatch(path) or JOB_PATH.fullmatch(path)):
        raise Stop("blocked", "访问目标不属于允许的公司或岗位页面")
    response = page.goto(url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(3500)
    check()
    if not _official(page.url):
        raise Stop("blocked", "目标页面跳转至非预期站点")
    if response and response.status in (403, 429):
        raise Stop("blocked", "网站限制访问，停止本轮")
    session = check_session(page)
    if session.status != "ready":
        raise Stop(session.status, session.reason)
    if response and response.status >= 400:
        raise ValueError(f"页面请求失败 {response.status}")


LIST_JS = r"""() => {
    const visible = el => el.getClientRects().length > 0;
    const cards = [...document.querySelectorAll(
        "ul.position-job-list li.job-card-box a.job-name[href*='/job_detail/']"
    )].filter(a => visible(a) && a.origin === location.origin);
    const pages = [...document.querySelectorAll('.options-pages a,.page a,.pagination a')].filter(visible);
    return {
        company: document.querySelector('h1')?.innerText.trim() || '',
        list: cards.map(a => [a.pathname, a.innerText.trim()]),
        current: pages.find(a => a.classList.contains('selected'))?.innerText || '',
        more: pages.length > 0 && !pages.at(-1).classList.contains('disabled')
    };
}"""

DETAIL_JS = r"""() => {
    const visible = el => el.getClientRects().length > 0;
    const q = s => [...document.querySelectorAll(s)].find(visible)?.innerText.trim() || '';
    const root = '.job-primary.detail-box ';
    const links = [...document.querySelectorAll(".sider-company .company-info a[href*='/gongsi/']")]
        .filter(a => visible(a) && a.origin === location.origin && a.innerText.trim());
    const b = links[0];
    return {
        company: b?.innerText.trim() || '', path: b?.pathname || '',
        title: q(root + 'h1'), salary: q(root + '.salary'), city: q(root + '.text-city'),
        jd: q('.job-detail .job-sec-text'), employer: q('.sider-company'),
        tags: [...document.querySelectorAll('.job-detail .job-keyword-list li')].map(el => el.innerText.trim())
    };
}"""


def load_detail(page, jid, bid, title):
    """详情必须属于同一家公司、同一个职位，只有卡片明确省略的标题才允许前缀匹配。"""
    expected = f"/job_detail/{jid}.html"
    if (
        not re.fullmatch(BRAND_ID, bid)
        or not re.fullmatch(JOB_ID, jid)
        or not _official(page.url)
        or urlsplit(page.url).path != expected
    ):
        return None
    info = page.evaluate(DETAIL_JS)
    if (
        info["path"] != f"/gongsi/{bid}.html"
        or not info["company"]
        or not info["title"]
        or not info["city"]
    ):
        return None
    title = title.strip()
    if title != info["title"]:
        prefix = title.rstrip("… .")
        if not title.endswith(("…", "...")) or not prefix or not info["title"].startswith(prefix):
            return None
    employer = info["employer"]
    size = re.search(r"\d+-\d+人|\d+人以上", employer)
    stage = re.search(r"D轮及以上|[ABC]轮|已上市|不需要融资|未融资|天使轮|战略投资", employer)
    industry = next(
        (
            line.strip()
            for line in reversed(employer.splitlines())
            if line.strip() and "查看全部" not in line
        ),
        "",
    )
    raw = {
        "_from_page": True,
        "_detail_brand": info["company"],
        "brandName": info["company"],
        "encryptBrandId": bid,
        "encryptJobId": jid,
        "cityName": info["city"],
        "jobName": info["title"],
        "jobType": 4 if "实习" in info["title"] else None,
        "salaryDesc": info["salary"],
        "brandScaleName": size.group(0) if size else "",
        "brandStageName": stage.group(0) if stage else "",
        "brandIndustry": industry,
        "postDescription": info["jd"],
    }
    return {
        "jid": jid,
        "title": info["title"],
        "company": info["company"],
        "salary": info["salary"],
        "area": info["city"],
        "jd": info["jd"],
        "skills": info["tags"],
        "raw": raw,
    }


def company_scan(page, target, opt, cfg, check, cache, known, stat, observe):
    """只信任配置中明确指定的公司编号。cache 参数保留给调度器，禁止从缓存推断目标。"""
    bid = opt.get("brand_ids", {}).get(target)
    if (
        target not in opt["companies"]
        or not isinstance(bid, str)
        or not re.fullmatch(BRAND_ID, bid)
    ):
        stat["note"] = "未指定有效的公司编号，已跳过"
        return []
    allowed = _allowed_brands(cfg, target)
    titles = {}
    for p in range(1, opt["pages"] + 1):
        visit(page, build_brand_page_url(bid, "experience=108", p), check)
        if not _official(page.url) or urlsplit(page.url).path != f"/gongsi/job/{bid}.html":
            stat["note"] = "公司招聘页地址不匹配，已跳过"
            return []
        data = page.evaluate(LIST_JS)
        if _brand(data["company"]) not in allowed:
            stat["note"] = "公司招聘页名称不匹配，已跳过"
            return []
        if data["current"] and data["current"].strip() != str(p):
            stat["note"] = "分页与预期不同，停止翻页"
            break
        previous = len(titles)
        for path, title in data["list"]:
            match = JOB_PATH.fullmatch(path)
            if match and title:
                titles.setdefault(match.group(1), title)
        stat.update(pages=p, cards=len(titles))
        if not data["more"] or len(titles) == previous:
            break

    fresh = []
    counts = Counter()
    for jid, title in titles.items():
        if any(k and k.casefold() in title.casefold() for k in opt["keywords"]):
            stat["matched"] += 1
            if known(jid):
                counts["已有记录"] += 1
            else:
                fresh.append((jid, title))

    # 分时轮换，避免同一批未通过筛选的职位一直占用详情名额。
    limit = opt["details_per_company"]
    if len(fresh) > limit:
        local = datetime.now()
        index = ((local.toordinal() * 8 + local.hour // 3) * limit) % len(fresh)
        fresh = fresh[index:] + fresh[:index]
        counts["留待后续"] += len(fresh) - limit

    results = []
    for jid, title in fresh[:limit]:
        visit(page, detail_url(jid), check)
        row = load_detail(page, jid, bid, title)
        if not row:
            counts["未核实职位或企业编号"] += 1
            continue
        jobs, rejected = select_jobs([row], cfg, target, opt["keywords"])
        counts.update(rejected)
        if not jobs:
            continue
        job = jobs[0]
        decision = decision_or_stop(inspect_detail(page, job))
        if decision.status != "ready":
            counts[decision.reason] += 1
            observe(job, decision.status, decision.reason)
            continue
        job.update(bid=bid, target=target)
        results.append(job)

    stat["verified"] = stat["pages"] > 0
    stat["qualified"] = len(results)
    msg = [stat["note"]] if stat["note"] else []
    if not titles:
        msg.append("未读到实习卡片")
    elif not stat["matched"]:
        msg.append("标题未命中指定方向")
    msg.extend(f"{key} {value}" for key, value in counts.items())
    stat["note"] = "、".join(msg) or "筛选完成"
    return results
