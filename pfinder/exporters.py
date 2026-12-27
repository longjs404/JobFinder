"""导出：CSV（Excel 直接打开）、Markdown 报告、ICS 截止日期日历、JSON 备份。"""
from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime

from . import classify, db, institutions
from .util import jload


def _jobs_for_export(only_visible: bool = True) -> list[dict]:
    where = "WHERE 1=1"
    if only_visible:
        where += " AND relevance IN ('core','related','edge') AND position_type IN ('postdoc','researcher','unknown')"
    rows = db.q(f"SELECT * FROM jobs {where} ORDER BY score DESC")
    pis = {}
    for r in db.q("SELECT jp.job_id, p.name, p.fit_score, jp.role FROM job_pis jp JOIN pis p ON p.id=jp.pi_id "
                  "WHERE jp.role IN ('pi','co_pi','contact')"):
        pis.setdefault(r["job_id"], []).append(r)
    for r in rows:
        r["pis"] = pis.get(r["id"], [])
    return rows


def jobs_csv(only_visible: bool = True) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["推荐分", "相关性", "职位类型", "标题", "单位", "QS档位", "国家", "截止日期", "剩余天数", "PI/联系人",
                "PI匹配分", "状态", "星标", "时长", "薪资", "链接", "投递链接", "来源", "首次发现", "备注"])
    for r in _jobs_for_export(only_visible):
        inst = institutions.get(r["institution_id"])
        dl = ""
        if r["deadline"]:
            try:
                dl = (date.fromisoformat(r["deadline"]) - date.today()).days
            except ValueError:
                dl = ""
        w.writerow([r["score"], classify.RELEVANCE_LABELS.get(r["relevance"], r["relevance"]),
                    classify.POSITION_LABELS.get(r["position_type"], r["position_type"]), r["title"], r["org_name"],
                    institutions.TIER_LABELS.get(institutions.tier(inst)), r["country"], r["deadline"], dl,
                    "; ".join(p["name"] for p in r["pis"]),
                    max([p["fit_score"] or 0 for p in r["pis"]], default=""), r["status"], "★" if r["starred"] else "",
                    r["duration"], r["salary"], r["url"], r["apply_url"], ", ".join(jload(r["sources"], []) or []),
                    datetime.fromtimestamp(r["first_seen"] or 0).strftime("%Y-%m-%d"), r["notes"]])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def pis_csv() -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["姓名", "单位", "国家", "匹配分", "h指数", "近3年论文", "Nature/Science(一作/末位/通讯)", "ERC", "帽子",
                "AI相关论文(6年)", "冰冻圈论文(6年)", "邮箱", "主页", "ORCID", "OpenAlex", "关注", "关联岗位数"])
    for p in db.q("SELECT p.*, (SELECT COUNT(*) FROM job_pis jp WHERE jp.pi_id=p.id) njobs FROM pis p "
                  "ORDER BY fit_score DESC"):
        m = jload(p["metrics"], {}) or {}
        cns = m.get("cns") or {}
        w.writerow([p["name"], p["institution"], p["country"], p["fit_score"], m.get("h_index"), m.get("works_last3"),
                    f"{cns.get('total', 0)}（{cns.get('senior', 0)}）", "是" if m.get("has_erc") else "",
                    "；".join(f"{h['label']}≈{h['cn']}" for h in m.get("hats", [])), m.get("ml_works_6y"),
                    m.get("cryo_works_6y"), p["email"], p["homepage"], p["orcid"],
                    f"https://openalex.org/{p['openalex_id']}" if p["openalex_id"] else "", "是" if p["watch"] else "",
                    p["njobs"]])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def report_md(limit: int = 60) -> bytes:
    rows = [r for r in _jobs_for_export(True) if r["relevance"] in ("core", "related")][:limit]
    out = [f"# 博后岗位报告（{date.today().isoformat()}）", "",
           f"共 {len(rows)} 个核心/相关岗位，按推荐分排序。", ""]
    for i, r in enumerate(rows, 1):
        inst = institutions.get(r["institution_id"])
        out.append(f"## {i}. {r['title']}")
        out.append(f"- 单位：{r['org_name'] or '未注明'}（{institutions.TIER_LABELS.get(institutions.tier(inst))}）· {r['country'] or ''}")
        out.append(f"- 截止：{r['deadline'] or r['deadline_text'] or '未注明'} · 推荐分 {r['score']} · "
                   f"{classify.RELEVANCE_LABELS.get(r['relevance'])}")
        if r["pis"]:
            out.append("- PI/联系人：" + "；".join(f"{p['name']}（匹配 {p['fit_score'] or '—'}）" for p in r["pis"]))
        out.append(f"- 链接：{r['url']}")
        if r["summary_zh"]:
            out.append("")
            out.append(r["summary_zh"])
        out.append("")
    return "\n".join(out).encode("utf-8")


def _ics_escape(s: str) -> str:
    return (s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def deadlines_ics(scope: str = "tracked") -> bytes:
    if scope == "tracked":
        rows = db.q("SELECT * FROM jobs WHERE deadline!='' AND (starred=1 OR status IN ('interested','applying'))")
    else:
        rows = db.q("SELECT * FROM jobs WHERE deadline!='' AND relevance IN ('core','related') "
                    "AND position_type IN ('postdoc','researcher','unknown')")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//JobFinder//CN", "CALSCALE:GREGORIAN"]
    stamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    for r in rows:
        try:
            d = date.fromisoformat(r["deadline"][:10])
        except ValueError:
            continue
        if d < date.today():
            continue
        lines += ["BEGIN:VEVENT", f"UID:pf-job-{r['id']}@jobfinder", f"DTSTAMP:{stamp}",
                  f"DTSTART;VALUE=DATE:{d.strftime('%Y%m%d')}", f"SUMMARY:{_ics_escape('截止：' + (r['title'] or '')[:80])}",
                  f"DESCRIPTION:{_ics_escape((r['org_name'] or '') + ' ' + (r['url'] or ''))}",
                  f"URL:{r['url'] or ''}", "BEGIN:VALARM", "TRIGGER:-P7D", "ACTION:DISPLAY",
                  "DESCRIPTION:岗位一周后截止", "END:VALARM", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def backup_json() -> bytes:
    data = {"exported_at": datetime.now().isoformat(), "jobs": db.q("SELECT * FROM jobs"),
            "job_sources": db.q("SELECT * FROM job_sources"), "pis": db.q("SELECT * FROM pis"),
            "job_pis": db.q("SELECT * FROM job_pis"), "watch_events": db.q("SELECT * FROM watch_events")}
    return json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
