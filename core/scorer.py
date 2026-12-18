"""给候选岗位打分并记录每项加减分的原因。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class JobCandidate:
    jid: str
    title: str
    salary_desc: str
    company: str = ""
    company_size: str = ""
    jd_text: str = ""
    skills: list[str] = field(default_factory=list)
    score: float = 0.0
    reasons: list[str] = field(default_factory=list)
    item: dict = field(default_factory=dict)


DEFAULT_RULES = {
    "skill_keywords": {
        "agent": 20,
        "python": 15,
        "ab实验": 25,
        "ab测试": 25,
        "sql": 10,
        "机器学习": 15,
        "数据挖掘": 15,
        "实验设计": 20,
        "因果推断": 20,
        "统计": 10,
    },
    "dirty_keywords": {
        "取数": -30,
        "清洗": -20,
        "搬运": -25,
        "重复性": -20,
        "数据标注": -25,
        "写sql取数": -35,
        "纯取数": -35,
    },
    "direction_keywords": [
        "数据分析",
        "商业分析",
        "数据科学",
        "数据挖掘",
        "经营分析",
        "策略分析",
        "策略",
        "统计",
        "分析",
        "数据产品",
        "bi",
    ],
    "wrong_direction_keywords": [
        "c++",
        "golang",
        "rust",
        "java",
        "嵌入式",
        "存储系统",
        "rdma",
        "分布式系统",
        "网络协议",
        "系统编程",
        "后端开发",
        "网关",
        "内核",
        "编译",
        "性能调优",
        "go语言",
        "gpu驱动",
        "驱动开发",
        "固件",
        "操作系统",
        "linux内核",
        "socket编程",
        "多线程",
    ],
    "big_company_size": ["1000-9999人", "10000人以上"],
    "big_company_names": [],
    "salary_daily_bonus_step": 50,
    "salary_daily_bonus_pts": 5,
}


def _salary_lo(desc: str) -> float:
    match = re.search(r"\d+(?:\.\d+)?", desc or "")
    return float(match.group()) if match else 0.0


def score_candidate(cand: JobCandidate, rules: dict | None = None) -> JobCandidate:
    weights = {**DEFAULT_RULES, **(rules or {})}
    title = (cand.title or "").lower()
    text = (cand.jd_text or "").lower() + " " + title
    skills = " ".join(str(s).lower() for s in cand.skills or [])
    score = 0.0
    reasons = []
    for word, points in weights["skill_keywords"].items():
        if word.lower() in skills or word.lower() in text:
            score += points
            reasons.append(f"+{points}(技能:{word})")
    for word, points in weights["dirty_keywords"].items():
        if word.lower() in text:
            score += points
            reasons.append(f"{points}(脏活:{word})")

    # 数据岗也可能列出多种编程语言。标题明确时只做有限度的扣分。
    hits = [word for word in weights["wrong_direction_keywords"] or [] if word.lower() in text]
    if hits and any(word.lower() in title for word in weights["direction_keywords"] or []):
        penalty = min(10 * len(hits), 30)
        score -= penalty
        reasons.append(f"-{penalty}(标题属数据方向;JD含:{'/'.join(hits[:3])})")
    elif len(hits) >= 2:
        cand.score = -999.0
        cand.reasons = reasons + [f"🚫 方向不符(命中:{'/'.join(hits[:4])})"]
        return cand
    elif hits:
        score -= 40
        reasons.append(f"-40(疑似非分析方向:{hits[0]})")

    if any(size in (cand.company_size or "") for size in weights["big_company_size"]):
        score += 30
        reasons.append("+30(规模大厂)")
    elif any(name in cand.company for name in weights["big_company_names"]):
        score += 30
        reasons.append(f"+30(大厂:{cand.company[:15]})")

    # 排序用固定基准 200 元，独立于筛选时配置的最低日薪。
    low = _salary_lo(cand.salary_desc)
    steps = int(max(0, low - 200) // weights["salary_daily_bonus_step"])
    bonus = steps * weights["salary_daily_bonus_pts"]
    if bonus:
        score += bonus
        reasons.append(f"+{bonus}(薪资:{low:.0f}/天)")

    cand.score = round(score, 1)
    cand.reasons = reasons
    return cand


def rank_candidates(cands: list[JobCandidate], rules: dict | None = None) -> list[JobCandidate]:
    """按得分降序原地排序，得分相同的优先选择薪资下限较高的岗位。"""
    for cand in cands:
        score_candidate(cand, rules)
    cands.sort(key=lambda cand: (-cand.score, -_salary_lo(cand.salary_desc)))
    return cands
