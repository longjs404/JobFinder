"""OpenAlex 公开 API：作者消歧、论文/指标、Nature/Science 一作/通讯、基金（含 ERC 推断）。

接口字段已于 2026-11 实测（authors / works / awards 三个实体）。
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date

from .. import config, institutions
from ..netclient import get_json
from ..util import norm_name

BASE = "https://api.openalex.org"

CNS = {"S137773608": "Nature", "S3880285": "Science"}
TOP_VENUES = {
    "S48977010": "Nature Geoscience", "S183584863": "Nature Climate Change", "S4387286383": "Nature Water",
    "S4210188283": "Nature Sustainability", "S4210178125": "Nature Reviews Earth & Environment",
    "S64187185": "Nature Communications", "S2737427234": "Science Advances", "S125754415": "PNAS",
    "S4210191196": "One Earth",
}
FIELD_TOP = {
    "S204847658": "Water Resources Research", "S93121129": "HESS", "S36624081": "GRL",
    "S55737203": "Journal of Hydrology", "S169796457": "The Cryosphere", "S141808269": "Remote Sensing of Environment",
}
_AUTHOR_SELECT = ("id,display_name,display_name_alternatives,orcid,works_count,cited_by_count,summary_stats,"
                  "last_known_institutions,affiliations,topics,counts_by_year")
_WORK_SELECT = ("id,doi,display_name,publication_year,publication_date,primary_location,authorships,"
                "corresponding_author_ids,cited_by_count,awards,type")
_SKIP_TYPES = {"dataset", "paratext", "peer-review", "supplementary-materials", "erratum", "other", "grant",
               "standard", "retraction"}
_SKIP_TITLE = re.compile(r"^(supplement|reply|response to|comment on|correction|erratum|author correction|"
                         r"referee|review of|data for|dataset)", re.I)

HYDRO_TOPIC = re.compile(r"(hydrolog|water|flood|drought|soil moisture|precipitation|rainfall|river|watershed|"
                         r"catchment|groundwater|evapotranspir|snow|glacier|cryospher|permafrost|frozen|irrigation|"
                         r"land surface|remote sensing|climate change impact)", re.I)
ATMOS_TOPIC = re.compile(r"(atmospher|meteorolog|cyclone|aerosol|cloud|ozone|lightning|convect|boundary layer|"
                         r"weather|air pollution|air quality|tropospher|stratospher|monsoon dynamics|"
                         r"climate variability and models)", re.I)
EARTH_FIELDS = {"Earth and Planetary Sciences", "Environmental Science", "Agricultural and Biological Sciences",
                "Engineering", "Computer Science"}


def _params(extra: dict) -> dict:
    p = dict(extra)
    mail = config.get("enrich.openalex_mailto", "")
    key = config.get("enrich.openalex_api_key", "")
    if mail:
        p["mailto"] = mail
    if key:
        p["api_key"] = key
    return p


def _get(path: str, params: dict, ttl: float = 7 * 86400):
    return get_json(f"{BASE}/{path}", _params(params), ttl_s=ttl)


def short(oid: str) -> str:
    return (oid or "").rstrip("/").split("/")[-1]


# ---------------------------------------------------------------- 消歧
def _name_match(query: str, cand: str, alts: list[str]) -> float:
    q = norm_name(query).replace("-", " ").split()
    best = 0.0
    for c in [cand, *(alts or [])[:30]]:
        ct = norm_name(c).replace("-", " ").split()
        if not q or not ct:
            continue
        # 姓氏：查询最后一个词出现在候选末尾（兼容 van den Broeke）
        if q[-1] != ct[-1]:
            continue
        given_q = [t for t in q[:-1] if t not in ("van", "von", "der", "den", "de", "di", "da", "le", "ter")]
        given_c = [t for t in ct[:-1] if t not in ("van", "von", "der", "den", "de", "di", "da", "le", "ter")]
        if not given_q:
            s = 0.55
        elif not given_c:
            s = 0.5
        elif given_q[0] == given_c[0]:
            s = 1.0
        elif given_q[0][0] == given_c[0][0] and (len(given_q[0]) == 1 or len(given_c[0]) == 1):
            s = 0.75
        else:
            s = 0.0
        best = max(best, s)
    return best


def _inst_ids_of(cand: dict) -> tuple[set[str], set[str]]:
    recent, older = set(), set()
    this_year = date.today().year
    for i in cand.get("last_known_institutions") or []:
        r = institutions.by_name(i.get("display_name", ""))
        if r:
            recent.add(r["id"])
    for a in cand.get("affiliations") or []:
        r = institutions.by_name((a.get("institution") or {}).get("display_name", ""))
        if not r:
            continue
        yrs = a.get("years") or []
        (recent if yrs and max(yrs) >= this_year - 3 else older).add(r["id"])
    return recent, older


def _topic_share(cand: dict) -> tuple[float, float]:
    tops = (cand.get("topics") or [])[:12]
    tot = sum(t.get("count", 0) for t in tops) or 1
    hyd = sum(t.get("count", 0) for t in tops if HYDRO_TOPIC.search(t.get("display_name", "")))
    atm = sum(t.get("count", 0) for t in tops if ATMOS_TOPIC.search(t.get("display_name", ""))
              and not HYDRO_TOPIC.search(t.get("display_name", "")))
    earth = sum(t.get("count", 0) for t in tops if (t.get("field") or {}).get("display_name") in EARTH_FIELDS)
    return (hyd + 0.3 * earth) / tot, atm / tot


def search_candidates(name: str, inst_id: str = "") -> list[dict]:
    q = re.sub(r"\b(prof|dr|professor)\.?\s+", "", name, flags=re.I).strip()
    data = _get("authors", {"search": q, "per-page": 15, "select": _AUTHOR_SELECT})
    out = []
    for c in (data or {}).get("results", []):
        ns = _name_match(q, c.get("display_name", ""), c.get("display_name_alternatives") or [])
        if ns <= 0:
            continue
        recent, older = _inst_ids_of(c)
        hyd, atm = _topic_share(c)
        if inst_id:
            inst_s = 1.0 if inst_id in recent else 0.6 if inst_id in older else 0.0
        else:
            inst_s = 0.4
        wc = c.get("works_count", 0) or 0
        vol = 1.0 if wc >= 20 else 0.5 if wc >= 5 else 0.1
        score = 45 * ns + 30 * inst_s + 15 * min(1.0, hyd * 1.4) + 10 * vol
        out.append({
            "openalex_id": short(c["id"]), "display_name": c.get("display_name"), "orcid": c.get("orcid") or "",
            "works_count": wc, "cited_by_count": c.get("cited_by_count", 0),
            "h_index": (c.get("summary_stats") or {}).get("h_index"),
            "institutions": [i.get("display_name") for i in (c.get("last_known_institutions") or [])][:4],
            "topics": [t.get("display_name") for t in (c.get("topics") or [])[:4]],
            "score": round(score, 1), "name_score": ns, "inst_score": inst_s, "hydro_share": round(hyd, 2),
            "_raw": c,
        })
    out.sort(key=lambda x: -x["score"])
    return out


def choose(cands: list[dict], has_inst: bool) -> tuple[dict | None, str]:
    if not cands:
        return None, "not_found"
    best = cands[0]
    second = cands[1] if len(cands) > 1 else None
    need = 65 if has_inst else 72
    if best["score"] < need:
        return None, "ambiguous"
    if not second or best["score"] - second["score"] >= 8 or second["score"] < 50:
        return best, "ok"
    # OpenAlex 常把同一人拆成“主记录 + 零碎记录”：主记录论文数远多于其余同名记录时直接采用
    top = max(cands[:5], key=lambda c: c["works_count"])
    others = [c for c in cands[:5] if c is not top and c["score"] >= need - 10]
    if top["score"] >= need and top["works_count"] >= 20 and \
            all(top["works_count"] >= 5 * max(1, o["works_count"]) for o in others):
        return top, "ok"
    return None, "ambiguous"


def author(openalex_id: str) -> dict:
    return _get(f"authors/{openalex_id}", {"select": _AUTHOR_SELECT})


# ---------------------------------------------------------------- 指标
def _venue(w: dict) -> tuple[str, str]:
    src = ((w.get("primary_location") or {}).get("source") or {})
    return short(src.get("id") or ""), src.get("display_name") or ""


def _pos(w: dict, aid_full: str) -> tuple[str, bool]:
    pos = ""
    for a in w.get("authorships") or []:
        if ((a.get("author") or {}).get("id") or "") == aid_full:
            pos = a.get("author_position") or ""
            break
    corr = aid_full in (w.get("corresponding_author_ids") or [])
    return pos, corr


def _work_item(w: dict, aid_full: str) -> dict:
    sid, vname = _venue(w)
    pos, corr = _pos(w, aid_full)
    return {"title": w.get("display_name") or "", "year": w.get("publication_year"), "venue": vname,
            "doi": w.get("doi") or "", "cited": w.get("cited_by_count", 0), "position": pos, "corresponding": corr,
            "openalex": w.get("id", "")}


def count_works(aid: str, search: str, since_year: int) -> int:
    d = _get("works", {"filter": f"author.id:{aid},title_and_abstract.search:{search},"
                                 f"from_publication_date:{since_year}-01-01", "per-page": 1, "select": "id"})
    return int(((d or {}).get("meta") or {}).get("count") or 0)


HAT_RULES = [
    (re.compile(r"ERC[-\s]?(STG|Starting)", re.I), "ERC Starting Grant", "近似优青"),
    (re.compile(r"ERC[-\s]?(COG|Consolidator)", re.I), "ERC Consolidator Grant", "近似杰青"),
    (re.compile(r"ERC[-\s]?(ADG|Advanced)", re.I), "ERC Advanced Grant", "近似杰青（资深）"),
    (re.compile(r"ERC[-\s]?(SYG|Synergy)", re.I), "ERC Synergy Grant", "近似重大项目"),
    (re.compile(r"SNSF Starting|Starting Grants?\b", re.I), "SNSF Starting Grant（ERC StG 替代）", "近似优青"),
    (re.compile(r"SNSF Consolidator|Consolidator Grants?\b", re.I), "SNSF Consolidator Grant（ERC CoG 替代）", "近似杰青"),
    (re.compile(r"SNSF Advanced|Advanced Grants?\b", re.I), "SNSF Advanced Grant（ERC AdG 替代）", "近似杰青（资深）"),
    (re.compile(r"Frontier Research|ERC Guarantee|Horizon Europe Guarantee", re.I), "UKRI ERC 担保资助", "近似优青/杰青"),
    (re.compile(r"Ambizione", re.I), "SNSF Ambizione", "近似青年基金"),
    (re.compile(r"\bVici\b", re.I), "NWO Vici", "近似杰青"),
    (re.compile(r"\bVidi\b", re.I), "NWO Vidi", "近似优青"),
    (re.compile(r"\bVeni\b", re.I), "NWO Veni", "近似青年基金"),
    (re.compile(r"^CAREER\b|NSF CAREER|Faculty Early Career", re.I), "NSF CAREER", "近似优青"),
    (re.compile(r"Future Leaders Fellowship", re.I), "UKRI Future Leaders Fellowship", "近似优青"),
    (re.compile(r"University Research Fellowship", re.I), "Royal Society URF", "近似优青"),
    (re.compile(r"Laureate Fellowship", re.I), "ARC Laureate Fellowship", "近似杰青"),
    (re.compile(r"Future Fellowship", re.I), "ARC Future Fellowship", "近似优青"),
    (re.compile(r"DECRA|Discovery Early Career", re.I), "ARC DECRA", "近似青年基金"),
    (re.compile(r"Emmy[\s-]Noether", re.I), "DFG Emmy Noether", "近似优青"),
    (re.compile(r"Heisenberg", re.I), "DFG Heisenberg", "近似优青"),
    (re.compile(r"Leibniz[\s-]Pr", re.I), "Leibniz Prize", "近似杰青"),
    (re.compile(r"Eccellenza|SNSF Professorship|PRIMA", re.I), "SNSF 青年教授资助", "近似优青"),
    (re.compile(r"Wallenberg Academy Fellow", re.I), "Wallenberg Academy Fellow", "近似优青"),
    (re.compile(r"START[-\s]?Prog|Wittgenstein", re.I), "FWF START / Wittgenstein", "近似杰青"),
]
ERC_FUNDER_IDS = {"F4320338335", "F4320334678", "F4320338352"}


def hat_of(text: str) -> tuple[str, str] | None:
    for rx, label, cn in HAT_RULES:
        if rx.search(text or ""):
            return label, cn
    return None


def _award_item(a: dict, source: str, n_works: int = 0, n_senior: int = 0) -> dict:
    f = a.get("funder") or {}
    item = {"title": a.get("display_name") or "", "funder": f.get("display_name") or a.get("funder_display_name", ""),
            "funder_id": short(f.get("id") or a.get("funder_id") or ""), "scheme": a.get("funder_scheme") or "",
            "start_year": a.get("start_year"), "end_year": a.get("end_year"), "amount": a.get("amount"),
            "currency": a.get("currency") or "", "url": a.get("landing_page_url") or "", "source": source,
            "n_works": n_works, "n_senior": n_senior, "openalex": short(a.get("id") or "")}
    is_erc = item["funder_id"] in ERC_FUNDER_IDS or "european research council" in item["funder"].lower()
    h = hat_of(item["scheme"] + " " + (item["title"] if not is_erc else ""))
    if is_erc and not h:
        h = ("ERC Grant", "近似优青/杰青")
    item["hat"], item["hat_cn"] = (h if h else ("", ""))
    item["is_erc"] = is_erc
    return item


def metrics(aid: str, raw_author: dict | None = None) -> dict:
    a = raw_author or author(aid)
    aid_full = f"https://openalex.org/{aid}"
    this_year = date.today().year
    cby = {c["year"]: c for c in (a.get("counts_by_year") or [])}
    years_with = [y for y, c in cby.items() if c.get("works_count")]
    works_last3 = sum((cby.get(y) or {}).get("works_count", 0) for y in range(this_year - 2, this_year + 1))
    hyd, atm = _topic_share(a)
    hyd = min(1.0, hyd)
    tops = [{"name": t.get("display_name"), "count": t.get("count"),
             "subfield": (t.get("subfield") or {}).get("display_name"),
             "field": (t.get("field") or {}).get("display_name")} for t in (a.get("topics") or [])[:10]]
    m = {
        "openalex_id": aid, "display_name": a.get("display_name"), "orcid": a.get("orcid") or "",
        "works_count": a.get("works_count"), "cited_by_count": a.get("cited_by_count"),
        "h_index": (a.get("summary_stats") or {}).get("h_index"),
        "i10_index": (a.get("summary_stats") or {}).get("i10_index"),
        "institutions": [i.get("display_name") for i in (a.get("last_known_institutions") or [])][:5],
        "works_last3": works_last3, "first_year": min(years_with) if years_with else None,
        "topics": tops, "hydro_share": round(hyd, 2), "atmos_share": round(atm, 2),
        "meteo_dominant": atm >= 0.45 and hyd < 0.3,
    }
    # 近 8 年论文（用于近期论文、资深作者比例、基金推断）
    since = this_year - 8
    recent = _get("works", {"filter": f"author.id:{aid},from_publication_date:{since}-01-01",
                            "sort": "publication_date:desc", "per-page": 200, "select": _WORK_SELECT})
    rws = (recent or {}).get("results", [])
    seen_t = set()
    items = []
    for w in rws:
        t = (w.get("display_name") or "").strip()
        k = norm_name(t)[:80]
        if (w.get("type") in _SKIP_TYPES) or _SKIP_TITLE.search(t) or not t or k in seen_t:
            continue
        seen_t.add(k)
        items.append(_work_item(w, aid_full))
    m["recent_works"] = items[:12]
    last5 = [w for w in items if (w["year"] or 0) >= this_year - 4]
    senior = [w for w in last5 if w["position"] == "last" or w["corresponding"]]
    m["senior_share_recent"] = round(len(senior) / len(last5), 2) if last5 else None
    m["first_author_recent"] = sum(1 for w in last5 if w["position"] == "first")
    # 高影响力期刊
    ids = "|".join(list(CNS) + list(TOP_VENUES))
    hi = _get("works", {"filter": f"author.id:{aid},primary_location.source.id:{ids}", "per-page": 200,
                        "select": _WORK_SELECT, "sort": "publication_date:desc"})
    cns, top = [], []
    for w in (hi or {}).get("results", []):
        sid, _ = _venue(w)
        it = _work_item(w, aid_full)
        (cns if sid in CNS else top).append(it)

    def _sum(lst):
        return {"total": len(lst), "first": sum(1 for x in lst if x["position"] == "first"),
                "last": sum(1 for x in lst if x["position"] == "last"),
                "corresponding": sum(1 for x in lst if x["corresponding"]),
                "senior": sum(1 for x in lst if x["position"] in ("first", "last") or x["corresponding"]),
                "list": lst[:15]}
    m["cns"] = _sum(cns)
    m["top_venues"] = _sum(top)
    # 高被引
    tc = _get("works", {"filter": f"author.id:{aid}", "sort": "cited_by_count:desc", "per-page": 6,
                        "select": _WORK_SELECT})
    m["top_cited"] = [_work_item(w, aid_full) for w in (tc or {}).get("results", [])
                      if w.get("type") not in _SKIP_TYPES]
    # AI / 冻土 亲和度（近 6 年标题+摘要）
    try:
        m["ml_works_6y"] = count_works(aid, '"machine learning" OR "deep learning" OR "neural network" OR '
                                            '"artificial intelligence" OR "physics-informed" OR differentiable', this_year - 6)
        m["cryo_works_6y"] = count_works(aid, 'permafrost OR "frozen ground" OR "frozen soil" OR "active layer" OR '
                                              'cryosphere OR glacier OR snowmelt', this_year - 6)
    except Exception:
        m["ml_works_6y"] = m.get("ml_works_6y", 0)
        m["cryo_works_6y"] = m.get("cryo_works_6y", 0)
    # 基金：直接关联
    grants = []
    try:
        aw = _get("awards", {"filter": f"investigators.author.id:{aid}", "per-page": 50,
                             "select": "id,display_name,funder,funder_scheme,start_year,end_year,amount,currency,"
                                       "landing_page_url"})
        for x in (aw or {}).get("results", []):
            grants.append(_award_item(x, "OpenAlex 基金库（列为负责人/成员）"))
    except Exception:
        pass
    # 基金：由论文致谢推断（PI 为末位/通讯作者的论文反复出现同一基金号）
    cnt, senior_cnt, info = Counter(), Counter(), {}
    for w in rws:
        pos, corr = _pos(w, aid_full)
        for x in w.get("awards") or []:
            k = x.get("id")
            if not k:
                continue
            cnt[k] += 1
            info[k] = x
            if pos == "last" or corr:
                senior_cnt[k] += 1
    have = {g["openalex"] for g in grants}
    pick = [k for k, n in senior_cnt.most_common(12) if n >= 3 and short(k) not in have][:8]
    inferred = []
    if pick:
        try:
            det = _get("awards", {"filter": "id:" + "|".join(short(k) for k in pick), "per-page": 20,
                                  "select": "id,display_name,funder,funder_scheme,start_year,end_year,amount,currency,"
                                            "landing_page_url"})
            dmap = {short(x["id"]): x for x in (det or {}).get("results", [])}
        except Exception:
            dmap = {}
        for k in pick:
            x = dmap.get(short(k)) or {"id": k, "display_name": info[k].get("display_name"),
                                       "funder": {"display_name": info[k].get("funder_display_name"),
                                                  "id": info[k].get("funder_id")}}
            if not x.get("display_name") and not x.get("funder_scheme"):
                continue
            inferred.append(_award_item(x, "由论文致谢推断（该 PI 末位/通讯作者论文反复致谢）", cnt[k], senior_cnt[k]))
    m["grants"] = grants
    m["grants_inferred"] = inferred
    # 组员个人资助（Veni、MSCA、DECRA、Rubicon 等）出现在 PI 末位作者论文里很常见，不算 PI 本人的“帽子”
    personal = re.compile(r"(veni|msca|marie|decra|rubicon|postdoc|fellowship for|individual fellowship)", re.I)
    for g in inferred:
        if personal.search((g.get("scheme") or "") + " " + (g.get("hat") or "")):
            g["note"] = "可能是组员（博后/青年）的个人资助"
            g["hat"], g["hat_cn"] = "", ""
    hats = []
    for g in grants + inferred:
        if g.get("hat"):
            hats.append({"label": g["hat"], "cn": g["hat_cn"], "title": g["title"], "year": g["start_year"],
                         "url": g["url"], "source": g["source"]})
    m["hats"] = hats
    m["has_erc"] = any(g.get("is_erc") for g in grants + inferred)
    m["has_erc_equiv"] = any("替代" in (g.get("hat") or "") or "担保" in (g.get("hat") or "") for g in grants + inferred)
    return m
