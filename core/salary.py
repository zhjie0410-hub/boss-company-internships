"""解析日薪（元/天）和月薪（K），检查薪资区间。"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class SalaryInfo:
    mianshi: bool = False
    is_daily: bool = False
    min_k: float = 0.0
    max_k: float = 0.0
    min_daily: float = 0.0
    max_daily: float = 0.0

    def passes(self, cfg_job: dict) -> bool:
        if self.mianshi:
            return bool(cfg_job.get("apply_mianshi"))
        if self.is_daily:
            # 只有区间下限可使用容差，区间上限仍须达到日薪门槛。
            minimum = cfg_job.get("salary_min_daily") or 0
            if not minimum:
                return True
            tolerance = float(cfg_job.get("salary_min_daily_tolerance") or 0)
            return self.max_daily >= minimum and self.min_daily >= minimum - tolerance
        low = cfg_job.get("salary_min_k") or 0
        high = cfg_job.get("salary_max_k") or 0
        return (not low or self.max_k >= low) and (not high or self.min_k <= high)


def parse_salary(desc: str | None) -> SalaryInfo:
    """调用方先校验单位。单个数值表示上下限相同。"""
    text = (desc or "").strip()
    numbers = re.findall(r"\d+(?:\.\d+)?", text)
    if not numbers or "面议" in text or "面谈" in text:
        return SalaryInfo(mianshi=True)
    low = float(numbers[0])
    high = float(numbers[1]) if len(numbers) > 1 else low
    if "元/天" in text:
        return SalaryInfo(is_daily=True, min_daily=low, max_daily=high)
    return SalaryInfo(min_k=low, max_k=high)
