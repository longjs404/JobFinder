"""搜索结果页解析：Google / Bing / DuckDuckGo（基于你 Chrome 渲染后的 DOM）。"""
from __future__ import annotations

import base64
import re
from urllib.parse import parse_qs, unquote, urlparse

from ..util import abs_url, host_of, one_line
from .html import soup_of


def engine_of(url: str) -> str:
    h = host_of(url)
    if re.search(r"(^|\.)google\.[a-z.]+$", h):
        return "google"
    if h.endswith("bing.com"):
        return "bing"
    if h.endswith("duckduckgo.com"):
        return "duckduckgo"
    return ""


def _resolve_google(href: str) -> str:
    if href.startswith("/url?") or "google." in host_of(href) and "/url?" in href:
        qs = parse_qs(urlparse(href).query)
        for k in ("q", "url"):
            if k in qs and qs[k][0].startswith("http"):
                return qs[k][0]
    return href


def _resolve_bing(href: str) -> str:
    if "bing.com/ck/a" in href:
        qs = parse_qs(urlparse(href).query)
        u = (qs.get("u") or [""])[0]
        if u.startswith("a1"):
            b = u[2:]
            b += "=" * (-len(b) % 4)
            try:
                return base64.urlsafe_b64decode(b).decode("utf-8", "ignore")
            except Exception:
                return href
    return href


def _resolve_ddg(href: str) -> str:
    if "duckduckgo.com/l/" in href or href.startswith("//duckduckgo.com/l/"):
        qs = parse_qs(urlparse(href if href.startswith("http") else "https:" + href).query)
        if "uddg" in qs:
            return unquote(qs["uddg"][0])
    return href


_SKIP_HOSTS = re.compile(r"(^|\.)(google\.[a-z.]+|gstatic\.com|googleusercontent\.com|youtube\.com|"
                         r"bing\.com|microsoft\.com|duckduckgo\.com|wikipedia\.org)$")


def parse_serp(page: dict) -> dict:
    url = page.get("final_url") or page.get("url") or ""
    eng = engine_of(url)
    s = soup_of(page.get("html") or "")
    results: list[dict] = []
    seen = set()

    def push(href: str, title: str, snippet: str):
        if not href or not href.startswith("http"):
            return
        h = host_of(href)
        if _SKIP_HOSTS.search(h) or href in seen:
            return
        seen.add(href)
        results.append({"url": href, "title": one_line(title, 300), "snippet": one_line(snippet, 500),
                        "rank": len(results) + 1})

    if eng == "google":
        root = s.select_one("#search") or s.select_one("#rso") or s
        for h3 in root.find_all("h3"):
            a = h3.find_parent("a", href=True) or h3.find("a", href=True)
            if not a:
                continue
            href = _resolve_google(abs_url(url, a["href"]))
            title = h3.get_text(" ", strip=True)
            cont = a
            for _ in range(7):
                if cont.parent is None:
                    break
                cont = cont.parent
                if cont.get("data-hveid") or "g" in (cont.get("class") or []) or "MjjYud" in (cont.get("class") or []):
                    break
            txt = cont.get_text(" ", strip=True)
            snippet = txt.replace(title, "", 1)
            cite = cont.find("cite")
            if cite:
                snippet = snippet.replace(cite.get_text(" ", strip=True), "", 1)
            push(href, title, snippet)
        nxt = s.select_one("a#pnnext")
        next_url = abs_url(url, nxt["href"]) if nxt and nxt.get("href") else ""
    elif eng == "bing":
        for li in s.select("li.b_algo"):
            a = li.select_one("h2 a[href]")
            if not a:
                continue
            href = _resolve_bing(a["href"])
            cap = li.select_one(".b_caption p") or li.select_one(".b_lineclamp2") or li.select_one(".b_caption")
            push(href, a.get_text(" ", strip=True), cap.get_text(" ", strip=True) if cap else "")
        nxt = s.select_one("a.sb_pagN") or s.select_one('a[title="Next page"]')
        next_url = abs_url(url, nxt["href"]) if nxt and nxt.get("href") else ""
    elif eng == "duckduckgo":
        for a in s.select("a.result__a, a[data-testid=result-title-a]"):
            href = _resolve_ddg(abs_url(url, a.get("href", "")))
            box = a.find_parent(class_=re.compile("result")) or a.find_parent("article")
            sn = ""
            if box:
                el = box.select_one(".result__snippet") or box.select_one("[data-result=snippet]")
                sn = el.get_text(" ", strip=True) if el else box.get_text(" ", strip=True)
            push(href, a.get_text(" ", strip=True), sn)
        next_url = ""
    else:
        next_url = ""

    low = (page.get("html") or "")[:50000].lower()
    no_results = any(x in low for x in ("did not match any documents", "no results found for",
                                         "there are no results for", "未找到符合"))
    return {"engine": eng, "results": results, "next_url": next_url, "no_results": no_results}


def build_query_url(engine: str, query: str, time_filter: str = "", page: int = 0) -> str:
    from urllib.parse import quote_plus
    q = quote_plus(query)
    if engine == "bing":
        u = f"https://www.bing.com/search?q={q}&setlang=en"
        if page:
            u += f"&first={page * 10 + 1}"
        if time_filter:
            days = {"d": 1, "w": 7, "m": 30, "m3": 90, "m6": 180, "y": 365}.get(time_filter)
            if days in (1, 7, 30):
                u += "&filters=" + quote_plus(f'ex1:"ez{ {1: 1, 7: 2, 30: 3}[days] }"')
            elif days:
                import time as _t
                today = int(_t.time() // 86400)
                u += "&filters=" + quote_plus(f'ex1:"ez5_{today - days}_{today}"')
        return u
    if engine == "duckduckgo":
        u = f"https://html.duckduckgo.com/html/?q={q}"
        if time_filter in ("d", "w", "m", "y"):
            u += f"&df={time_filter}"
        return u
    u = f"https://www.google.com/search?q={q}&hl=en"
    if page:
        u += f"&start={page * 10}"
    if time_filter:
        u += f"&tbs=qdr:{time_filter}"
    return u
