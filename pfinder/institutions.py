"""院校/研究所表：加载、按域名/名称/正文匹配，地区与 QS 档位。

数据表 resources/institutions.csv 首次启动会复制到 data/resources/，你可以直接用 Excel 编辑后者
（QS 名次为 QS 2026 的近似值，仅用于分档与排序，请以官网为准）。
"""
from __future__ import annotations

import csv
import re
import shutil
import threading
from functools import lru_cache

from . import paths
from .util import host_matches, host_of, norm_name, reg_domain

_lock = threading.Lock()
_cache: dict | None = None

REGION_LABELS = {"europe": "欧洲", "north_america": "北美", "oceania": "大洋洲", "asia": "亚洲",
                 "middle_east": "中东", "other": "其他"}

COUNTRY_REGION = {
    **{c: "europe" for c in [
        "United Kingdom", "Germany", "Netherlands", "Switzerland", "France", "Sweden", "Norway", "Denmark",
        "Finland", "Austria", "Belgium", "Italy", "Spain", "Portugal", "Ireland", "Czechia", "Poland", "Iceland",
        "Luxembourg", "Cyprus", "Greece", "Estonia", "Slovenia", "Hungary", "Slovakia", "Croatia", "Latvia",
        "Lithuania", "Romania", "Bulgaria", "Serbia", "Malta"]},
    "United States": "north_america", "Canada": "north_america",
    "Australia": "oceania", "New Zealand": "oceania",
    **{c: "asia" for c in ["Singapore", "Hong Kong", "Japan", "South Korea", "China", "Taiwan", "India",
                           "Malaysia", "Thailand"]},
    **{c: "middle_east" for c in ["Saudi Arabia", "Israel", "United Arab Emirates", "Qatar", "Turkey"]},
}
_COUNTRY_ALIASES = {
    "usa": "United States", "u.s.": "United States", "us": "United States", "united states of america": "United States",
    "uk": "United Kingdom", "england": "United Kingdom", "scotland": "United Kingdom", "wales": "United Kingdom",
    "great britain": "United Kingdom", "deutschland": "Germany", "the netherlands": "Netherlands",
    "holland": "Netherlands", "schweiz": "Switzerland", "suisse": "Switzerland", "österreich": "Austria",
    "sverige": "Sweden", "danmark": "Denmark", "norge": "Norway", "suomi": "Finland", "czech republic": "Czechia",
    "republic of korea": "South Korea", "korea": "South Korea",
}
_US_STATES = ("Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|"
              "Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|"
              "Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|"
              "New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|"
              "South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|"
              "Wisconsin|Wyoming|, [A-Z]{2}$")
_TLD_COUNTRY = {
    ".ac.uk": "United Kingdom", ".gov.uk": "United Kingdom", ".edu.au": "Australia", ".gov.au": "Australia",
    ".ac.nz": "New Zealand", ".co.nz": "New Zealand", ".edu": "United States", ".gov": "United States",
    ".ca": "Canada", ".de": "Germany", ".nl": "Netherlands", ".ch": "Switzerland", ".fr": "France",
    ".se": "Sweden", ".no": "Norway", ".dk": "Denmark", ".fi": "Finland", ".at": "Austria", ".be": "Belgium",
    ".it": "Italy", ".es": "Spain", ".cat": "Spain", ".pt": "Portugal", ".ie": "Ireland", ".cz": "Czechia",
    ".pl": "Poland", ".is": "Iceland",
}


def _src_path():
    user = paths.USER_RES_DIR / "institutions.csv"
    if not user.exists():
        shutil.copy(paths.RES_DIR / "institutions.csv", user)
    return user


def load(force: bool = False) -> dict:
    global _cache
    with _lock:
        if _cache is not None and not force:
            return _cache
        rows = []
        with open(_src_path(), encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if not r.get("id"):
                    continue
                r["aliases"] = [a.strip() for a in (r.get("aliases") or "").split("|") if a.strip()]
                r["domains"] = [d.strip().lower() for d in (r.get("domains") or "").split("|") if d.strip()]
                try:
                    r["qs"] = int(r["qs"]) if r.get("qs") else None
                except ValueError:
                    r["qs"] = None
                r["enabled"] = str(r.get("enabled", "1")).strip() not in ("0", "false", "False", "")
                r["careers_url"] = (r.get("careers_url") or "").strip()
                rows.append(r)
        by_id = {r["id"]: r for r in rows}
        names = []
        for r in rows:
            for n in [r["name"], *r["aliases"]]:
                names.append((norm_name(n), r["id"], n))
        _cache = {"rows": rows, "by_id": by_id, "names": names}
        _compiled_text_patterns.cache_clear()
        return _cache


def save_rows(rows: list[dict]) -> None:
    fields = ["id", "name", "aliases", "domains", "country", "region", "qs", "kind", "enabled", "note", "careers_url"]
    with open(_src_path(), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({
                "id": r["id"], "name": r["name"], "aliases": "|".join(r.get("aliases") or []),
                "domains": "|".join(r.get("domains") or []), "country": r.get("country", ""),
                "region": r.get("region", ""), "qs": r.get("qs") or "", "kind": r.get("kind", "university"),
                "enabled": "1" if r.get("enabled", True) else "0", "note": r.get("note", ""),
                "careers_url": r.get("careers_url", ""),
            })
    load(force=True)


def get(inst_id: str) -> dict | None:
    return load()["by_id"].get(inst_id) if inst_id else None


def tier(inst: dict | None) -> str:
    if not inst:
        return "unknown"
    q = inst.get("qs")
    if q:
        return "qs50" if q <= 50 else "qs100" if q <= 100 else "qs200" if q <= 200 else "other"
    return "institute" if inst.get("kind") == "institute" else "discipline"


TIER_LABELS = {"qs50": "QS前50", "qs100": "QS 51-100", "qs200": "QS 101-200", "discipline": "学科强校",
               "institute": "研究所", "other": "QS200外", "unknown": "未匹配"}


def by_host(url: str) -> dict | None:
    h = host_of(url)
    best = None
    best_len = 0
    for r in load()["rows"]:
        for d in r["domains"]:
            if host_matches(url, d) and len(d) > best_len:
                best, best_len = r, len(d)
    if best:
        return best
    rd = reg_domain(h)
    for r in load()["rows"]:
        if rd in r["domains"]:
            return r
    return None


def by_name(name: str) -> dict | None:
    if not name:
        return None
    n = norm_name(re.sub(r"\(.*?\)", " ", name))
    n = re.sub(r"^the ", "", n)
    if len(n) < 2:
        return None
    best, best_sc = None, 0.0
    toks = set(n.split())
    for key, iid, _raw in load()["names"]:
        if key == n:
            return load()["by_id"][iid]
        kt = set(key.split())
        if not kt:
            continue
        # 名称包含（如 “DTU - Technical University of Denmark” 包含 “Technical University of Denmark”）
        if len(key) > 8 and (f" {key} " in f" {n} "):
            sc = 0.9 + len(key) / 1000
        else:
            inter = len(toks & kt)
            sc = inter / len(toks | kt)
        if sc > best_sc:
            best, best_sc = load()["by_id"][iid], sc
    return best if best_sc >= 0.75 else None


@lru_cache(maxsize=1)
def _compiled_text_patterns():
    pats = []
    for key, iid, raw in load()["names"]:
        if len(raw) < 4 and not raw.isupper():
            continue
        if raw.isupper() and len(raw) <= 5:  # 缩写区分大小写：MIT、UCL、ETH
            rx = re.compile(r"(?<![A-Za-z])" + re.escape(raw) + r"(?![A-Za-z])")
        else:
            rx = re.compile(r"(?<![A-Za-z])" + re.escape(raw) + r"(?![A-Za-z])", re.I)
        pats.append((rx, iid, len(raw)))
    pats.sort(key=lambda x: -x[2])
    return pats


def by_text(text: str) -> dict | None:
    t = (text or "")[:2500]
    if not t:
        return None
    hits = {}
    for rx, iid, ln in _compiled_text_patterns():
        m = rx.search(t)
        if m:
            # 越靠前、越长的名称权重越高
            sc = ln / 10 + max(0, 2500 - m.start()) / 500
            hits[iid] = max(hits.get(iid, 0), sc)
    if not hits:
        return None
    return load()["by_id"][max(hits, key=hits.get)]


def resolve(url: str, org_name: str = "", text: str = "", emails: list[str] | None = None,
            is_board: bool = False) -> dict | None:
    if not is_board:
        r = by_host(url)
        if r:
            return r
    r = by_name(org_name)
    if r:
        return r
    for e in emails or []:
        r = by_host("https://" + e.split("@")[-1])
        if r:
            return r
    return by_text(org_name + "\n" + text)


def normalize_country(s: str) -> str:
    if not s:
        return ""
    s = s.strip().strip(".")
    low = s.lower()
    if low in _COUNTRY_ALIASES:
        return _COUNTRY_ALIASES[low]
    for c in COUNTRY_REGION:
        if c.lower() == low:
            return c
    return s


def country_from_location(loc: str) -> str:
    if not loc:
        return ""
    parts = [p.strip() for p in re.split(r"[,/|·]", loc) if p.strip()]
    for p in reversed(parts):
        c = normalize_country(p)
        if c in COUNTRY_REGION:
            return c
    if re.search(_US_STATES, loc):
        return "United States"
    for c in COUNTRY_REGION:
        if re.search(r"\b" + re.escape(c) + r"\b", loc, re.I):
            return c
    return ""


def country_from_host(url: str) -> str:
    h = host_of(url)
    for suf, c in sorted(_TLD_COUNTRY.items(), key=lambda x: -len(x[0])):
        if h.endswith(suf):
            return c
    return ""


def region_of(country: str) -> str:
    return COUNTRY_REGION.get(normalize_country(country), "other") if country else ""


def sweep_list(regions: list[str], max_qs: int, include_discipline: bool, include_institutes: bool) -> list[dict]:
    out = []
    for r in load()["rows"]:
        if not r["enabled"] or r["region"] not in regions or not r["domains"]:
            continue
        if r.get("qs"):
            if r["qs"] <= max_qs:
                out.append(r)
        elif r.get("kind") == "institute":
            if include_institutes:
                out.append(r)
        elif include_discipline:
            out.append(r)
    out.sort(key=lambda r: (r.get("qs") or 999, r["name"]))
    return out
