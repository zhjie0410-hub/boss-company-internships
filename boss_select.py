"""公司招聘页候选二次校验。直接读取本轮采集结果，不依赖历史 JSON。"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter

from core.filter import filter_api_job
from core.salary import parse_salary
from core.scorer import JobCandidate, rank_candidates


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _brand(value) -> str:
    name = unicodedata.normalize("NFKC", _text(value))
    return name.removesuffix("招聘").strip().casefold()


def _allowed_brands(cfg: dict, company: str) -> set[str]:
    if not _brand(company):
        return set()
    names = (cfg.get("company", {}).get("aliases") or {}).get(company, [])
    if not isinstance(names, list):
        raise ValueError("公司别名必须填写为列表")
    return {_brand(name) for name in [company, *names]} - {""}


def _intern(raw: dict, title: str) -> bool:
    # 页面推断的 jobType 不能单独作为证据，必须从标题核实实习性质。
    kind = "" if raw.get("jobType") is None else str(raw["jobType"])
    if kind and kind not in ("4", "1902"):
        return False
    if re.search(r"非实习|不招实习|不接受实习|实习勿扰|实习生勿|非在校|社招|正式岗", title):
        return False
    by_title = bool(re.search(r"实习|(?<![a-z])intern(?:ship)?(?![a-z])", title, re.I))
    return by_title or (
        bool(kind) and not raw.get("_from_page") and raw.get("_enrich_via") != "详情页"
    )


def _salary_known(salary: str, job_cfg: dict) -> bool:
    # 先校验单位和区间，防止乱码、时薪误过。
    if not re.fullmatch(r"\d+(?:\.\d+)?(?:[-~至]\d+(?:\.\d+)?)?(?:元/天|[kK])", salary):
        return False
    info = parse_salary(salary)
    if info.is_daily:
        return 0 < info.min_daily <= info.max_daily
    return not job_cfg.get("salary_min_daily") and 0 < info.min_k <= info.max_k


def _validate(row: dict, job_cfg: dict, allowed: set[str], keywords: tuple[str, ...]):
    raw = row.get("raw")
    if not isinstance(raw, dict):
        return None, "缺少详情来源"
    jid = _text(row.get("jid"))
    if not re.fullmatch(r"[a-zA-Z0-9_~-]+={0,2}", jid) or jid != raw.get("encryptJobId"):
        return None, "岗位 ID 缺失或不符"

    # 公司页会穿插相似职位，页面级 encryptBrandId 可能被统一赋给所有卡片。
    # 因此要求从该岗位详情自身读到品牌，按完整名称或显式别名判断。
    brand = _text(raw.get("_detail_brand"))
    if not all(
        _brand(name) in allowed for name in (brand, raw.get("brandName"), row.get("company"))
    ):
        return None, "详情公司缺失或不符"
    title = _text(row.get("title"))
    if not title or title != _text(raw.get("jobName")):
        return None, "岗位标题缺失或不符"
    lowered = title.casefold()
    if not any(kw in lowered for kw in keywords):
        return None, "标题未命中关键词"
    if not _intern(raw, title):
        return None, "未确认实习岗位"
    for key in ("exclude_keywords", "exclude_roles", "scoring_exclude"):
        if any(
            _text(term) and term.strip().casefold() in lowered for term in job_cfg.get(key) or []
        ):
            return None, "标题命中排除词"

    city = _text(raw.get("cityName"))
    target = _text(job_cfg.get("city_name"))
    if target and city not in {target, target + "市"}:
        return None, "城市缺失或不符"
    if not target and str(job_cfg.get("city_code") or "") not in ("", "100010000"):
        return None, "指定城市代码但缺少城市名称"
    salary = _text(raw.get("salaryDesc"))
    if salary != _text(row.get("salary")) or not _salary_known(salary, job_cfg):
        return None, "薪资缺失、不符或计薪单位不明"
    size = _text(raw.get("brandScaleName"))
    if job_cfg.get("company_size_min") and not re.fullmatch(r"\d+(?:-\d+人|人以上)", size):
        return None, "公司规模不明"

    ok, reason = filter_api_job(raw, job_cfg)
    if not ok:
        return None, reason.partition(":")[0]
    jd = _text(row.get("jd")) or _text(raw.get("postDescription"))
    if not jd:
        return None, "职位描述为空"
    result = {
        "jid": jid,
        "title": title,
        "company": brand,
        "city": city,
        "salary": salary,
        "company_size": size,
        "jd": jd,
        "area": _text(row.get("area")),
        "industry": _text(raw.get("brandIndustry")),
        "stage": _text(raw.get("brandStageName")),
        "skills": [s for s in row.get("skills") or [] if isinstance(s, str)],
    }
    return (
        JobCandidate(
            jid=jid,
            title=title,
            company=brand,
            salary_desc=salary,
            company_size=size,
            jd_text=jd,
            skills=result["skills"],
            item=result,
        ),
        "",
    )


def select_jobs(
    jobs: list[dict], cfg: dict, company: str, keywords: list[str]
) -> tuple[list[dict], dict[str, int]]:
    """只返回本公司可复核的候选，按配置评分，并汇总排除原因。"""
    if not isinstance(keywords, list):
        raise ValueError("岗位关键词必须填写为列表")
    words = tuple(_text(k).casefold() for k in keywords if _text(k))
    allowed = _allowed_brands(cfg, company)
    job_cfg = {**cfg["job"], "only_internship": True}
    scoring = job_cfg.get("scoring") or {}
    rules = dict(scoring.get("rules") or {})
    if job_cfg.get("direction_words"):
        rules.setdefault("direction_keywords", job_cfg["direction_words"])
    minimum = float(scoring.get("min_score") or 0)
    if not math.isfinite(minimum):
        raise ValueError("岗位最低分必须是有限数字")

    rejected = Counter()
    unique = {}
    for row in jobs:
        candidate, reason = _validate(row if isinstance(row, dict) else {}, job_cfg, allowed, words)
        if candidate is None:
            rejected[reason] += 1
        elif candidate.jid in unique:
            rejected["本轮重复岗位"] += 1
        else:
            unique[candidate.jid] = candidate

    selected = []
    for candidate in rank_candidates(list(unique.values()), rules):
        if not math.isfinite(candidate.score) or candidate.score <= 0 or candidate.score < minimum:
            rejected["评分过低"] += 1
            continue
        selected.append({**candidate.item, "score": candidate.score, "reasons": candidate.reasons})
    return selected, dict(rejected)
