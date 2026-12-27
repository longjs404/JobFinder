"""流水线：采集计划（campaign）→ 任务 → 结果处理 → 岗位/PI 入库 → 画像 → 评分。"""
from __future__ import annotations

import gzip
import json
import queue
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote_plus

from . import classify, config, db, institutions, paths, scoring
from .bridge import bridge
from .netclient import fetch, pdf_to_text
from .parsing.detail import extract_job
from .parsing.html import page_from_html
from .parsing.listing import harvest, JOB_URL
from .parsing.people import emails_in
from .parsing.rss import parse_feed
from .parsing.serp import build_query_url, parse_serp
from .util import (canonical_url, clean_title, host_of, jdump, jload, jaccard, log, norm_name, now,
                   one_line, reg_domain, sha1, title_tokens)

_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="pipe")
_enrich_q: "queue.Queue[int]" = queue.Queue()
_job_lock = threading.RLock()   # 岗位合并去重需要串行，避免并发重复插入


# ================================================================== 数据源
def load_sources() -> dict:
    user = paths.USER_RES_DIR / "sources.json"
    src = user if user.exists() else paths.RES_DIR / "sources.json"
    data = json.loads(src.read_text(encoding="utf-8"))
    if not user.exists():
        user.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def save_sources(data: dict) -> None:
    (paths.USER_RES_DIR / "sources.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


BOARD_HOSTS: set[str] = set()


def _board_hosts() -> set[str]:
    global BOARD_HOSTS
    if not BOARD_HOSTS:
        hs = {"linkedin.com", "nature.com", "agu.org", "timeshighereducation.com", "egu.eu", "colorado.edu",
              "earthworks-jobs.com", "joshswaterjobs.com", "jobs.ac.uk", "europa.eu", "academicpositions.com",
              "scholarshipdb.net", "academictransfer.com", "indeed.com", "glassdoor.com"}
        for b in load_sources().get("boards", []):
            if b.get("url"):
                hs.add(reg_domain(b["url"].replace("{q}", "x")))
        hs.discard("colorado.edu")  # CU Boulder 本身是院校；CSDMS 用 host 判断
        BOARD_HOSTS = hs
    return BOARD_HOSTS


def is_board_url(url: str) -> bool:
    h = host_of(url)
    if h.startswith("csdms.colorado.edu"):
        return True
    return reg_domain(h) in _board_hosts()


# ================================================================== 采集计划
def _new_campaign(kind: str, label: str, params: dict | None = None) -> int:
    return db.insert("campaigns", {"kind": kind, "label": label, "params": jdump(params or {}),
                                   "state": "running", "created_at": now(), "stats": jdump({})})


def _or(terms: list[str]) -> str:
    return "(" + " OR ".join(terms) + ")" if len(terms) > 1 else (terms[0] if terms else "")


def start_campaign(kind: str, params: dict | None = None) -> dict:
    params = params or {}
    b = bridge()
    kinds = ["boards", "linkedin", "institutions", "ats", "watchlist"] if kind == "full" else [kind]
    created = {}
    cid = _new_campaign(kind, {"full": "全量采集", "boards": "招聘网站", "linkedin": "领英",
                               "institutions": "院校官网扫描", "ats": "招聘系统扫描", "watchlist": "关注 PI 检查",
                               "work": "其他工作", "search": "自定义搜索", "refresh": "刷新岗位"}.get(kind, kind), params)
    n_total = 0
    for k in kinds:
        n = 0
        if k == "boards":
            n = _seed_boards(cid, params.get("board_ids"))
        elif k == "linkedin" and config.get("linkedin.enabled", True):
            n = _seed_linkedin(cid)
        elif k == "institutions":
            n = _seed_institutions(cid, params.get("institution_ids"), params.get("count"))
        elif k == "ats":
            n = _seed_ats(cid)
        elif k == "watchlist":
            n = _seed_watchlist(cid)
        elif k == "work":
            # The task carries its own search mode even when the user switches tabs.
            n = _serp_tasks(cid, params["query"], "work_serp",
                            {"work_type": params["work_type"]}, 65)
        elif k == "search":
            n = _seed_custom_search(cid, params.get("query", ""))
        elif k == "refresh":
            n = _seed_refresh(cid)
        created[k] = n
        n_total += n
    db.update("campaigns", cid, {"stats": jdump({"seeded": created})})
    db.add_log("info", "campaign", f"开始「{kind}」：生成 {n_total} 个起始任务 {created}")
    if not b.connected() and any(k in kinds for k in ("linkedin", "institutions", "ats", "watchlist", "search")):
        db.add_log("warn", "campaign", "Chrome 扩展未连接：搜索引擎/领英类任务会排队，等你打开 Chrome 后自动开始")
    return {"campaign_id": cid, "seeded": created}


def _seed_boards(cid: int, only: list[str] | None = None) -> int:
    n = 0
    kws = config.get("boards.keywords", []) or ["hydrology"]
    for bd in load_sources().get("boards", []):
        if not bd.get("enabled") or bd.get("kind") == "linkedin":
            continue
        if only and bd["id"] not in only:
            continue
        url = bd.get("url", "")
        per_kw = bd.get("per_keyword", "{q}" in url)
        words = bd.get("keywords") or kws
        targets = [url.replace("{q}", quote_plus(w)) for w in words] if per_kw else [url]
        strict = not per_kw or bool(bd.get("keywords"))
        for u in targets:
            meta = {"source": bd["id"], "source_name": bd["name"], "board": True, "page": 1,
                    "max_pages": int(bd.get("max_pages") or config.get("boards.max_pages", 2)), "strict": strict}
            if bd["kind"] == "rss":
                tid = bridge().enqueue(u, "rss", executor=bd.get("executor", "direct"), kind="fetch", priority=70,
                                       options={"accept": "application/rss+xml,application/xml,text/xml"},
                                       meta=meta, campaign_id=cid)
            else:
                tid = bridge().enqueue(u, "listing", executor=bd.get("executor", "auto"), priority=60,
                                       options={"settle_ms": 3000, "scroll": 2}, meta=meta, campaign_id=cid)
            n += 1 if tid else 0
    return n


def linkedin_url(keywords: str, location: str, page: int = 0) -> str:
    u = f"https://www.linkedin.com/jobs/search/?keywords={quote_plus(keywords)}&location={quote_plus(location)}"
    tp = config.get("linkedin.time_posted", "")
    if tp:
        u += f"&f_TPR={tp}"
    if page:
        u += f"&start={page * 25}"
    return u


def _seed_linkedin(cid: int) -> int:
    n = 0
    for q in config.get("linkedin.queries", []) or []:
        u = linkedin_url(q.get("keywords", ""), q.get("location", ""))
        tid = bridge().enqueue(u, "listing", executor="browser", priority=55,
                               options={"settle_ms": 4000, "scroll": 3},
                               meta={"source": "linkedin", "source_name": "LinkedIn", "board": True, "page": 1,
                                     "max_pages": int(config.get("linkedin.max_pages", 2)), "strict": True,
                                     "li_query": q}, campaign_id=cid)
        n += 1 if tid else 0
    return n


def site_query(domain: str) -> str:
    pos = config.get("search.position_terms", []) or ["postdoc"]
    top = config.get("search.topic_terms", []) or ["hydrology"]
    return f"site:{domain} {_or(pos)} {_or(top)}"


def _serp_tasks(cid: int, query: str, purpose: str, meta: dict, priority: int = 40) -> int:
    eng = config.get("search.engine", "google")
    tf = config.get("search.time_filter", "")
    pages = max(1, int(config.get("search.results_pages", 1)))
    n = 0
    for p in range(pages):
        u = build_query_url(eng, query, tf, p)
        tid = bridge().enqueue(u, purpose, executor="browser", priority=priority - p,
                               options={"settle_ms": 1500}, meta={**meta, "query": query, "engine": eng},
                               campaign_id=cid)
        n += 1 if tid else 0
    return n


def _seed_institutions(cid: int, ids: list[str] | None = None, count: int | None = None) -> int:
    if ids:
        insts = [institutions.get(i) for i in ids if institutions.get(i)]
    else:
        allv = institutions.sweep_list(config.get("scope.regions", ["europe", "north_america"]),
                                       int(config.get("scope.max_qs", 200)),
                                       bool(config.get("scope.include_discipline_strong", True)),
                                       bool(config.get("scope.include_institutes", True)))
        k = int(count or config.get("search.institutions_per_run", 40))
        off = int(db.get_meta("inst_sweep_offset", 0) or 0) % max(1, len(allv))
        insts = (allv[off:] + allv[:off])[:k]
        db.set_meta("inst_sweep_offset", (off + k) % max(1, len(allv)))
    n = 0
    for inst in insts:
        n += _serp_tasks(cid, site_query(inst["domains"][0]), "serp",
                         {"source": "site_search", "source_name": f"院校扫描·{inst['name']}",
                          "institution_id": inst["id"]})
        if inst.get("careers_url"):
            tid = bridge().enqueue(inst["careers_url"], "listing", priority=58, options={"settle_ms": 3000},
                                   meta={"source": "careers_page", "source_name": f"官网招聘页·{inst['name']}",
                                         "institution_id": inst["id"], "page": 1, "max_pages": 2, "strict": True},
                                   campaign_id=cid)
            n += 1 if tid else 0
    return n


def _seed_ats(cid: int) -> int:
    n = 0
    for a in load_sources().get("ats_sites", []):
        n += _serp_tasks(cid, site_query(a["domain"]), "serp",
                         {"source": "ats_search", "source_name": f"招聘系统·{a['name']}", "strict": True})
    return n


def _seed_custom_search(cid: int, query: str) -> int:
    if not query.strip():
        return 0
    return _serp_tasks(cid, query.strip(), "serp", {"source": "custom_search", "source_name": "自定义搜索"}, 65)


def _seed_watchlist(cid: int) -> int:
    n = 0
    for pi in db.q("SELECT * FROM pis WHERE watch=1"):
        q = f"\"{pi['name']}\" (postdoc OR postdoctoral OR vacancy OR \"open position\" OR \"join us\" OR hiring)"
        n += _serp_tasks(cid, q, "watch_serp", {"source": "watchlist", "source_name": f"关注·{pi['name']}",
                                                "pi_id": pi["id"]}, 45)
        if pi.get("lab_url"):
            tid = bridge().enqueue(pi["lab_url"], "lab_page", priority=46, meta={"pi_id": pi["id"]}, campaign_id=cid)
            n += 1 if tid else 0
        db.update("pis", pi["id"], {"watch_last": now()})
    return n


def _seed_refresh(cid: int) -> int:
    """重新抓取仍是“仅标题”的岗位，以及 30 天内截止的岗位（检测是否下架）。"""
    n = 0
    rows = db.q("SELECT id, url FROM jobs WHERE (is_stub=1 AND relevance IN ('core','related','edge')) "
                "OR (deadline != '' AND deadline >= date('now') AND deadline <= date('now','+30 day')) LIMIT 300")
    for r in rows:
        tid = bridge().enqueue(r["url"], "detail", priority=52, meta={"job_id": r["id"], "refresh": True},
                               campaign_id=cid)
        n += 1 if tid else 0
    return n


def test_source(board_id: str) -> dict:
    for bd in load_sources().get("boards", []):
        if bd["id"] == board_id:
            u = bd.get("url", "").replace("{q}", quote_plus((config.get("boards.keywords") or ["hydrology"])[0]))
            if bd["kind"] == "linkedin":
                u = linkedin_url("postdoc hydrology", "Europe")
            purpose = "rss" if bd["kind"] == "rss" else "probe"
            tid = bridge().enqueue(u, purpose, executor=bd.get("executor", "auto") if bd["kind"] != "linkedin" else "browser",
                                   kind="fetch" if bd["kind"] == "rss" else "page", priority=90,
                                   meta={"source": bd["id"], "probe": True, "board": True, "strict": True,
                                         "page": 1, "max_pages": 1})
            return {"task_id": tid, "url": u}
    return {"error": "未找到数据源"}


# ================================================================== 结果处理
def handle_result(task: dict, result: dict) -> None:
    _pool.submit(_safe_handle, task, result)


def _safe_handle(task: dict, result: dict) -> None:
    try:
        _handle(task, result)
    except Exception as e:
        log().exception("handle failed for task %s", task.get("id"))
        db.add_log("error", "pipeline", f"处理 #{task.get('id')} {task.get('url', '')[:80]} 失败：{type(e).__name__}: {e}")


def _page_from_result(task: dict, result: dict) -> dict:
    if result.get("bytes_b64"):
        txt = pdf_to_text(result["bytes_b64"])
        return {"url": task["url"], "final_url": result.get("final_url") or task["url"], "status": result.get("status"),
                "title": "", "html": "", "text": txt, "links": [], "jsonld": [], "meta": {}, "blockers": {}}
    page = dict(result)
    page.setdefault("url", task["url"])
    page.setdefault("final_url", page.get("url"))
    page.setdefault("links", [])
    page.setdefault("jsonld", [])
    return page


def _record_page(page: dict, kind: str, job_id: int | None = None, html_path: str = "") -> None:
    cu = canonical_url(page.get("final_url") or page.get("url"))
    db.ex("INSERT OR REPLACE INTO pages(canon, url, final_url, fetched_at, http_status, title, page_kind, "
          "text_hash, html_path, job_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
          (cu, page.get("url"), page.get("final_url"), now(), page.get("status"), (page.get("title") or "")[:300],
           kind, sha1((page.get("text") or "")[:20000])[:16], html_path, job_id))


def _handle(task: dict, result: dict) -> None:
    purpose = task["purpose"]
    meta = task.get("meta") or {}
    page = _page_from_result(task, result)
    if purpose == "work_serp":
        from .work import import_results
        count = import_results(parse_serp(page)["results"], meta["work_type"])
        _summ(task, f"其他工作 · 新增 {count} 条线索")
    elif purpose == "rss":
        items = parse_feed(page.get("text") or "")
        added = 0
        for it in items:
            added += _process_candidate(it, meta, task)
        _summ(task, f"RSS {len(items)} 条，新进 {added}")
    elif purpose in ("listing", "probe"):
        hv = harvest(page)
        cands = hv["candidates"]
        if not cands and task["executor"] == "direct" and not meta.get("retried_browser"):
            bridge().enqueue(task["url"], purpose, executor="browser", priority=task["priority"],
                             options={**(task.get("options") or {}), "settle_ms": 3500, "scroll": 2},
                             meta={**meta, "retried_browser": True}, campaign_id=task.get("campaign_id"))
            _summ(task, "直连未解析到岗位，已改用浏览器重试")
            return
        added = 0
        if purpose == "listing":
            for c in cands:
                added += _process_candidate(c, meta, task)
            pg = int(meta.get("page", 1))
            if hv["next_url"] and pg < int(meta.get("max_pages", 1)):
                nxt = hv["next_url"]
                if meta.get("source") == "linkedin" and meta.get("li_query"):
                    q = meta["li_query"]
                    nxt = linkedin_url(q.get("keywords", ""), q.get("location", ""), pg)
                bridge().enqueue(nxt, "listing", executor=task["executor"], priority=task["priority"] - 1,
                                 options=task.get("options"), meta={**meta, "page": pg + 1},
                                 campaign_id=task.get("campaign_id"))
            elif meta.get("source") == "linkedin" and pg < int(meta.get("max_pages", 1)) and cands:
                q = meta.get("li_query") or {}
                bridge().enqueue(linkedin_url(q.get("keywords", ""), q.get("location", ""), pg), "listing",
                                 executor="browser", priority=task["priority"] - 1, options=task.get("options"),
                                 meta={**meta, "page": pg + 1}, campaign_id=task.get("campaign_id"))
        else:
            db.set_meta(f"probe_{meta.get('source')}", {"ts": now(), "count": len(cands), "adapter": hv["adapter"],
                                                         "sample": [c["title"] for c in cands[:5]],
                                                         "url": page.get("final_url")})
        _record_page(page, "listing")
        _summ(task, f"列表 {len(cands)} 个岗位链接，新进 {added}（{hv['adapter']}）")
    elif purpose == "serp":
        _handle_serp(task, page, meta)
    elif purpose == "detail":
        _handle_detail(task, page, meta)
    elif purpose == "watch_serp":
        _handle_watch(task, page, meta)
    elif purpose == "pi_home":
        _handle_pi_home(task, page, meta)
    elif purpose == "pi_page":
        _handle_pi_page(task, page, meta)
    elif purpose == "lab_page":
        _handle_lab_page(task, page, meta)


def _summ(task: dict, s: str) -> None:
    db.ex("UPDATE tasks SET result_summary=? WHERE id=?", (s[:300], task["id"]))


_SERP_JOBISH = re.compile(r"(post[\s\-]?doc|postdoctoral|research fellow|research associate|vacanc|"
                          r"position|job|career|opening|fellowship|researcher|scientist|stellen|vacature)", re.I)


def _handle_serp(task: dict, page: dict, meta: dict) -> None:
    sp = parse_serp(page)
    n = 0
    for r in sp["results"]:
        title, sn, url = r["title"], r["snippet"], r["url"]
        if not (_SERP_JOBISH.search(title + " " + sn) or JOB_URL.search(url)):
            continue
        # 院校 site: 搜索只要该院校域名下的结果
        inst = institutions.get(meta.get("institution_id", ""))
        if inst and not any(host_of(url).endswith(d) for d in inst["domains"]) \
                and not re.search(r"(varbi|workday|interfolio|umantis|successfactors|jobbnorge|taleo|peopleadmin)",
                                  url, re.I):
            continue
        cand = {"url": url, "canon": canonical_url(url), "title": clean_title(title), "snippet": sn}
        n += _process_candidate(cand, {**meta, "depth": 0, "from_serp": True}, task)
    _summ(task, f"搜索结果 {len(sp['results'])} 条，入队 {n}" + ("（无结果）" if sp["no_results"] else ""))


def _process_candidate(c: dict, meta: dict, task: dict) -> int:
    """列表/搜索得到的候选岗位：建“仅标题”记录，必要时排队抓详情。返回 1 表示新排队。"""
    url = c.get("url") or ""
    if not url.startswith("http"):
        return 0
    cu = c.get("canon") or canonical_url(url)
    title = clean_title(c.get("title") or "")
    snippet = c.get("snippet") or ""
    existing = db.one("SELECT j.id, j.last_fetched, j.is_stub FROM job_sources s JOIN jobs j ON j.id=s.job_id "
                      "WHERE s.canon=?", (cu,)) or db.one("SELECT id, last_fetched, is_stub FROM jobs WHERE canon=?", (cu,))
    refetch_s = float(config.get("rate.refetch_days", 7)) * 86400
    if existing:
        db.ex("UPDATE jobs SET last_seen=? WHERE id=?", (now(), existing["id"]))
        if existing["last_fetched"] and now() - existing["last_fetched"] < refetch_s:
            return 0
    pt = classify.position_type(title)
    ta = classify.topic_analysis(title, snippet)
    fetch_it, why = classify.quick_title_filter(title, snippet)
    strict = meta.get("strict")
    if fetch_it and strict and not config.get("fetch.fetch_all_candidates", False):
        groups = {m["group"] for m in ta["matched"] if m["positive"]}
        if not groups & {"hydro", "cryo"}:
            fetch_it, why = False, "标题/摘要无水文相关词"
    if not fetch_it and strict and "无水文" in why:
        return 0  # 综合站里与水文无关的岗位不入库，保持清爽
    if not existing:
        _upsert_stub(c, meta, title, snippet, pt, ta)
    if not fetch_it:
        return 0
    prio = 58 if meta.get("board") else 50
    if ta["label"] == "core":
        prio += 4
    tid = bridge().enqueue(url, "detail", priority=prio,
                           options={"settle_ms": 2500 if "linkedin" in url else 1500},
                           meta={"source": meta.get("source"), "source_name": meta.get("source_name"),
                                 "board": bool(meta.get("board")) or is_board_url(url), "title": title,
                                 "org": c.get("org", ""), "location": c.get("location", ""),
                                 "snippet": snippet[:500], "posted": c.get("posted", ""),
                                 "salary": c.get("salary", ""), "depth": int(meta.get("depth", 0)),
                                 "institution_id": meta.get("institution_id", ""), "watch_pi": meta.get("watch_pi")},
                           campaign_id=task.get("campaign_id"))
    return 1 if tid else 0


def _fingerprint(title: str, inst_id: str, org: str) -> str:
    toks = " ".join(sorted(title_tokens(title)))
    return sha1(toks + "|" + (inst_id or norm_name(org)))[:16]


def _upsert_stub(c: dict, meta: dict, title: str, snippet: str, pt: dict, ta: dict) -> int | None:
    url = c["url"]
    cu = c.get("canon") or canonical_url(url)
    board = bool(meta.get("board")) or is_board_url(url)
    inst = institutions.resolve(url, c.get("org", ""), snippet, is_board=board)
    if not inst and meta.get("institution_id"):
        inst = institutions.get(meta["institution_id"])
    country = (inst or {}).get("country") or institutions.country_from_location(c.get("location", ""))
    fp = _fingerprint(title, (inst or {}).get("id", ""), c.get("org", ""))
    with _job_lock:
        dup = db.one("SELECT id FROM jobs WHERE canon=? OR fingerprint=?", (cu, fp))
        if dup:
            _add_source(dup["id"], url, meta, title, snippet)
            return dup["id"]
        row = {
            "canon": cu, "url": url, "fingerprint": fp, "title": title, "org_name": c.get("org", "") or "",
            "institution_id": (inst or {}).get("id", ""), "country": country,
            "region": institutions.region_of(country), "city": "", "department": "",
            "position_type": pt["type"], "relevance": ta["label"], "topic_score": ta["score"],
            "matched": jdump(ta["matched"]), "excluded_reason": ta["reason"], "deadline": "",
            "deadline_text": "", "deadline_kind": "", "posted_date": c.get("posted", "") or "",
            "start_date": "", "duration": "", "salary": c.get("salary", "") or "", "apply_url": "",
            "description": snippet, "summary_zh": "", "language": "", "sources": jdump([meta.get("source_name") or meta.get("source")]),
            "first_seen": now(), "last_seen": now(), "last_fetched": None, "status": "new", "starred": 0,
            "notes": "", "is_closed": 0, "is_stub": 1, "score": 0, "score_detail": jdump({}),
            "profile_hits": jdump([]), "html_path": "", "extra": jdump({"location": c.get("location", "")}),
        }
        jid = db.insert("jobs", row)
        _add_source(jid, url, meta, title, snippet)
    rescore_job(jid)
    return jid


def _add_source(job_id: int, url: str, meta: dict, title: str = "", snippet: str = "") -> None:
    db.insert("job_sources", {"job_id": job_id, "canon": canonical_url(url), "url": url,
                              "source": meta.get("source_name") or meta.get("source") or "",
                              "source_kind": meta.get("source") or "", "title": title[:300],
                              "snippet": (snippet or "")[:500], "first_seen": now()}, or_ignore=True)


def _archive_html(html: str, key: str) -> str:
    if not html or not config.get("fetch.archive_html", True):
        return ""
    p = paths.PAGES_DIR / f"{key}.html.gz"
    try:
        p.write_bytes(gzip.compress(html[:3_000_000].encode("utf-8", "ignore")))
        return p.name
    except OSError:
        return ""


def _handle_detail(task: dict, page: dict, meta: dict) -> None:
    hint = {"title": meta.get("title", ""), "org": meta.get("org", ""), "location": meta.get("location", ""),
            "posted": meta.get("posted", ""), "salary": meta.get("salary", ""),
            "is_board": bool(meta.get("board")) or is_board_url(page.get("final_url") or task["url"])}
    ex = extract_job(page, hint)
    if ex["page_kind"] == "listing":
        depth = int(meta.get("depth", 0))
        added = 0
        if depth < int(config.get("fetch.follow_listing_depth", 1)):
            for c in ex["listing_candidates"][:40]:
                added += _process_candidate(c, {**meta, "depth": depth + 1, "strict": True}, task)
        _record_page(page, "listing")
        _summ(task, f"这是列表页：{len(ex['listing_candidates'])} 个链接，入队 {added}")
        _drop_stub_if_listing(task, page)
        return
    if ex["page_kind"] == "other" and not meta.get("job_id"):
        _record_page(page, "other")
        _summ(task, "不是岗位页")
        _drop_stub_if_listing(task, page)
        return
    jid = upsert_job(ex, page, meta, task)
    _summ(task, f"岗位 #{jid} · {ex['position']['type']} · {ex['topic']['label']} · PI {len(ex['people'])} 人")


def _drop_stub_if_listing(task: dict, page: dict) -> None:
    """搜索结果里被当成岗位的“列表页/非岗位页”，删掉对应的仅标题记录。"""
    cu = canonical_url(task["url"])
    row = db.one("SELECT id, is_stub FROM jobs WHERE canon=?", (cu,))
    if row and row["is_stub"]:
        n_src = db.val("SELECT COUNT(*) FROM job_sources WHERE job_id=?", (row["id"],), 0)
        if n_src <= 1:
            db.ex("DELETE FROM jobs WHERE id=?", (row["id"],))
            db.ex("DELETE FROM job_sources WHERE job_id=?", (row["id"],))


def upsert_job(ex: dict, page: dict, meta: dict, task: dict | None = None) -> int:
    url = page.get("final_url") or page.get("url")
    cu = canonical_url(url)
    task_cu = canonical_url(task["url"]) if task else cu
    board = bool(meta.get("board")) or is_board_url(url)
    emails = emails_in(ex["description"])
    inst = institutions.resolve(url, ex["org_name"], ex["description"], emails, is_board=board)
    if not inst and meta.get("institution_id"):
        inst = institutions.get(meta["institution_id"])
    country = (inst or {}).get("country") or institutions.normalize_country(ex["country_name"]) or \
        institutions.country_from_location(ex["location"]) or ("" if board else institutions.country_from_host(url))
    title = ex["title"] or meta.get("title") or ""
    fp = _fingerprint(title, (inst or {}).get("id", ""), ex["org_name"])
    html_key = sha1(cu)[:20]
    html_path = _archive_html(page.get("html") or "", html_key)
    official = bool(inst and any(host_of(url).endswith(d) for d in inst["domains"]))
    fields = {
        "title": title, "org_name": ex["org_name"] or (inst or {}).get("name", ""),
        "institution_id": (inst or {}).get("id", ""), "country": country,
        "region": institutions.region_of(country), "department": ex["department"],
        "position_type": ex["position"]["type"], "relevance": ex["topic"]["label"],
        "topic_score": ex["topic"]["score"], "matched": jdump(ex["topic"]["matched"]),
        "excluded_reason": ex["topic"]["reason"], "deadline": ex["deadline"], "deadline_text": ex["deadline_text"],
        "deadline_kind": ex["deadline_kind"], "posted_date": ex["posted_date"], "start_date": ex["start_date"],
        "duration": ex["duration"], "salary": ex["salary"], "apply_url": ex["apply_url"],
        "description": ex["description"], "language": ex["language"], "last_seen": now(), "last_fetched": now(),
        "is_closed": 1 if ex["is_closed"] else 0, "is_stub": 0, "profile_hits": jdump(ex["profile"]["hits"]),
        "extra": jdump({"location": ex["location"], "kv": ex["kv"], "position_evidence": ex["position"]["evidence"],
                        "mixed_position": ex["position"]["mixed"], "has_jsonld": ex["has_jsonld"],
                        "official": official, "profile_score": ex["profile"]["score"]}),
    }
    if html_path:
        fields["html_path"] = html_path
    with _job_lock:
        row = None
        if meta.get("job_id"):
            row = db.one("SELECT * FROM jobs WHERE id=?", (meta["job_id"],))
        if not row:
            row = db.one("SELECT * FROM jobs WHERE canon IN (?, ?)", (cu, task_cu))
        if not row:
            src = db.one("SELECT job_id FROM job_sources WHERE canon IN (?, ?)", (cu, task_cu))
            if src:
                row = db.one("SELECT * FROM jobs WHERE id=?", (src["job_id"],))
        if not row:
            row = db.one("SELECT * FROM jobs WHERE fingerprint=? AND fingerprint!=''", (fp,))
        if not row and inst:
            # 同单位、标题高度相似（不同站点转载同一岗位）
            tt = title_tokens(title)
            for cand in db.q("SELECT * FROM jobs WHERE institution_id=? AND first_seen > ?",
                             (inst["id"], now() - 400 * 86400)):
                if jaccard(tt, title_tokens(cand["title"] or "")) >= 0.8 and \
                        (not ex["deadline"] or not cand["deadline"] or ex["deadline"] == cand["deadline"]):
                    row = cand
                    break
        if row:
            jid = row["id"]
            upd = dict(fields)
            # 已有更完整的官网版本时，不被转载站覆盖正文
            old_extra = jload(row.get("extra"), {})
            if not row["is_stub"] and old_extra.get("official") and not official and not meta.get("refresh"):
                upd = {k: v for k, v in upd.items() if not row.get(k) or k in ("last_seen", "last_fetched")}
            if official or row["is_stub"]:
                upd["url"] = url
                upd["canon"] = cu if not db.one("SELECT id FROM jobs WHERE canon=? AND id!=?", (cu, jid)) else row["canon"]
            for k in ("deadline", "posted_date", "salary", "department", "duration", "start_date", "apply_url"):
                if not upd.get(k) and row.get(k):
                    upd.pop(k, None)
            srcs = list(dict.fromkeys((jload(row.get("sources"), []) or []) + [meta.get("source_name") or meta.get("source") or ""]))
            upd["sources"] = jdump([s for s in srcs if s])
            upd["fingerprint"] = fp
            db.update("jobs", jid, upd)
        else:
            row_new = {**fields, "canon": cu, "url": url, "fingerprint": fp, "first_seen": now(), "status": "new",
                       "starred": 0, "notes": "", "summary_zh": "", "score": 0, "score_detail": jdump({}),
                       "sources": jdump([meta.get("source_name") or meta.get("source") or ""]), "city": ""}
            row_new.setdefault("html_path", "")
            jid = db.insert("jobs", row_new)
        _add_source(jid, url, meta, title, meta.get("snippet", ""))
        if task and task_cu != cu:
            _add_source(jid, task["url"], meta, title, meta.get("snippet", ""))
    _record_page(page, "detail", jid, html_path)
    jid = merge_duplicates(jid)
    link_people(jid, ex["people"], inst, ex["org_name"], meta)
    if meta.get("watch_pi"):
        db.ex("UPDATE watch_events SET job_id=? WHERE pi_id=? AND url=?", (jid, meta["watch_pi"], task["url"] if task else url))
    rescore_job(jid)
    from . import llm
    if llm.enabled() and config.get("llm.use_for_summary"):
        _pool.submit(_llm_summary, jid)
    return jid


def merge_duplicates(jid: int) -> int:
    """同一岗位在多个网站出现时合并（同单位 + 标题高度相似 + 截止日不冲突）。返回保留的岗位 id。"""
    with _job_lock:
        me = db.one("SELECT * FROM jobs WHERE id=?", (jid,))
        if not me or not me["institution_id"]:
            return jid
        tt = title_tokens(me["title"] or "")
        group = [me]
        for o in db.q("SELECT * FROM jobs WHERE institution_id=? AND id!=?", (me["institution_id"], jid)):
            if jaccard(tt, title_tokens(o["title"] or "")) >= 0.8 and \
                    (not me["deadline"] or not o["deadline"] or me["deadline"] == o["deadline"]):
                group.append(o)
        if len(group) == 1:
            return jid

        def rank(j):
            ex = jload(j.get("extra"), {}) or {}
            return (0 if j["is_stub"] else 1, 1 if ex.get("official") else 0, len(j["description"] or ""))
        keep = max(group, key=rank)
        for o in group:
            if o["id"] == keep["id"]:
                continue
            db.ex("UPDATE OR IGNORE job_sources SET job_id=? WHERE job_id=?", (keep["id"], o["id"]))
            db.ex("UPDATE OR IGNORE job_pis SET job_id=? WHERE job_id=?", (keep["id"], o["id"]))
            db.ex("UPDATE pages SET job_id=? WHERE job_id=?", (keep["id"], o["id"]))
            upd = {}
            for k in ("deadline", "posted_date", "salary", "apply_url", "department", "duration", "start_date"):
                if not keep[k] and o[k]:
                    upd[k] = o[k]
            if o["starred"] and not keep["starred"]:
                upd["starred"] = 1
            if (o["status"] or "new") != "new" and (keep["status"] or "new") == "new":
                upd["status"] = o["status"]
            if o["notes"] and o["notes"] not in (keep["notes"] or ""):
                upd["notes"] = ((keep["notes"] or "") + "\n" + o["notes"]).strip()
            srcs = list(dict.fromkeys((jload(keep["sources"], []) or []) + (jload(o["sources"], []) or [])))
            upd["sources"] = jdump(srcs)
            keep["sources"] = upd["sources"]
            db.update("jobs", keep["id"], upd)
            db.ex("DELETE FROM job_sources WHERE job_id=?", (o["id"],))
            db.ex("DELETE FROM job_pis WHERE job_id=?", (o["id"],))
            db.ex("DELETE FROM jobs WHERE id=?", (o["id"],))
        return keep["id"]


# ================================================================== PI
def link_people(job_id: int, people: list[dict], inst: dict | None, org: str, meta: dict) -> None:
    job = db.one("SELECT relevance, position_type FROM jobs WHERE id=?", (job_id,))
    min_rel = config.get("enrich.min_relevance", "related")
    order = ["core", "related", "edge", "excluded"]
    want_enrich = bool(job) and order.index(job["relevance"] or "excluded") <= order.index(min_rel) \
        and (job["position_type"] in ("postdoc", "researcher", "unknown"))
    for p in people:
        if p["role"] == "hr":
            continue
        if p["role"] == "mentioned" and p["confidence"] < 0.5:
            continue
        if p["role"] == "contact" and not p["prefix"] and p["confidence"] < 0.7:
            continue
        pid = upsert_pi(p["name"], inst, org, email=p.get("email", ""), homepage=p.get("homepage", ""),
                        prefix=p.get("prefix", ""))
        db.ex("INSERT OR REPLACE INTO job_pis(job_id, pi_id, role, confidence, evidence) VALUES (?,?,?,?,?)",
              (job_id, pid, p["role"], p["confidence"], jdump(p["evidence"])))
        if want_enrich and config.get("enrich.auto", True):
            st = db.val("SELECT status FROM pis WHERE id=?", (pid,), "new")
            if st in ("new", "error"):
                queue_enrich(pid)


def upsert_pi(name: str, inst: dict | None, org: str = "", email: str = "", homepage: str = "",
              prefix: str = "", watch: bool = False, note: str = "") -> int:
    key = norm_name(name)
    iid = (inst or {}).get("id", "")
    row = db.one("SELECT * FROM pis WHERE name_key=? AND institution_id=?", (key, iid))
    if not row and iid:
        row = db.one("SELECT * FROM pis WHERE name_key=? AND institution_id=''", (key,))
    if not row:
        # 同姓 + 同单位 + 名字首字母一致（W. Immerzeel vs Walter Immerzeel）
        parts = key.split()
        if parts:
            for r in db.q("SELECT * FROM pis WHERE institution_id=? AND name_key LIKE ?", (iid, f"% {parts[-1]}")):
                rp = r["name_key"].split()
                if rp and rp[0][:1] == parts[0][:1]:
                    row = r
                    break
    t = now()
    if row:
        upd = {"updated_at": t}
        if email and not row["email"]:
            upd["email"] = email
        if homepage and not row["homepage"]:
            upd["homepage"] = homepage
        if prefix and not row["title_prefix"]:
            upd["title_prefix"] = prefix
        if iid and not row["institution_id"]:
            upd["institution_id"] = iid
            upd["institution"] = inst["name"]
            upd["country"] = inst["country"]
            upd["region"] = inst["region"]
        if len(name) > len(row["name"] or ""):
            upd["name"] = name
        if watch:
            upd["watch"] = 1
            if note:
                upd["watch_note"] = note
        db.update("pis", row["id"], upd)
        return row["id"]
    return db.insert("pis", {
        "name": name, "name_key": key, "title_prefix": prefix, "institution": (inst or {}).get("name") or org or "",
        "institution_id": iid, "country": (inst or {}).get("country", ""), "region": (inst or {}).get("region", ""),
        "email": email, "homepage": homepage, "orcid": "", "openalex_id": "", "candidates": jdump([]),
        "profile": jdump({}), "metrics": jdump({}), "fit_score": None, "fit_detail": jdump({}), "status": "new",
        "user_confirmed": 0, "watch": 1 if watch else 0, "watch_note": note, "watch_last": None, "lab_url": "",
        "lab_hash": "", "notes": "", "created_at": t, "updated_at": t, "enriched_at": None,
    })


def queue_enrich(pi_id: int) -> None:
    db.ex("UPDATE pis SET status='queued' WHERE id=? AND status IN ('new','error','not_found','ambiguous','enriched')",
          (pi_id,))
    _enrich_q.put(pi_id)


def _enrich_worker() -> None:
    from .enrich.profile import enrich_pi
    while True:
        pid = _enrich_q.get()
        try:
            enrich_pi(pid)
            for r in db.q("SELECT job_id FROM job_pis WHERE pi_id=?", (pid,)):
                rescore_job(r["job_id"])
            pi = db.one("SELECT * FROM pis WHERE id=?", (pid,))
            if pi and config.get("enrich.homepage_search", True) and not pi["homepage"] and bridge().connected():
                inst = pi["institution"] or ""
                q = f"\"{pi['name']}\" {inst} (group OR lab OR homepage OR people)"
                eng = config.get("search.engine", "google")
                bridge().enqueue(build_query_url(eng, q), "pi_home", executor="browser", priority=30,
                                 meta={"pi_id": pid, "query": q})
        except Exception as e:
            log().exception("enrich failed %s", pid)
            db.ex("UPDATE pis SET status='error', updated_at=? WHERE id=?", (now(), pid))
            db.add_log("error", "enrich", f"PI #{pid} 画像失败：{type(e).__name__}: {e}")
        finally:
            time.sleep(0.5)


def _handle_pi_home(task: dict, page: dict, meta: dict) -> None:
    pi = db.one("SELECT * FROM pis WHERE id=?", (meta.get("pi_id"),))
    if not pi:
        return
    sp = parse_serp(page)
    inst = institutions.get(pi["institution_id"])
    sur = norm_name(pi["name"]).split()[-1] if pi["name"] else ""
    best = None
    for r in sp["results"]:
        h = host_of(r["url"])
        sc = 0
        if inst and any(h.endswith(d) for d in inst["domains"]):
            sc += 3
        if sur and sur in norm_name(r["title"]):
            sc += 2
        if re.search(r"(scholar\.google|researchgate|linkedin|orcid\.org|wikipedia|twitter|x\.com|facebook)", h):
            sc -= 2
        if re.search(r"(group|lab|people|staff|profile|homepage|research|team)", r["url"] + r["title"], re.I):
            sc += 1
        if sc >= 4 and (not best or sc > best[0]):
            best = (sc, r)
    if best:
        db.update("pis", pi["id"], {"homepage": best[1]["url"], "updated_at": now()})
        bridge().enqueue(best[1]["url"], "pi_page", priority=31, meta={"pi_id": pi["id"]})
        _summ(task, f"找到主页：{best[1]['url'][:100]}")
    else:
        _summ(task, "未找到可靠主页")


_OPENINGS = re.compile(r"(open positions?|vacanc(?:y|ies)|we are (?:hiring|recruiting|looking for)|join (?:us|our (?:team|group|lab))|"
                       r"postdoc(?:toral)? (?:position|opening|opportunit)|prospective (?:students|postdocs))", re.I)


def _handle_pi_page(task: dict, page: dict, meta: dict) -> None:
    from .parsing.html import main_text_from_soup, soup_of
    pi = db.one("SELECT * FROM pis WHERE id=?", (meta.get("pi_id"),))
    if not pi:
        return
    txt = main_text_from_soup(soup_of(page.get("html") or "")) if page.get("html") else (page.get("text") or "")
    prof = jload(pi["profile"], {}) or {}
    m = re.search(r"(research (?:interests?|focus|areas?)|about (?:me|the group|us)|our research)", txt, re.I)
    excerpt = txt[m.start():m.start() + 1200] if m else txt[:1200]
    prof["homepage_excerpt"] = one_line(excerpt, 1200)
    prof["homepage_openings"] = [one_line(txt[max(0, x.start() - 120):x.end() + 200], 360)
                                 for x in list(_OPENINGS.finditer(txt))[:3]]
    prof["homepage_url"] = page.get("final_url")
    db.update("pis", pi["id"], {"profile": jdump(prof), "updated_at": now()})
    if not pi["lab_url"]:
        db.update("pis", pi["id"], {"lab_url": page.get("final_url") or task["url"],
                                    "lab_hash": sha1(re.sub(r"\s+", " ", txt))[:16]})
    _summ(task, "主页摘录已保存" + ("（提到招人）" if prof["homepage_openings"] else ""))


def _handle_lab_page(task: dict, page: dict, meta: dict) -> None:
    pi = db.one("SELECT * FROM pis WHERE id=?", (meta.get("pi_id"),))
    if not pi:
        return
    txt = page.get("text") or ""
    h = sha1(re.sub(r"\s+", " ", txt))[:16]
    if pi["lab_hash"] and h != pi["lab_hash"]:
        hits = [one_line(txt[max(0, x.start() - 100):x.end() + 200], 300) for x in list(_OPENINGS.finditer(txt))[:2]]
        db.insert("watch_events", {"pi_id": pi["id"], "ts": now(), "kind": "lab_changed", "url": task["url"],
                                   "title": "课题组主页内容有变化", "snippet": " … ".join(hits)[:600], "job_id": None,
                                   "seen": 0}, or_ignore=True)
    db.update("pis", pi["id"], {"lab_hash": h})


def _handle_watch(task: dict, page: dict, meta: dict) -> None:
    sp = parse_serp(page)
    pid = meta.get("pi_id")
    pi = db.one("SELECT * FROM pis WHERE id=?", (pid,))
    if not pi:
        return
    sur = norm_name(pi["name"]).split()[-1] if pi["name"] else ""
    n = 0
    for r in sp["results"]:
        text = r["title"] + " " + r["snippet"]
        if sur and sur not in norm_name(text) and sur not in r["url"].lower():
            continue
        if not _SERP_JOBISH.search(text):
            continue
        new = db.insert("watch_events", {"pi_id": pid, "ts": now(), "kind": "search_hit", "url": r["url"],
                                         "title": r["title"][:300], "snippet": r["snippet"][:600], "job_id": None,
                                         "seen": 0}, or_ignore=True)
        if new:
            n += 1
            _process_candidate({"url": r["url"], "title": r["title"], "snippet": r["snippet"]},
                               {**meta, "watch_pi": pid, "depth": 0}, task)
    _summ(task, f"关注 {pi['name']}：新线索 {n} 条")


# ================================================================== 评分
def rescore_job(job_id: int) -> None:
    job = db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        return
    fits = [r["fit_score"] for r in db.q(
        "SELECT p.fit_score FROM job_pis jp JOIN pis p ON p.id=jp.pi_id WHERE jp.job_id=? AND p.fit_score IS NOT NULL "
        "AND jp.role IN ('pi','co_pi','contact')", (job_id,))]
    prof = jload(job.get("extra"), {}).get("profile_score")
    if prof is None:
        prof = classify.profile_match(job["title"] or "", job["description"] or "")["score"]
    score, detail = scoring.job_score(job, fits, prof)
    db.update("jobs", job_id, {"score": score, "score_detail": jdump(detail)})


def rescore_all() -> int:
    ids = [r["id"] for r in db.q("SELECT id FROM jobs")]
    for i in ids:
        rescore_job(i)
    return len(ids)


def reclassify_all() -> int:
    """修改关键词/权重后，用已保存的正文重新分类与评分（不重新抓取）。"""
    n = 0
    for j in db.q("SELECT id, title, description FROM jobs"):
        ta = classify.topic_analysis(j["title"] or "", j["description"] or "")
        pt = classify.position_type(j["title"] or "", j["description"] or "")
        pm = classify.profile_match(j["title"] or "", j["description"] or "")
        row = db.one("SELECT extra FROM jobs WHERE id=?", (j["id"],))
        extra = jload(row["extra"], {}) if row else {}
        extra["profile_score"] = pm["score"]
        db.update("jobs", j["id"], {"relevance": ta["label"], "topic_score": ta["score"], "matched": jdump(ta["matched"]),
                                    "excluded_reason": ta["reason"], "position_type": pt["type"],
                                    "profile_hits": jdump(pm["hits"]), "extra": jdump(extra)})
        rescore_job(j["id"])
        n += 1
    return n


def _llm_summary(job_id: int) -> None:
    from . import llm
    job = db.one("SELECT title, description FROM jobs WHERE id=?", (job_id,))
    if not job or not job["description"]:
        return
    s = llm.summarize_job(job["title"], job["description"])
    if s:
        db.update("jobs", job_id, {"summary_zh": s})


# ================================================================== 后台线程
def _direct_worker(idx: int) -> None:
    b = bridge()
    while True:
        task = b.next_task("direct", wait_s=10)
        if not task:
            continue
        try:
            _run_direct(task)
        except Exception as e:
            log().exception("direct task failed")
            b.complete(task["id"], {"ok": False, "error": f"{type(e).__name__}: {e}"})


def _run_direct(task: dict) -> None:
    b = bridge()
    opts = task.get("options") or {}
    r = fetch(task["url"], accept=opts.get("accept", "text/html,application/xhtml+xml,*/*;q=0.8"))
    can_browser = task["purpose"] not in ("api",)
    if not r.get("ok"):
        if can_browser and task["kind"] == "page":
            b.convert_to_browser(task["id"], r.get("error", "")[:80])
            return
        b.complete(task["id"], {"ok": False, "error": r.get("error")})
        return
    status = r.get("status") or 0
    if task["kind"] == "fetch":
        if status >= 400:
            b.complete(task["id"], {"ok": False, "error": f"HTTP {status}"})
            return
        b.complete(task["id"], {"ok": True, "text": r.get("text", ""), "bytes_b64": r.get("bytes_b64"),
                                "status": status, "final_url": r.get("final_url")})
        return
    if r.get("bytes_b64"):
        b.complete(task["id"], {"ok": True, "bytes_b64": r["bytes_b64"], "status": status,
                                "final_url": r.get("final_url")})
        return
    page = page_from_html(task["url"], r.get("text", ""), r.get("final_url"), status)
    bl = page["blockers"]
    if status == 404 or status == 410:
        if task["purpose"] == "detail" and (task.get("meta") or {}).get("job_id"):
            db.ex("UPDATE jobs SET is_closed=1, last_fetched=? WHERE id=?", (now(), task["meta"]["job_id"]))
        b.complete(task["id"], {"ok": False, "error": f"HTTP {status}"})
        return
    if (bl.get("captcha") or bl.get("js_shell") or bl.get("blocked")) and can_browser:
        b.convert_to_browser(task["id"], bl.get("reason") or f"HTTP {status}")
        return
    page["ok"] = True
    b.complete(task["id"], page)


def _maintenance() -> None:
    b = bridge()
    while True:
        time.sleep(20)
        try:
            b.requeue_stale()
            for c in db.q("SELECT id FROM campaigns WHERE state='running'"):
                left = db.val("SELECT COUNT(*) FROM tasks WHERE campaign_id=? AND state IN ('pending','running','waiting_user')",
                              (c["id"],), 0)
                if left == 0:
                    st = {r["state"]: r["n"] for r in db.q("SELECT state, COUNT(*) n FROM tasks WHERE campaign_id=? "
                                                           "GROUP BY state", (c["id"],))}
                    old = jload(db.val("SELECT stats FROM campaigns WHERE id=?", (c["id"],)), {}) or {}
                    old["tasks"] = st
                    db.update("campaigns", c["id"], {"state": "done", "finished_at": now(), "stats": jdump(old)})
                    db.add_log("info", "campaign", f"采集计划 #{c['id']} 完成：{st}")
            db.prune_logs()
        except Exception:
            log().exception("maintenance")


_started = False


def start_background() -> None:
    global _started
    if _started:
        return
    _started = True
    b = bridge()
    b.handler = handle_result
    b.reset_running_on_start()
    for i in range(int(config.get("rate.direct_workers", 4))):
        threading.Thread(target=_direct_worker, args=(i,), daemon=True, name=f"direct-{i}").start()
    threading.Thread(target=_enrich_worker, daemon=True, name="enrich").start()
    threading.Thread(target=_maintenance, daemon=True, name="maint").start()
    # 未完成的画像重新排队
    for r in db.q("SELECT id FROM pis WHERE status='queued'"):
        _enrich_q.put(r["id"])


def import_watch_seed() -> int:
    import os
    if db.get_meta("watch_seed_imported") or os.environ.get("PF_NO_SEED"):
        return 0
    p = paths.RES_DIR / "watchlist_seed.json"
    n = 0
    if p.exists():
        data = json.loads(p.read_text(encoding="utf-8"))
        for it in data.get("pis", []):
            inst = institutions.by_name(it.get("institution", ""))
            pid = upsert_pi(it["name"], inst, it.get("institution", ""), watch=True, note=it.get("note", ""))
            queue_enrich(pid)
            n += 1
    db.set_meta("watch_seed_imported", True)
    return n
