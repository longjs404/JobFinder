"""岗位详情页抽取：JSON-LD JobPosting 优先 → Madgex 数据层 → 键值对 → 正文规则。"""
from __future__ import annotations

import json
import re

from .. import classify
from ..util import canonical_url, clean_title, host_of, one_line
from . import dates
from .html import (find_jobposting, html_to_text, jsonld_from_strings, kv_pairs, ld_text,
                   main_text_from_soup, soup_of)
from .listing import harvest
from .people import extract_people

_CLOSED = re.compile(
    r"(no longer accepting applications|this (?:vacancy|position|job|posting) (?:has|is) (?:now )?(?:been )?"
    r"(?:closed|filled|expired)|position has been filled|applications? (?:are|is) (?:now )?closed|"
    r"this job (?:has )?expired|job (?:is )?no longer available|vacancy (?:is )?closed|"
    r"the application period has ended|diese stelle ist (?:bereits )?besetzt|deze vacature is gesloten|"
    r"stellenangebot (?:ist )?abgelaufen)", re.I)
_DEPT = re.compile(
    r"\b((?:Department|Dept\.|Faculty|School|Institute|Division|Centre|Center|Laboratory|Chair|Section|"
    r"Research Unit|Research Group|Group)\s+(?:of|for)\s+[A-Z][\w&,'’\- ]{3,80}?)(?=[.,;:\n(]| at | in the | and the |$)")
_APPLY_TXT = re.compile(r"^(apply|apply now|apply online|apply here|submit application|bewerben|solliciteer|"
                        r"apply for this job|apply on (?:employer|company) (?:website|site))", re.I)
_LANG_WORDS = {
    "de": r"\b(und|der|die|das|wir|sie|mit|für|eine|werden|ist)\b",
    "nl": r"\b(en|het|een|van|wij|voor|zijn|met|onderzoek|je)\b",
    "fr": r"\b(et|les|des|une|pour|dans|nous|vous|est|avec)\b",
    "en": r"\b(and|the|of|to|we|you|with|for|is|are)\b",
}

COUNTRY_CODES = {
    "US": "United States", "GB": "United Kingdom", "UK": "United Kingdom", "DE": "Germany", "NL": "Netherlands",
    "CH": "Switzerland", "FR": "France", "SE": "Sweden", "NO": "Norway", "DK": "Denmark", "FI": "Finland",
    "AT": "Austria", "BE": "Belgium", "IT": "Italy", "ES": "Spain", "PT": "Portugal", "IE": "Ireland",
    "CA": "Canada", "AU": "Australia", "NZ": "New Zealand", "CZ": "Czechia", "PL": "Poland", "IS": "Iceland",
    "LU": "Luxembourg", "SG": "Singapore", "HK": "Hong Kong", "JP": "Japan", "KR": "South Korea",
    "CN": "China", "SA": "Saudi Arabia", "IL": "Israel", "AE": "United Arab Emirates", "MA": "Morocco",
    "CY": "Cyprus", "GR": "Greece", "EE": "Estonia", "SI": "Slovenia", "HU": "Hungary", "IN": "India",
}


def _madgex_layer(html: str) -> dict:
    m = re.search(r"ClientGoogleTagManagerDataLayer\s*=\s*(\[.*?\]);", html or "", re.S)
    if not m:
        return {}
    try:
        arr = json.loads(m.group(1))
        out = {}
        for d in arr:
            if isinstance(d, dict):
                out.update(d)
        return out
    except Exception:
        return {}


def _lang(text: str) -> str:
    sample = (text or "")[:4000].lower()
    counts = {k: len(re.findall(v, sample)) for k, v in _LANG_WORDS.items()}
    best = max(counts, key=counts.get)
    return best if counts[best] >= 5 else ""


def _country_from_ld(addr) -> str:
    if isinstance(addr, list):
        addr = addr[0] if addr else {}
    if isinstance(addr, dict):
        c = addr.get("addressCountry")
        c = ld_text(c) if not isinstance(c, str) else c
        c = (c or "").strip()
        if len(c) == 2:
            return COUNTRY_CODES.get(c.upper(), c.upper())
        return c
    return ""


def _location_from_ld(jl) -> tuple[str, str]:
    if isinstance(jl, list):
        jl = jl[0] if jl else {}
    if not isinstance(jl, dict):
        return "", ""
    addr = jl.get("address") or {}
    if isinstance(addr, list):
        addr = addr[0] if addr else {}
    if isinstance(addr, str):
        return addr, ""
    parts = [ld_text(addr.get(k)) for k in ("addressLocality", "addressRegion")]
    country = _country_from_ld(addr)
    loc = ", ".join(p for p in parts + [country] if p)
    return loc, country


def extract_job(page: dict, hint: dict | None = None) -> dict:
    hint = hint or {}
    url = page.get("final_url") or page.get("url") or ""
    html = page.get("html") or ""
    text = page.get("text") or ""
    objs = jsonld_from_strings(page.get("jsonld") or [])
    jp = find_jobposting(objs) or {}
    mg = _madgex_layer(html)
    meta = page.get("meta") or {}
    s = soup_of(html) if html else None

    # ---- 标题
    h1 = ""
    if s is not None:
        h = s.find("h1")
        h1 = one_line(h.get_text(" ", strip=True), 300) if h else ""
    title = (ld_text(jp.get("title")) or meta.get("og:title") or h1 or hint.get("title")
             or page.get("title") or "")
    title = clean_title(re.sub(r"\s*[|–\-]\s*[^|–\-]{2,40}$", "", title) if " | " in title else title)
    # 标题像编号（如 Jobs:Job-02107）或过短时，用列表页标题
    if (len(title) < 6 or re.fullmatch(r"[\w:\-#./]+", title) and re.search(r"\d", title)) and hint.get("title"):
        title = clean_title(hint["title"])

    # ---- 正文
    ld_desc = html_to_text(ld_text(jp.get("description"))) if jp.get("description") else ""
    main = main_text_from_soup(s) if s is not None and html else ""
    if len(ld_desc) >= 400:
        desc = ld_desc
    elif len(main) >= 300:
        desc = main
    else:
        desc = text or main or ld_desc
    full = text if len(text) > len(desc) else desc
    if ld_desc and ld_desc[:200] not in full:
        full = full + "\n" + ld_desc
    kv = kv_pairs(text or desc)

    # ---- 单位/地点
    org = (ld_text(jp.get("hiringOrganization")) or mg.get("recruiter") or
           dates.find_labeled(kv, ["employer", "organisation", "organization", "institution", "company",
                                   "hiring organization"], exact=True) or hint.get("org") or
           ("" if hint.get("is_board") else meta.get("og:site_name")) or "")
    org = one_line(org, 200)
    loc, country = _location_from_ld(jp.get("jobLocation"))
    if not loc:
        loc = mg.get("LocationDescription") or dates.find_labeled(
            kv, ["location", "place of work", "work location", "job location", "city"], exact=True) or hint.get("location", "")
    loc = one_line(loc, 200)

    # ---- 日期
    host = host_of(url)
    prefer_us = host.endswith(".edu") or country == "United States" or "united states" in loc.lower()
    deadline = {"date": "", "text": "", "kind": ""}
    if jp.get("validThrough"):
        d = dates.parse_date(ld_text(jp.get("validThrough")))
        if d:
            deadline = {"date": d.isoformat(), "text": "validThrough", "kind": "deadline"}
    if not deadline["date"]:
        deadline = dates.extract_deadline(full, kv, prefer_us)
    posted = ""
    if jp.get("datePosted"):
        posted = dates.to_iso(dates.parse_date(ld_text(jp.get("datePosted"))))
    if not posted:
        posted = dates.extract_labeled_date(kv, dates.POSTED_LABELS, prefer_us) or hint.get("posted", "")

    # ---- 投递链接
    apply_url = mg.get("ApplicationURL") or ""
    if not apply_url:
        for l in page.get("links") or []:
            if _APPLY_TXT.match((l.get("text") or "").strip()) and l.get("href", "").startswith("http"):
                if canonical_url(l["href"]) != canonical_url(url):
                    apply_url = l["href"]
                    break

    # ---- 部门
    dept = dates.find_labeled(kv, ["department", "faculty", "school", "unit", "research group", "group",
                                   "institute"], exact=True)
    if not dept:
        m = _DEPT.search(desc[:5000])
        dept = m.group(1).strip() if m else ""
    dept = one_line(dept, 160)

    hints = [mg.get("Job Type", ""), kv.get("position type", ""), kv.get("job type", ""),
             ld_text(jp.get("employmentType")), ld_text(jp.get("occupationalCategory"))]
    position = classify.position_type(title, desc, hints)
    topic = classify.topic_analysis(title, desc)
    prof = classify.profile_match(title, desc)
    people = extract_people(full, org, page.get("links"))

    is_closed = False
    for m in _CLOSED.finditer(full[:20000]):
        if not full[m.end():m.end() + 3].strip().startswith("?"):  # “Job no longer available? Let us know!” 不算
            is_closed = True
            break

    # ---- 页面类型
    page_kind = "detail" if jp else ""
    listing_cands = []
    if not page_kind:
        hv = harvest(page)
        listing_cands = hv["candidates"]
        strong = [c for c in listing_cands if c.get("score", 0) >= 6]
        looks_post = (position["type"] in ("postdoc", "researcher", "phd", "faculty", "staff")
                      and len(desc) > 700)
        if looks_post and len(strong) < 6:
            page_kind = "detail"
        elif len(strong) >= 3:
            page_kind = "listing"
        elif looks_post or (position["type"] != "unknown" and len(desc) > 400):
            page_kind = "detail"
        else:
            page_kind = "other"

    return {
        "url": url, "canon": canonical_url(url), "title": title, "org_name": org, "location": loc,
        "country_name": country, "department": dept, "description": desc[:60000],
        "full_text_len": len(full), "deadline": deadline["date"], "deadline_text": deadline["text"],
        "deadline_kind": deadline["kind"], "posted_date": posted,
        "start_date": dates.extract_start(full, kv), "duration": dates.extract_duration(full, kv),
        "salary": hint.get("salary") or dates.extract_salary(full, kv), "apply_url": apply_url,
        "language": _lang(desc), "is_closed": is_closed, "page_kind": page_kind,
        "position": position, "topic": topic, "profile": prof, "people": people,
        "has_jsonld": bool(jp), "listing_candidates": listing_cands if page_kind == "listing" else [],
        "kv": dict(list(kv.items())[:40]),
    }
