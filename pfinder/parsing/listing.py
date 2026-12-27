"""列表页解析：从任意招聘列表页里找出“岗位链接”。

通用算法（不依赖易变的 CSS 类名）：
1. 每个链接按 URL 形态 + 链接文字 + 上下文打分；
2. 统计高分链接的 URL“形状”（数字→N），占多数的形状就是该站岗位链接模式，再加分；
3. 去重、取标题、找下一页。
另有 LinkedIn / Madgex（Nature Careers、AGU、THE）适配器补充单位与地点。
"""
from __future__ import annotations

import re
from collections import Counter
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from ..util import abs_url, canonical_url, host_of, one_line, reg_domain
from .html import soup_of

JOB_WORDS = re.compile(
    r"(post[\s\-]?doc|postdoctoral|fellow|researcher|scientist|research associate|ph\.?\s?d|doctoral|"
    r"professor|lecturer|position|vacanc|engineer|technician|student|assistant|wissenschaftlich|mitarbeiter|"
    r"doktorand|stelle|vacature|onderzoeker|forsker|forskare|chercheur|hydrolog|modell?er|analyst|"
    r"specialist|officer|manager|internship)", re.I)
STRONG_JOB = re.compile(r"(post[\s\-]?doc|postdoctoral|research fellow|research associate|ph\.?\s?d (?:position|student|candidate)|"
                        r"doctoral (?:researcher|candidate)|assistant professor|associate professor|lecturer|"
                        r"research scientist|wissenschaftliche|doktorand)", re.I)
NAV_TEXT = {
    "jobs", "vacancies", "careers", "next", "previous", "prev", "more", "read more", "view all", "apply",
    "apply now", "details", "job details", "learn more", "see more", "show more", "back", "home", "login",
    "log in", "sign in", "register", "search", "menu", "close", "share", "save", "print", "view job",
    "more info", "more information", "continue reading", "see all jobs", "all jobs", "job search",
    "create alert", "job alert", "rss", "skip to job results", "skip to main content",
}
BAD_URL = re.compile(
    r"(/login|/logon|/signin|/sign-in|/register|/signup|/account|cookie|privacy|/terms|sitemap|"
    r"/contact|/about|/faq|/help|newsletter|/alert|jobalert|newalert|/rss|/feed|/share|facebook\.com|"
    r"twitter\.com|//x\.com/|instagram|youtube|mailto:|tel:|whatsapp|wechat|weibo|/tag/|/category/|"
    r"/news/|/events?/|\.(?:jpg|jpeg|png|gif|svg|css|js|zip)(?:$|\?)|/employers?/|/recruiters?/|"
    r"/advertise|/pricing|/cv-?upload|/profilecv|/your-jobs|/saved|#[^/]*$)", re.I)
JOB_URL = re.compile(
    r"(/jobs?/\d+|/jobs?/view/|/job-?offers?/|/vacanc|/positions?/|/postings?/|/openings?/|"
    r"/careers?/(?:job|position|vacanc|details)|/jobpost/|job-\d+|jobid=|job_id=|/details/\d+|/stellen|"
    r"/vacatures?/|/emplois?/|/requisition|/jobdetail|/job-detail|/req/|/what:job/|/stellenangebot|"
    r"/en/jobs/\d+|/job/[^/]+-\d+|/jobs/[a-z0-9\-]{12,}/?$)", re.I)
ATS_HOST = re.compile(
    r"(myworkdayjobs\.com|interfolio\.com|taleo\.net|peopleadmin\.com|varbi\.com|jobbnorge\.no|"
    r"umantis\.com|successfactors\.(?:com|eu)|icims\.com|ultipro\.com|lever\.co|greenhouse\.io|"
    r"recruitee\.com|workable\.com|softgarden\.io|rexx-systems\.com|emply\.(?:com|net)|oraclecloud\.com|"
    r"smartrecruiters\.com|jobs\.ac\.uk|academicpositions\.com|euraxess|^careers?\.|^jobs?\.|"
    r"^recruiting\.|^karriere\.|^stellen\.|^vacatures\.|^werkenbij\.)", re.I)
NEXT_TEXT = {"next", "next page", "›", "»", ">", "next ›", "next »", "volgende", "weiter", "nächste",
             "suivant", "siguiente", "下一页", "next>", "older"}


def _shape(url: str) -> str:
    p = urlparse(url)
    path = re.sub(r"\d+", "N", p.path.rstrip("/"))
    segs = path.split("/")
    # 最后一段是长 slug 或“字母+数字”文件名时归一化（如 utdallas26102.php -> X.php）
    if segs:
        last = re.sub(r"[A-Za-z_\-]*N[A-Za-z0-9_\-]*", "X", segs[-1])
        if len(segs[-1]) > 20 and "X" not in last:
            last = "SLUG"
        segs[-1] = last
    q = "?" + "&".join(sorted(parse_qs(p.query).keys())) if p.query else ""
    return (p.hostname or "") + "/".join(segs[:5]) + q


def _title_from(text: str, ctx: str) -> str:
    t = (text or "").strip()
    if len(t) < 8 or t.lower() in NAV_TEXT:
        first = (ctx or "").strip().split("  ")[0]
        return one_line(first, 200)
    return one_line(t, 220)


def _score(link: dict, page_url: str) -> float:
    href, text = link["href"], (link.get("text") or "").strip()
    tl = text.lower()
    s = 0.0
    if JOB_URL.search(href):
        s += 2
    if ATS_HOST.search(host_of(href)):
        s += 1
    if JOB_WORDS.search(text):
        s += 3
        if STRONG_JOB.search(text) and len(text) >= 20:
            s += 1
    elif JOB_WORDS.search(link.get("ctx") or ""):
        s += 0.5
    if 15 <= len(text) <= 220:
        s += 1
    if len(text) < 8:
        s -= 2
    if tl in NAV_TEXT:
        s -= 3
    if BAD_URL.search(href):
        s -= 4
    if canonical_url(href) == canonical_url(page_url):
        s -= 5
    return s


def find_next(links: list[dict], page_url: str, html: str = "") -> str:
    if html:
        s = soup_of(html)
        a = s.select_one('a[rel~="next"][href], link[rel~="next"][href]')
        if a and a.get("href"):
            return abs_url(page_url, a["href"])
        a = s.select_one('a[aria-label*="Next" i][href], a[aria-label*="next" i][href]')
        if a and a.get("href") and not a["href"].startswith("#"):
            return abs_url(page_url, a["href"])
    for l in links:
        if (l.get("text") or "").strip().lower() in NEXT_TEXT and l["href"].startswith("http"):
            if canonical_url(l["href"]) != canonical_url(page_url):
                return l["href"]
    return ""


def page_param_url(url: str, page_no: int, param: str = "page") -> str:
    p = urlparse(url)
    q = parse_qs(p.query)
    q[param] = [str(page_no)]
    return urlunparse(p._replace(query=urlencode({k: v[0] for k, v in q.items()})))


def harvest_generic(page: dict) -> list[dict]:
    url = page.get("final_url") or page.get("url")
    links = [l for l in (page.get("links") or []) if l.get("href", "").startswith("http")]
    scored = []
    for l in links:
        sc = _score(l, url)
        scored.append((sc, l))
    shapes = Counter(_shape(l["href"]) for sc, l in scored if sc >= 2.5)
    dominant = {sh for sh, n in shapes.items() if n >= 3}
    best: dict[str, dict] = {}
    for sc, l in scored:
        in_dom = _shape(l["href"]) in dominant
        if in_dom:
            sc += 2
        if sc < 5 and not (in_dom and sc >= 3):
            continue
        cu = canonical_url(l["href"])
        title = _title_from(l.get("text", ""), l.get("ctx", ""))
        cand = {"url": l["href"], "canon": cu, "title": title, "snippet": one_line(l.get("ctx", ""), 500),
                "score": sc}
        old = best.get(cu)
        if not old or (len(title) > len(old["title"]) and title.lower() not in NAV_TEXT) or sc > old["score"]:
            if old and len(old["title"]) > len(title):
                cand["title"] = old["title"]
            best[cu] = cand
    out = sorted(best.values(), key=lambda c: -c["score"])
    return out[:120]


# ---------------------------------------------------------------- 适配器
def harvest_linkedin(page: dict) -> list[dict]:
    s = soup_of(page.get("html") or "")
    out = []
    seen = set()
    cards = s.select(".base-search-card, .job-search-card, li[data-occludable-job-id], "
                     ".job-card-container, .jobs-search-results__list-item, [data-job-id]")
    for c in cards:
        a = c.select_one("a[href*='/jobs/view/']") or c.find("a", href=re.compile(r"/jobs/view/"))
        if not a:
            continue
        href = abs_url("https://www.linkedin.com", a["href"])
        cu = canonical_url(href)
        if cu in seen:
            continue
        seen.add(cu)
        t_el = (c.select_one(".base-search-card__title") or c.select_one(".job-card-list__title") or
                c.select_one("strong") or a)
        title = one_line(t_el.get_text(" ", strip=True), 220)
        # 去掉 “Title with verification” 之类重复
        title = re.sub(r"\s+with verification$", "", title)
        half = len(title) // 2
        if half > 10 and title[:half].strip() == title[half:].strip():
            title = title[:half].strip()
        comp = (c.select_one(".base-search-card__subtitle") or c.select_one(".job-card-container__company-name")
                or c.select_one(".artdeco-entity-lockup__subtitle"))
        loc = (c.select_one(".job-search-card__location") or c.select_one(".job-card-container__metadata-item")
               or c.select_one(".artdeco-entity-lockup__caption"))
        out.append({"url": href, "canon": cu, "title": title,
                    "org": one_line(comp.get_text(" ", strip=True), 160) if comp else "",
                    "location": one_line(loc.get_text(" ", strip=True), 160) if loc else "",
                    "snippet": one_line(c.get_text(" ", strip=True), 400), "score": 9})
    if not out:  # 兜底：链接模式
        for l in page.get("links") or []:
            if "/jobs/view/" in l.get("href", ""):
                cu = canonical_url(l["href"])
                if cu not in seen and len(l.get("text", "")) > 8:
                    seen.add(cu)
                    out.append({"url": l["href"], "canon": cu, "title": one_line(l["text"], 220),
                                "snippet": one_line(l.get("ctx", ""), 400), "score": 6})
    return out


def is_madgex(page: dict) -> bool:
    h = (page.get("html") or "")[:300000]
    return "madgex" in h.lower() or "lister__item" in h


def harvest_madgex(page: dict) -> list[dict]:
    s = soup_of(page.get("html") or "")
    url = page.get("final_url") or page.get("url")
    out = []
    for li in s.select("li.lister__item, .lister__item"):
        a = li.select_one("h3 a[href], .lister__header a[href]") or li.find("a", href=re.compile(r"/job/\d+"))
        if not a:
            continue
        href = abs_url(url, a["href"])
        rec = li.select_one(".lister__meta-item--recruiter")
        loc = li.select_one(".lister__meta-item--location")
        sal = li.select_one(".lister__meta-item--salary")
        desc = li.select_one(".lister__description")
        out.append({"url": href, "canon": canonical_url(href), "title": one_line(a.get_text(" ", strip=True), 220),
                    "org": one_line(rec.get_text(" ", strip=True), 160) if rec else "",
                    "location": one_line(loc.get_text(" ", strip=True), 160) if loc else "",
                    "salary": one_line(sal.get_text(" ", strip=True), 100) if sal else "",
                    "snippet": one_line(desc.get_text(" ", strip=True) if desc else li.get_text(" ", strip=True), 400),
                    "score": 9})
    return out


def harvest(page: dict) -> dict:
    """返回 {candidates, next_url, adapter}"""
    url = page.get("final_url") or page.get("url") or ""
    h = host_of(url)
    adapter = "generic"
    if h.endswith("linkedin.com"):
        cands = harvest_linkedin(page)
        adapter = "linkedin"
    elif is_madgex(page):
        cands = harvest_madgex(page) or harvest_generic(page)
        adapter = "madgex"
    else:
        cands = harvest_generic(page)
    nxt = find_next(page.get("links") or [], url, page.get("html") or "")
    # 下一页必须同站
    if nxt and reg_domain(host_of(nxt)) != reg_domain(h):
        nxt = ""
    return {"candidates": cands, "next_url": nxt, "adapter": adapter}
