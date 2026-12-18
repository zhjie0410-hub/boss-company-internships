"""检查结构化岗位字段，返回是否保留及首个不符合条件的原因。"""

from __future__ import annotations

import re

from .salary import parse_salary


def parse_company_size(text: str) -> int | None:
    """取公司人数区间的下限。"""
    return min((int(n) for n in re.findall(r"\d+", str(text or ""))), default=None)


def filter_api_job(item: dict, cfg_job: dict) -> tuple[bool, str]:
    """根据岗位字段和筛选配置进行匹配，严格的来源校验由调用者完成。"""
    city = str(item.get("cityName") or "")
    target = str(cfg_job.get("city_name") or "")
    if target and city and target not in city:
        return False, f"城市不符: {city}"

    name = str(item.get("jobName") or "")
    if any(word in name for word in cfg_job.get("exclude_keywords", [])):
        return False, f"标题含排除词: {name}"
    title = name.lower()
    if any(word.lower() in title for word in cfg_job.get("exclude_roles") or []):
        return False, f"非目标岗位类型: {name}"
    directions = cfg_job.get("direction_words") or []
    if directions and not any(word.lower() in title for word in directions):
        return False, f"标题非目标方向: {name}"

    minimum = cfg_job.get("company_size_min") or 0
    if minimum:
        size = str(item.get("brandScaleName") or "")
        lower_bound = parse_company_size(size)
        if lower_bound is not None and lower_bound < int(minimum):
            return False, f"公司规模不足: {size or '未知'}"
    for key, field, label in (
        ("industries_allow", "brandIndustry", "行业"),
        ("stages_allow", "brandStageName", "融资阶段"),
    ):
        allowed = cfg_job.get(key) or []
        value = str(item.get(field) or "")
        if allowed and not any(word.lower() in value.lower() for word in allowed):
            return False, f"{label}不符: {value or '未知'}"

    salary = item.get("salaryDesc") or ""
    if not parse_salary(salary).passes(cfg_job):
        return False, f"薪资不达标: {salary}"

    only_internship = cfg_job.get("only_internship")
    if only_internship is not None:
        text = " ".join(map(str, item.values()))
        intern = str(item.get("jobType")) in ("4", "1902") or any(
            word in text for word in ("实习", "在校", "大四", "大三")
        )
        if only_internship and not intern:
            return False, "非实习岗"
        if not only_internship and intern:
            return False, "实习岗"
    return True, ""
