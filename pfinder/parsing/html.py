"""HTML 通用工具：PageResult 构造、JSON-LD、正文抽取、链接与上下文、键值对。

PageResult（扩展与服务端直连抓取统一的数据结构）：
{
  url, final_url, status, title, html, text(可见文本), links:[{href,text,ctx}],
  jsonld:[str], meta:{name:content}, blockers:{captcha, login, js_shell, blocked, reason}
}
"""
from __future__ import annotations

import json
import re
from typing import Any

from bs4 import BeautifulSoup, Tag

from ..util import abs_url, clean_ws, one_line

_NOISE_TAGS = ["script", "style", "noscript", "svg", "template", "iframe", "canvas"]
_CHROME_TAGS = ["header", "footer", "nav", "aside"]


def soup_of(html: str) -> BeautifulSoup:
    try:
        return BeautifulSoup(html or "", "lxml")
    except Exception:
        return BeautifulSoup(html or "", "html.parser")


def html_to_text(fragment: str) -> str:
    if not fragment:
        return ""
    if "<" not in fragment:
        return clean_ws(fragment)
    s = soup_of(fragment)
    for br in s.find_all("br"):
        br.replace_with("\n")
    for blk in s.find_all(["p", "div", "li", "h1", "h2", "h3", "h4", "h5", "tr", "ul", "ol", "section"]):
        blk.insert_before("\n")
    return clean_ws(s.get_text(" "))


# ---------------------------------------------------------------- JSON-LD
def _flatten_ld(obj: Any, out: list[dict]) -> None:
    if isinstance(obj, list):
        for x in obj:
            _flatten_ld(x, out)
    elif isinstance(obj, dict):
        out.append(obj)
        if "@graph" in obj:
            _flatten_ld(obj["@graph"], out)
        for k in ("mainEntity", "itemListElement", "item"):
            if k in obj and isinstance(obj[k], (dict, list)):
                _flatten_ld(obj[k], out)


def jsonld_from_strings(strings: list[str]) -> list[dict]:
    out: list[dict] = []
    for s in strings or []:
        if not s:
            continue
        s = s.strip()
        # 有些站点在 JSON 里留了非法控制符或尾逗号
        for attempt in (s, re.sub(r"[\x00-\x1f]", " ", s), re.sub(r",\s*([}\]])", r"\1", s)):
            try:
                _flatten_ld(json.loads(attempt), out)
                break
            except Exception:
                continue
    return out


def jsonld_strings_from_soup(s: BeautifulSoup) -> list[str]:
    return [t.string or t.get_text() for t in s.find_all("script", attrs={"type": re.compile("ld\\+json", re.I)})]


def _types(o: dict) -> list[str]:
    t = o.get("@type")
    if isinstance(t, list):
        return [str(x) for x in t]
    return [str(t)] if t else []


def find_jobposting(objs: list[dict]) -> dict | None:
    for o in objs:
        if any(t.lower() == "jobposting" for t in _types(o)):
            return o
    return None


def ld_text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        return str(v.get("name") or v.get("@value") or v.get("value") or "")
    if isinstance(v, list):
        return ", ".join(ld_text(x) for x in v if x)
    return str(v)


# ---------------------------------------------------------------- meta
def meta_from_soup(s: BeautifulSoup) -> dict:
    out = {}
    for m in s.find_all("meta"):
        k = m.get("property") or m.get("name") or m.get("itemprop")
        v = m.get("content")
        if k and v and len(out) < 80:
            out[k.lower()] = v[:1000]
    return out


# ---------------------------------------------------------------- 正文抽取（readability-lite）
_BLOCKS = ["p", "li", "h1", "h2", "h3", "h4", "dd", "dt", "td", "pre", "blockquote"]


def main_text_from_soup(s: BeautifulSoup) -> str:
    s = BeautifulSoup(str(s), "lxml") if s else s  # 复制，避免破坏原树
    for t in s(_NOISE_TAGS + _CHROME_TAGS):
        t.decompose()
    for t in s.select('[role="navigation"],[role="banner"],[role="contentinfo"],[aria-hidden="true"],'
                      '.cookie,.cookies,#cookie,.cookie-banner,#onetrust-banner-sdk,.breadcrumb,.breadcrumbs'):
        t.decompose()
    scores: dict[int, float] = {}
    nodes: dict[int, Tag] = {}
    for p in s.find_all(_BLOCKS):
        t = p.get_text(" ", strip=True)
        n = len(t)
        if n < 25:
            continue
        link_len = sum(len(a.get_text(" ", strip=True)) for a in p.find_all("a"))
        sc = n * max(0.0, 1 - min(1.0, link_len / max(1, n)) * 1.2)
        par = p.parent
        if par is None:
            continue
        scores[id(par)] = scores.get(id(par), 0) + sc
        nodes[id(par)] = par
        gp = par.parent
        if gp is not None:
            scores[id(gp)] = scores.get(id(gp), 0) + sc * 0.6
            nodes[id(gp)] = gp
            ggp = gp.parent
            if ggp is not None and ggp.name not in ("body", "html", "[document]"):
                scores[id(ggp)] = scores.get(id(ggp), 0) + sc * 0.3
                nodes[id(ggp)] = ggp
    body = s.body or s
    body_text = _block_text(body)
    if not scores:
        return body_text
    best = nodes[max(scores, key=scores.get)]
    txt = _block_text(best)
    # 主块过短时退回整页文本
    if len(txt) < 400 and len(body_text) > len(txt):
        return body_text
    h1 = s.find("h1")
    if h1:
        h = h1.get_text(" ", strip=True)
        if h and h not in txt[:500]:
            txt = h + "\n" + txt
    return txt


def _block_text(el) -> str:
    if el is None:
        return ""
    el = BeautifulSoup(str(el), "lxml")
    for br in el.find_all("br"):
        br.replace_with("\n")
    for blk in el.find_all(["p", "div", "li", "h1", "h2", "h3", "h4", "h5", "tr", "dt", "dd", "section", "article"]):
        blk.insert_before("\n")
    return clean_ws(el.get_text(" "))


def visible_text_from_soup(s: BeautifulSoup) -> str:
    s = BeautifulSoup(str(s), "lxml")
    for t in s(_NOISE_TAGS):
        t.decompose()
    for t in s.select('[hidden],[aria-hidden="true"],[style*="display:none"],[style*="display: none"]'):
        t.decompose()
    return _block_text(s.body or s)


# ---------------------------------------------------------------- 链接与上下文
_CTX_TAGS = {"li", "article", "tr", "section", "dd"}
_CARDISH = re.compile(r"(card|result|item|job|vacanc|posting|listing|row|entry|teaser|offer|position)", re.I)


def _ctx_of(a: Tag, own: str) -> str:
    el = a
    best = ""
    for _ in range(6):
        el = el.parent
        if el is None or el.name in ("body", "html", "[document]"):
            break
        cls = " ".join(el.get("class") or []) + " " + (el.get("id") or "")
        txt = el.get_text(" ", strip=True)
        if len(txt) > 900:
            break
        if len(txt) >= len(own) + 15:
            best = txt
            if el.name in _CTX_TAGS or _CARDISH.search(cls):
                break
    return one_line(best, 600)


def links_from_soup(s: BeautifulSoup, base: str, limit: int = 3000) -> list[dict]:
    out = []
    for a in s.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("javascript:", "#")):
            continue
        txt = one_line(a.get_text(" ", strip=True) or a.get("aria-label") or a.get("title") or "", 300)
        out.append({"href": abs_url(base, href), "text": txt, "ctx": _ctx_of(a, txt)})
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------- 键值对
KNOWN_LABELS = {
    "location", "employer", "organisation", "organization", "institution", "department", "faculty",
    "school", "unit", "salary", "salary range", "contract", "contract type", "type of contract",
    "duration", "hours", "position", "job type", "type", "level", "reference", "reference number",
    "job id", "job number", "contact", "contact person", "starting date", "start date", "sector",
    "discipline", "place of work", "city", "country", "research field", "researcher profile",
    "posted", "date posted", "published", "closing date", "application deadline", "deadline",
    "expires", "apply by", "start reviewing process", "employment type", "work location",
    "preferred education", "funding", "supervisor", "principal investigator", "pi", "group",
    "research group", "hiring organization", "company", "offer deadline", "job location",
    "bewerbungsfrist", "sluitingsdatum", "date limite", "søknadsfrist", "ansøgningsfrist",
    "sista ansökningsdag", "application closing date", "last application date", "end date",
    "position type", "organization type", "organisation type", "job category", "research area",
}
_KV_LINE = re.compile(r"^\s*([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ /&()'\-]{1,45}?)\s*[:：]\s*(\S.{0,300})$")


def kv_pairs(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    lines = [l.strip() for l in (text or "").split("\n")]
    lines = [l for l in lines if l]
    for i, line in enumerate(lines[:3000]):
        m = _KV_LINE.match(line)
        if m:
            k = m.group(1).strip().lower()
            if len(k.split()) <= 6 and k not in out:
                out[k] = m.group(2).strip()
            continue
        k = line.lower().rstrip(":：").strip()
        if k in KNOWN_LABELS and i + 1 < len(lines):
            nxt = lines[i + 1]
            if len(nxt) <= 200 and nxt.lower().rstrip(":") not in KNOWN_LABELS and k not in out:
                out[k] = nxt
    return out


# ---------------------------------------------------------------- 拦截检测（服务端直连）
_CAPTCHA_MARKERS = [
    "just a moment...", "cf-chl", "challenge-platform", "verify you are human", "are you a robot",
    "unusual traffic", "pardon our interruption", "request unsuccessful. incapsula",
    "access denied", "g-recaptcha", "h-captcha", "cf-turnstile", "attention required! | cloudflare",
    "please complete the security check", "bot detection",
]
_JS_SHELL = ['id="root"', "id='root'", 'id="app"', "id='app'", "__next_data__", "ng-version",
             "enable javascript", "requires javascript", "javascript is disabled", "data-reactroot",
             "__nuxt", "please turn on javascript"]


def detect_blockers(html: str, text: str, status: int | None, has_jobposting: bool) -> dict:
    low = (html or "")[:200000].lower()
    tlen = len((text or "").strip())
    res = {"captcha": False, "login": False, "js_shell": False, "blocked": False, "reason": ""}
    if status in (401, 403, 429, 503, 999):
        res["blocked"] = True
        res["reason"] = f"HTTP {status}"
    if tlen < 2500 and any(m in low for m in _CAPTCHA_MARKERS):
        res["captcha"] = True
        res["reason"] = res["reason"] or "验证码/人机验证"
    if not has_jobposting and tlen < 400 and any(m in low for m in _JS_SHELL):
        res["js_shell"] = True
        res["reason"] = res["reason"] or "页面需要 JavaScript 渲染"
    return res


def page_from_html(url: str, html: str, final_url: str | None = None, status: int | None = 200) -> dict:
    s = soup_of(html)
    title = one_line(s.title.get_text(" ", strip=True) if s.title else "", 300)
    jl = jsonld_strings_from_soup(s)
    text = visible_text_from_soup(s)
    final = final_url or url
    jp = find_jobposting(jsonld_from_strings(jl))
    return {
        "url": url, "final_url": final, "status": status, "title": title, "html": html,
        "text": text, "links": links_from_soup(s, final), "jsonld": jl, "meta": meta_from_soup(s),
        "blockers": detect_blockers(html, text, status, jp is not None), "executor": "direct",
    }
