"""生成可离线打开的单次运行报告。仅显示约定的统计、岗位和结果字段。"""

from __future__ import annotations

import os
import re
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile


_CSS = """
*{box-sizing:border-box}
:root{--ink:#172e34;--sub:#51666c;--rule:#dae5e4;--accent:#006c63}
body{margin:0;background:#f3f7f6;color:var(--ink);font:15px/1.6 system-ui,"Microsoft YaHei",sans-serif;
  font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
main{max-width:1120px;margin:auto;padding:34px 24px 56px}
header,.band,.head{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}
header{margin-bottom:24px;font-weight:650}
header strong{color:var(--accent);margin-right:10px;letter-spacing:.02em}
small,.meta,footer,.why{color:var(--sub);font-size:13px;font-weight:400}
.summary{background:white;border:1px solid var(--rule);border-top:4px solid var(--accent);
  padding:22px 26px;border-radius:12px}
h1,h2,p,dl,dd{margin:0}
h1{font-size:24px;line-height:1.35}
.flag{font-size:13px;background:#ebf0f2;color:#3f525c;font-weight:650;
  padding:4px 10px;border-radius:6px;display:inline-block}
.ok{background:#dbf4ec;color:#005e4d}
.warn{background:#fff1ce;color:#834600}
.bad{background:#ffe7de;color:#a23413}
.message{padding-top:10px;white-space:pre-line}
dl{display:grid;grid-template-columns:repeat(3,1fr);border-top:1px solid var(--rule);margin:18px 0 12px;padding-top:15px}
dt{font-size:14px;color:var(--sub)}
dd{font-weight:675;font-size:31px;line-height:1.4}
dd small{font-size:18px}
dl>div:first-child dd{color:var(--accent)}
.pending{color:#974e00}
.head{margin:28px 0 11px}
h2{font-size:19px}
table{border-spacing:0;background:#fff;width:100%;border:1px solid var(--rule);
  border-radius:10px;overflow:hidden;text-align:left;table-layout:fixed}
th,td{padding:13px 15px;vertical-align:top}
th{font-size:13px;color:var(--sub);background:#eaf1ef;font-weight:550}
td{border-top:1px solid var(--rule)}
tr:first-child td{border-top:0}
.num{text-align:right}
td:first-child{font-weight:620}
.jobs th:nth-child(1){width:36%}
.jobs th:nth-child(2){width:11%}
.jobs th:nth-child(3){width:16%}
.companies th:first-child{width:20%}
.companies .num{width:11%}
.why{font-size:14px;white-space:pre-line}
a{color:var(--accent);text-decoration:underline;text-decoration-color:#9bc8c1;text-underline-offset:4px}
a:hover,a:focus{color:#00443b;text-decoration-color:currentColor}
.empty{border:1px dashed #b8cac7;border-radius:10px;color:var(--sub);padding:22px;text-align:center}
footer{margin-top:22px}
@media(max-width:760px){
  main{padding:18px 14px 32px}.summary{padding:16px}h1{font-size:20px}dt,small,.meta{font-size:12px}
  dd{font-size:25px}dd small{font-size:15px}
  table,tbody,td{display:block}thead{display:none}
  tr{display:grid;gap:8px;padding:14px;border-top:1px solid var(--rule)}
  tr:first-child,td{border:0}td{padding:0}
  .jobs tr{grid-template-columns:1fr auto}
  .jobs td:first-child,.why{grid-column:1/-1}
  .jobs td.num{text-align:left}
  .jobs td.num::before{content:"评分 ";font-size:13px;color:var(--sub)}
  .companies tr{grid-template-columns:repeat(4,1fr)}
  .companies td:first-child{grid-column:1/-1}
  .companies .num{text-align:left;width:auto}
  .companies td.num::before{display:block;content:attr(data-label);font-size:12px;color:var(--sub)}
}
@media print{body{background:white}main{padding:0}tr,.summary{break-inside:avoid}h2{break-after:avoid}}
"""


def _text(value) -> str:
    return escape(str(value).strip(), quote=True) if value is not None else ""


def _flag(value) -> str:
    label = _text(value) or "待检查"
    tone = ""
    if label in {"已投递", "投递成功", "已发送", "已确认", "已发起沟通", "完成"}:
        tone = "ok"
    elif label in {"失败", "出错", "投递失败"}:
        tone = "bad"
    elif any(word in label for word in ("核实", "不确定", "暂停", "未知", "验证")):
        tone = "warn"
    return f'<span class="flag {tone}">{label}</span>'


def _job(job: dict) -> str:
    title = _text(job.get("title")) or "未命名岗位"
    jid = str(job.get("jid") or "")
    if re.fullmatch(r"[A-Za-z0-9_~-]+", jid):
        title = (
            f'<a href="https://www.zhipin.com/job_detail/{jid}.html" '
            f'target="_blank" rel="noopener noreferrer">{title}</a>'
        )
    meta = " · ".join(_text(job.get(k)) for k in ("company", "city", "salary") if job.get(k))
    return (
        f'<tr><td>{title}<div class="meta">{meta}</div></td>'
        f'<td class="num">{_text(job.get("score")) or "—"}</td>'
        f'<td>{_flag(job.get("status"))}</td>'
        f'<td class="why">{_text(job.get("reason")) or "—"}</td></tr>'
    )


_METRICS = (("pages", "页数"), ("cards", "岗位数"), ("matched", "命中"), ("qualified", "合格"))


def _company(row: dict) -> str:
    cells = "".join(
        f'<td class="num" data-label="{label}">{_text(row.get(key, 0))}</td>'
        for key, label in _METRICS
    )
    return (
        f'<tr><td>{_text(row.get("company"))}</td>{cells}'
        f'<td class="why">{_text(row.get("note")) or "—"}</td></tr>'
    )


def _html(report: dict) -> str:
    jobs = report.get("jobs") or []
    companies = report.get("companies") or []
    job_table = '<p class="empty">本轮暂无岗位明细。可查看下方各公司的筛选结果。</p>'
    company_table = '<p class="empty">本轮尚未产生公司扫描记录。</p>'
    if jobs:
        job_table = (
            '<table class="jobs" aria-label="岗位明细"><thead><tr><th>岗位与公司</th>'
            '<th class="num">评分</th><th>处理结果</th><th>原因与反馈</th></tr></thead>'
            "<tbody>" + "".join(_job(job) for job in jobs) + "</tbody></table>"
        )
    if companies:
        headings = "".join(f'<th class="num">{label}</th>' for _, label in _METRICS)
        company_table = (
            f'<table class="companies" aria-label="公司筛选"><thead><tr><th>目标公司</th>{headings}'
            "<th>说明</th></tr></thead><tbody>"
            + "".join(_company(c) for c in companies)
            + "</tbody></table>"
        )
    mode = {"preview": "仅预览 · 不发起沟通", "scheduled": "定时投递 · 允许真实沟通"}.get(
        report.get("mode"), "运行模式待确认"
    )
    unknown = report.get("unknown", 0)
    caution = "pending" if unknown else ""
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>BOSS 直聘 · 公司定向投递记录</title><style>{_CSS}</style></head>
<body><main>
<header><div><strong>BOSS 直聘</strong>公司定向投递记录</div>
<small>全国实习 · {_text(report.get("target_count", len(companies)))} 家公司 · {_text(report.get("direction_count", "—"))} 个方向</small></header>
<section class="summary">
<div class="band"><h1>{mode}</h1>{_flag(report.get('status'))}</div>
<p class="message">{_text(report.get('message'))}</p>
<dl><div><dt>本轮确认成功</dt><dd>{_text(report.get('sent', 0))}</dd></div>
<div><dt>本轮待核实</dt><dd class="{caution}">{_text(unknown)}</dd></div>
<div><dt>今日已投</dt><dd>{_text(report.get('today', 0))} <small>/ {_text(report.get('limit', 40))}</small></dd></div></dl>
<div class="band meta"><span>开始于 {_text(report.get('started'))}</span>
<span>更新于 {_text(report.get('updated'))}</span></div></section>
<div class="head"><h2>岗位明细</h2><small>共 {len(jobs)} 条</small></div>{job_table}
<div class="head"><h2>公司筛选</h2><small>已记录 {len(companies)} 家</small></div>{company_table}
<footer>每 3 小时最多 {_text(report.get("per_run", 5))} 个岗位，每天最多 {_text(report.get("limit", 40))} 个。此页为本地快照，刷新页面可查看最新写入的记录。</footer>
</main></body></html>"""


def write_report(path: Path, report: dict) -> None:
    """在同一目录完成写入后再替换，避免查看时读到半份报告。"""
    path = Path(path)
    content = _html(report)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = NamedTemporaryFile(
        dir=path.parent,
        prefix=".boss-report-",
        suffix=".tmp",
        mode="w",
        encoding="utf-8",
        delete=False,
    )
    temp = Path(tmp.name)
    try:
        with tmp:
            tmp.write(content)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
