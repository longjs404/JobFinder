"""本地 Web 服务：界面 + API + Chrome 扩展桥接。只监听 127.0.0.1。"""
from __future__ import annotations

import gzip
import os
import re
import threading
import time
from datetime import date

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from . import VERSION, classify, config, db, exporters, institutions, llm, paths, pipeline, scheduler
from .bridge import bridge
from .enrich import profile as pi_profile
from .util import canonical_url, jdump, jload, now

from . import console, engine, work

app = FastAPI(title="JobFinder", version=VERSION)
app.include_router(work.router)
app.include_router(console.router)


# ------------------------------------------------------------------ 安全
@app.middleware("http")
async def guard(request: Request, call_next):
    host = (request.headers.get("host") or "").split(":")[0]
    if host not in ("127.0.0.1", "localhost"):
        return PlainTextResponse("forbidden host", status_code=403)
    if request.method not in ("GET", "HEAD"):
        origin = request.headers.get("origin") or ""
        port = str(config.get("server.port", 8766))
        if origin and not (origin.startswith("chrome-extension://") or
                           origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")):
            return PlainTextResponse("forbidden origin", status_code=403)
        if request.headers.get("x-pf") != "1":
            return PlainTextResponse("missing header", status_code=403)
    return await call_next(request)


@app.on_event("startup")
def _startup():
    db.init()
    work.register()
    try:
        engine.start()
    except OSError:
        db.add_log("warn", "linkhub", "本机模型不可用，可检查便携模型目录")
    institutions.load()
    n = pipeline.import_watch_seed()
    if n:
        db.add_log("info", "watch", f"已导入 {n} 位关注 PI，正在后台生成画像")
    pipeline.start_background()
    scheduler.start()
    db.add_log("info", "server", f"JobFinder {VERSION} 已启动")


app.mount("/static", StaticFiles(directory=str(paths.WEB_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
def index():
    if (paths.ROOT/'JobFinder.exe').is_file() and (paths.WEB_DIR/'jobs.dart.js').is_file():
        return FileResponse(paths.WEB_DIR/'career.html', headers={'Cache-Control':'no-store'})
    return classic()


@app.post('/api/discovery')
def discovery(body: dict = Body(...)):
    import subprocess,json
    if any(not isinstance(body.get(k,''),str) or len(body.get(k,''))>160 for k in ('q','place','lane','scope','sort')):
        raise HTTPException(400,'检索条件过长')
    if body.get('lane') not in ('postdoc','faculty','other') or not isinstance(body.get('page',0),int):
        raise HTTPException(400,'请选择检索方向')
    try:
        proc=subprocess.run([str(paths.ROOT/'JobFinder.exe'),'--search',str(paths.DB_PATH)],
             input=json.dumps(body).encode(),capture_output=True,timeout=25,check=True,
             creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        return JSONResponse(json.loads(proc.stdout), headers={'Cache-Control':'no-store'})
    except (OSError,subprocess.SubprocessError,ValueError):
        raise HTTPException(503,'Dart 检索未完成，可使用原有采集页并检查便携包') from None


@app.get('/classic', response_class=HTMLResponse)
def classic():
    return FileResponse(str(paths.WEB_DIR / "index.html"), headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------ 扩展桥接
@app.post("/api/bridge/hello")
def bridge_hello(body: dict = Body(default={})):
    b = bridge()
    b.touch_client(body.get("client_id", "ext"), body)
    if not db.get_meta("ext_seen"):
        db.set_meta("ext_seen", now())
        db.add_log("info", "bridge", "Chrome 扩展已连接")
    return {"ok": True, "server_version": VERSION, "config": {
        "concurrency": int(config.get("rate.browser_concurrency", 1)),
        "page_timeout_s": int(config.get("rate.page_timeout_s", 45)),
        "captcha_timeout_s": int(config.get("rate.captcha_timeout_s", 900)),
        "settle_ms": int(config.get("rate.settle_ms", 2000)),
    }}


@app.post("/api/bridge/next")
def bridge_next(body: dict = Body(default={})):
    b = bridge()
    cid = body.get("client_id", "ext")
    b.touch_client(cid, body)
    wait = max(0.0, min(25.0, float(body.get("wait", 20))))
    task = b.next_task("browser", wait_s=wait, client_id=cid)
    b.touch_client(cid)
    if not task:
        return {"task": None}
    opts = dict(task.get("options") or {})
    opts.setdefault("settle_ms", int(config.get("rate.settle_ms", 2000)))
    opts.setdefault("timeout_s", int(config.get("rate.page_timeout_s", 45)))
    opts.setdefault("captcha_timeout_s", int(config.get("rate.captcha_timeout_s", 900)))
    opts["capture_html"] = task["purpose"] not in ("api",)
    return {"task": {"id": task["id"], "url": task["url"], "kind": task["kind"], "purpose": task["purpose"],
                     "options": opts}}


@app.post("/api/bridge/status")
def bridge_status(body: dict = Body(...)):
    b = bridge()
    b.touch_client(body.get("client_id", "ext"))
    ctl = b.status(int(body["task_id"]), body.get("state", ""), body.get("detail", ""), body.get("url", ""))
    return {"control": ctl}


@app.post("/api/bridge/result")
def bridge_result(body: dict = Body(...)):
    b = bridge()
    b.touch_client(body.get("client_id", "ext"))
    tid = int(body.pop("task_id"))
    body.pop("client_id", None)
    b.complete(tid, body)
    return {"ok": True}


@app.post("/api/bridge/manual")
def bridge_manual(body: dict = Body(...)):
    """扩展弹窗里的“收录当前页面”。"""
    page = body.get("page") or {}
    if not page.get("url"):
        raise HTTPException(400, "缺少页面")
    from .parsing.detail import extract_job
    ex = extract_job(page, {"is_board": pipeline.is_board_url(page.get("final_url") or page["url"])})
    if db.get_meta("work_mode") == "other":
        return work.capture(ex)
    meta = {"source": "manual", "source_name": "手动收录"}
    jid = pipeline.upsert_job(ex, page, meta, None)
    db.add_log("info", "manual", f"手动收录岗位 #{jid}：{ex['title'][:80]}")
    return {"ok": True, "job_id": jid, "title": ex["title"], "people": [p["name"] for p in ex["people"]],
            "relevance": ex["topic"]["label"], "position": ex["position"]["type"]}


# ------------------------------------------------------------------ 总览
@app.get("/api/overview")
def overview():
    b = bridge()
    st = b.stats()
    counts = {r["relevance"] or "": r["n"] for r in db.q(
        "SELECT relevance, COUNT(*) n FROM jobs WHERE position_type IN ('postdoc','researcher','unknown') "
        "GROUP BY relevance")}
    today = date.today().isoformat()
    upcoming = db.q("SELECT id, title, org_name, deadline, score FROM jobs WHERE deadline>=? AND deadline<=date('now','+21 day') "
                    "AND relevance IN ('core','related') AND position_type IN ('postdoc','researcher','unknown') "
                    "AND is_closed=0 ORDER BY deadline LIMIT 12", (today,))
    new7 = db.val("SELECT COUNT(*) FROM jobs WHERE first_seen>? AND relevance IN ('core','related') "
                  "AND position_type IN ('postdoc','researcher','unknown')", (now() - 7 * 86400,), 0)
    top = db.q("SELECT id, title, org_name, score, deadline, relevance FROM jobs WHERE relevance IN ('core','related') "
               "AND position_type IN ('postdoc','researcher','unknown') AND is_closed=0 AND (deadline='' OR deadline>=?) "
               "ORDER BY score DESC LIMIT 8", (today,))
    camps = db.q("SELECT * FROM campaigns ORDER BY id DESC LIMIT 6")
    for c in camps:
        c["stats"] = jload(c["stats"], {})
        c["left"] = db.val("SELECT COUNT(*) FROM tasks WHERE campaign_id=? AND state IN ('pending','running','waiting_user')",
                           (c["id"],), 0)
        c["done"] = db.val("SELECT COUNT(*) FROM tasks WHERE campaign_id=? AND state IN ('done','failed','skipped','cancelled')",
                           (c["id"],), 0)
    flow_rows = db.q("SELECT date(first_seen, 'unixepoch', 'localtime') d, "
                     "SUM(CASE WHEN relevance IN ('core','related') THEN 1 ELSE 0 END) rel, COUNT(*) n FROM jobs "
                     "WHERE first_seen>=? AND position_type IN ('postdoc','researcher','unknown') GROUP BY d",
                     (now() - 21 * 86400,))
    fm = {r["d"]: r for r in flow_rows}
    from datetime import timedelta
    flow = []
    for i in range(20, -1, -1):
        d = (date.today() - timedelta(days=i)).isoformat()
        flow.append({"date": d, "relevant": (fm.get(d) or {}).get("rel", 0) or 0, "all": (fm.get(d) or {}).get("n", 0) or 0})
    return {
        "flow": flow, "ever_connected": bool(db.get_meta("ext_seen")),
        "version": VERSION, "bridge": st, "jobs_by_relevance": counts,
        "jobs_total": db.val("SELECT COUNT(*) FROM jobs", (), 0), "new_7d": new7,
        "pis_total": db.val("SELECT COUNT(*) FROM pis", (), 0),
        "pis_enriched": db.val("SELECT COUNT(*) FROM pis WHERE status='enriched'", (), 0),
        "pis_queued": db.val("SELECT COUNT(*) FROM pis WHERE status='queued'", (), 0),
        "watch_unseen": db.val("SELECT COUNT(*) FROM watch_events WHERE seen=0", (), 0),
        "upcoming": upcoming, "top": top, "campaigns": camps,
        "logs": db.recent_logs(15), "llm": llm.enabled(),
        "schedule": {"enabled": config.get("schedule.enabled"), "time": config.get("schedule.time"),
                     "last": db.get_meta("schedule_last_date", "")},
    }


@app.get("/api/logs")
def logs(since_id: int = 0, limit: int = 200):
    return db.recent_logs(limit, since_id)


# ------------------------------------------------------------------ 采集计划 / 任务
@app.post("/api/campaign")
def campaign(body: dict = Body(...)):
    kind = body.get("kind", "boards")
    if kind not in ("full", "boards", "linkedin", "institutions", "ats", "watchlist", "search", "refresh"):
        raise HTTPException(400, "未知类型")
    return pipeline.start_campaign(kind, body.get("params") or {})


@app.get("/api/campaigns")
def campaigns():
    rows = db.q("SELECT * FROM campaigns ORDER BY id DESC LIMIT 50")
    for c in rows:
        c["stats"] = jload(c["stats"], {})
    return rows


@app.get("/api/tasks")
def tasks(state: str = "", purpose: str = "", limit: int = 200):
    sql = "SELECT id, campaign_id, executor, kind, url, purpose, priority, state, attempts, error, status_detail, " \
          "result_summary, created_at, started_at, finished_at FROM tasks WHERE 1=1"
    p: list = []
    if state:
        sql += f" AND state IN ({','.join('?' * len(state.split(',')))})"
        p += state.split(",")
    if purpose:
        sql += " AND purpose=?"
        p.append(purpose)
    sql += " ORDER BY CASE state WHEN 'waiting_user' THEN 0 WHEN 'running' THEN 1 WHEN 'pending' THEN 2 ELSE 3 END, " \
           "COALESCE(finished_at, created_at) DESC LIMIT ?"
    p.append(min(limit, 1000))
    return db.q(sql, p)


@app.post("/api/fetch_url")
def fetch_url(body: dict = Body(...)):
    """手动添加网址：岗位页（detail）或招聘列表页（listing）。"""
    url = (body.get("url") or "").strip()
    if not url.startswith("http"):
        raise HTTPException(400, "请输入以 http 开头的网址")
    purpose = body.get("purpose") if body.get("purpose") in ("detail", "listing") else "detail"
    ex = body.get("executor") if body.get("executor") in ("browser", "direct") else "auto"
    meta = {"source": "manual_url", "source_name": "手动添加", "page": 1, "max_pages": 2,
            "board": pipeline.is_board_url(url)}
    tid = bridge().enqueue(url, purpose, executor=ex, priority=92, meta=meta, options={"settle_ms": 2500})
    return {"task_id": tid}


@app.post("/api/tasks/{tid}/skip")
def task_skip(tid: int):
    bridge().skip(tid)
    return {"ok": True}


@app.post("/api/tasks/retry_failed")
def task_retry():
    return {"retried": bridge().retry_failed()}


@app.post("/api/tasks/cancel_pending")
def task_cancel(body: dict = Body(default={})):
    return {"cancelled": bridge().cancel_pending(body.get("campaign_id"), body.get("purpose"))}


@app.post("/api/tasks/clear_finished")
def task_clear():
    n = db.ex("DELETE FROM tasks WHERE state IN ('done','failed','skipped','cancelled') AND finished_at < ?",
              (now() - 3600,))
    return {"deleted": n}


@app.post("/api/pause")
def pause(body: dict = Body(...)):
    bridge().set_paused(bool(body.get("paused")))
    return {"paused": bridge().paused}


# ------------------------------------------------------------------ 岗位
def _tier_inst_ids(tiers: list[str]) -> tuple[list[str], bool]:
    ids = [r["id"] for r in institutions.load()["rows"] if institutions.tier(r) in tiers]
    return ids, "unknown" in tiers


@app.get("/api/jobs")
def jobs(q: str = "", relevance: str = "core,related,edge", ptypes: str = "", regions: str = "", tiers: str = "",
         status: str = "", starred: int = 0, hide_expired: int = 1, hide_closed: int = 1, has_pi: int = 0,
         min_score: float = 0, days: int = 0, deadline_within: int = 0, sort: str = "score", page: int = 1,
         page_size: int = 50, source: str = "", include_stub: int = 1):
    where, p = ["1=1"], []
    if relevance:
        rs = relevance.split(",")
        where.append(f"relevance IN ({','.join('?' * len(rs))})")
        p += rs
    pts = ptypes.split(",") if ptypes else (config.get("scope.visible_position_types") or ["postdoc", "researcher", "unknown"])
    where.append(f"position_type IN ({','.join('?' * len(pts))})")
    p += pts
    if regions:
        rg = regions.split(",")
        where.append(f"(region IN ({','.join('?' * len(rg))})" + (" OR region=''" if "unknown" in rg else "") + ")")
        p += rg
    if tiers:
        ids, unk = _tier_inst_ids(tiers.split(","))
        cond = []
        if ids:
            cond.append(f"institution_id IN ({','.join('?' * len(ids))})")
            p += ids
        if unk:
            cond.append("institution_id=''")
        where.append("(" + (" OR ".join(cond) or "0") + ")")
    if status:
        ss = status.split(",")
        where.append(f"status IN ({','.join('?' * len(ss))})")
        p += ss
    if starred:
        where.append("starred=1")
    if hide_expired:
        where.append("(deadline='' OR deadline>=date('now'))")
    if hide_closed:
        where.append("is_closed=0")
    if not include_stub:
        where.append("is_stub=0")
    if has_pi:
        where.append("EXISTS (SELECT 1 FROM job_pis jp WHERE jp.job_id=jobs.id AND jp.role IN ('pi','co_pi','contact'))")
    if min_score:
        where.append("score>=?")
        p.append(min_score)
    if days:
        where.append("first_seen>=?")
        p.append(now() - days * 86400)
    if deadline_within:
        where.append("deadline!='' AND deadline<=date('now', ?)")
        p.append(f"+{int(deadline_within)} day")
    if source:
        where.append("sources LIKE ?")
        p.append(f"%{source}%")
    if q:
        where.append("(title LIKE ? OR org_name LIKE ? OR description LIKE ? OR department LIKE ? OR "
                     "EXISTS (SELECT 1 FROM job_pis jp JOIN pis pp ON pp.id=jp.pi_id WHERE jp.job_id=jobs.id AND pp.name LIKE ?))")
        p += [f"%{q}%"] * 5
    order = {"score": "score DESC, first_seen DESC", "deadline": "CASE WHEN deadline='' THEN 1 ELSE 0 END, deadline ASC",
             "new": "first_seen DESC", "title": "title COLLATE NOCASE"}.get(sort, "score DESC")
    w = " AND ".join(where)
    total = db.val(f"SELECT COUNT(*) FROM jobs WHERE {w}", p, 0)
    page_size = max(10, min(200, page_size))
    rows = db.q(f"SELECT id, title, org_name, institution_id, country, region, department, position_type, relevance, "
                f"topic_score, score, deadline, deadline_kind, deadline_text, status, starred, is_stub, is_closed, "
                f"first_seen, url, sources, matched, excluded_reason, profile_hits, duration FROM jobs WHERE {w} "
                f"ORDER BY {order} LIMIT ? OFFSET ?", p + [page_size, (max(1, page) - 1) * page_size])
    ids = [r["id"] for r in rows]
    pis = {}
    if ids:
        for r in db.q(f"SELECT jp.job_id, jp.role, jp.confidence, p.id pi_id, p.name, p.fit_score, p.status, p.watch "
                      f"FROM job_pis jp JOIN pis p ON p.id=jp.pi_id WHERE jp.job_id IN ({','.join('?' * len(ids))}) "
                      f"AND jp.role IN ('pi','co_pi','contact') ORDER BY jp.confidence DESC", ids):
            pis.setdefault(r["job_id"], []).append(r)
    for r in rows:
        inst = institutions.get(r["institution_id"])
        r["tier"] = institutions.tier(inst)
        r["tier_label"] = institutions.TIER_LABELS.get(r["tier"])
        r["qs"] = (inst or {}).get("qs")
        r["inst_name"] = (inst or {}).get("name", "")
        r["pis"] = pis.get(r["id"], [])[:4]
        r["sources"] = jload(r["sources"], [])
        m = jload(r["matched"], [])
        r["tags"] = [t for g in m if g.get("positive") and g["group"] in ("hydro", "cryo", "ml") for t in g["terms"][:2]][:5]
        r["neg_tags"] = [t for g in m if not g.get("positive") for t in g["terms"][:2]][:3]
        r.pop("matched", None)
        r["profile_hits"] = jload(r["profile_hits"], [])[:6]
        try:
            r["days_left"] = (date.fromisoformat(r["deadline"][:10]) - date.today()).days if r["deadline"] else None
        except ValueError:
            r["days_left"] = None
    return {"total": total, "page": page, "page_size": page_size, "items": rows}


@app.get("/api/jobs/{jid}")
def job_detail(jid: int):
    j = db.one("SELECT * FROM jobs WHERE id=?", (jid,))
    if not j:
        raise HTTPException(404)
    for c in ("matched", "sources", "score_detail", "extra", "profile_hits"):
        j[c] = jload(j[c], {} if c in ("score_detail", "extra") else [])
    inst = institutions.get(j["institution_id"])
    j["institution"] = inst
    j["tier_label"] = institutions.TIER_LABELS.get(institutions.tier(inst))
    j["source_links"] = db.q("SELECT url, source, title, snippet, first_seen FROM job_sources WHERE job_id=? "
                             "ORDER BY first_seen", (jid,))
    j["pis"] = []
    for r in db.q("SELECT jp.role, jp.confidence, jp.evidence, p.* FROM job_pis jp JOIN pis p ON p.id=jp.pi_id "
                  "WHERE jp.job_id=? ORDER BY CASE jp.role WHEN 'pi' THEN 0 WHEN 'co_pi' THEN 1 WHEN 'contact' THEN 2 ELSE 3 END, "
                  "jp.confidence DESC", (jid,)):
        m = jload(r["metrics"], {}) or {}
        j["pis"].append({
            "id": r["id"], "name": r["name"], "prefix": r["title_prefix"], "role": r["role"],
            "confidence": r["confidence"], "evidence": jload(r["evidence"], []), "email": r["email"],
            "institution": r["institution"], "status": r["status"], "fit_score": r["fit_score"],
            "h_index": m.get("h_index"), "cns": (m.get("cns") or {}).get("senior"), "has_erc": m.get("has_erc"),
            "hats": [h["label"] for h in m.get("hats", [])][:4], "watch": r["watch"],
        })
    j["position_label"] = classify.POSITION_LABELS.get(j["position_type"])
    j["relevance_label"] = classify.RELEVANCE_LABELS.get(j["relevance"])
    j["archive"] = f"/archive/{j['html_path']}" if j.get("html_path") else ""
    try:
        j["days_left"] = (date.fromisoformat(j["deadline"][:10]) - date.today()).days if j["deadline"] else None
    except ValueError:
        j["days_left"] = None
    return j


@app.post("/api/jobs/{jid}")
def job_update(jid: int, body: dict = Body(...)):
    fields = {k: body[k] for k in ("status", "starred", "notes", "relevance", "position_type", "deadline") if k in body}
    if "starred" in fields:
        fields["starred"] = 1 if fields["starred"] else 0
    db.update("jobs", jid, fields)
    if {"relevance", "position_type", "deadline"} & set(fields):
        pipeline.rescore_job(jid)
    return {"ok": True}


@app.post("/api/jobs/{jid}/refetch")
def job_refetch(jid: int):
    j = db.one("SELECT url FROM jobs WHERE id=?", (jid,))
    if not j:
        raise HTTPException(404)
    tid = bridge().enqueue(j["url"], "detail", priority=88, meta={"job_id": jid, "refresh": True})
    return {"task_id": tid}


@app.post("/api/jobs/{jid}/summary")
def job_summary(jid: int):
    j = db.one("SELECT title, description FROM jobs WHERE id=?", (jid,))
    if not j:
        raise HTTPException(404)
    if not llm.enabled():
        raise HTTPException(400, "请先在设置中配置大模型")
    s = llm.summarize_job(j["title"], j["description"])
    db.update("jobs", jid, {"summary_zh": s})
    return {"summary": s}


@app.delete("/api/jobs/{jid}")
def job_delete(jid: int):
    db.ex("DELETE FROM jobs WHERE id=?", (jid,))
    db.ex("DELETE FROM job_sources WHERE job_id=?", (jid,))
    db.ex("DELETE FROM job_pis WHERE job_id=?", (jid,))
    return {"ok": True}


_SCRIPT = re.compile(r"<script\b.*?</script\s*>", re.I | re.S)
_ON = re.compile(r"\son[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.I)


@app.get("/archive/{name}")
def archive(name: str):
    if not re.fullmatch(r"[a-f0-9]{8,40}\.html\.gz", name):
        raise HTTPException(404)
    p = paths.PAGES_DIR / name
    if not p.exists():
        raise HTTPException(404)
    html = gzip.decompress(p.read_bytes()).decode("utf-8", "ignore")
    row = db.one("SELECT url, fetched_at FROM pages WHERE html_path=? ORDER BY fetched_at DESC", (name,))
    html = _ON.sub("", _SCRIPT.sub("", html))
    banner = (f'<div style="position:sticky;top:0;z-index:2147483647;background:#fff7d6;border-bottom:1px solid #e5c100;'
              f'padding:6px 12px;font:13px sans-serif;color:#333">JobFinder 存档 · 抓取于 '
              f'{time.strftime("%Y-%m-%d %H:%M", time.localtime(row["fetched_at"])) if row else ""} · 原址 '
              f'<a href="{(row or {}).get("url", "")}" target="_blank">{(row or {}).get("url", "")[:120]}</a></div>')
    base = f'<base href="{(row or {}).get("url", "")}">' if row else ""
    html = re.sub(r"(<head[^>]*>)", r"\1" + base, html, count=1, flags=re.I) if "<head" in html.lower() else base + html
    html = re.sub(r"(<body[^>]*>)", r"\1" + banner, html, count=1, flags=re.I) if "<body" in html.lower() else banner + html
    return HTMLResponse(html, headers={"Content-Security-Policy": "script-src 'none'; object-src 'none'; frame-src 'none'"})


# ------------------------------------------------------------------ PI
def _pi_summary(p: dict) -> dict:
    m = jload(p.get("metrics"), {}) or {}
    inst = institutions.get(p.get("institution_id") or "")
    return {
        "id": p["id"], "name": p["name"], "prefix": p.get("title_prefix"), "institution": p.get("institution"),
        "country": p.get("country"), "region": p.get("region"), "tier_label": institutions.TIER_LABELS.get(institutions.tier(inst)),
        "fit_score": p.get("fit_score"), "status": p.get("status"), "watch": p.get("watch"),
        "h_index": m.get("h_index"), "works_last3": m.get("works_last3"),
        "cns_total": (m.get("cns") or {}).get("total"), "cns_senior": (m.get("cns") or {}).get("senior"),
        "has_erc": m.get("has_erc"), "hats": [f"{h['label']}" for h in m.get("hats", [])][:4],
        "ml": m.get("ml_works_6y"), "cryo": m.get("cryo_works_6y"), "meteo_dominant": m.get("meteo_dominant"),
        "n_jobs": p.get("n_jobs", 0), "email": p.get("email"), "homepage": p.get("homepage"),
    }


@app.get("/api/pis")
def pis(q: str = "", watch: int = 0, status: str = "", sort: str = "fit", has_jobs: int = 0):
    where, p = ["1=1"], []
    if q:
        where.append("(name LIKE ? OR institution LIKE ?)")
        p += [f"%{q}%"] * 2
    if watch:
        where.append("watch=1")
    if status:
        where.append("status=?")
        p.append(status)
    if has_jobs:
        where.append("EXISTS (SELECT 1 FROM job_pis jp WHERE jp.pi_id=pis.id)")
    order = {"fit": "COALESCE(fit_score,-1) DESC", "name": "name COLLATE NOCASE", "new": "created_at DESC"}.get(sort, "fit_score DESC")
    rows = db.q(f"SELECT pis.*, (SELECT COUNT(*) FROM job_pis jp WHERE jp.pi_id=pis.id) n_jobs FROM pis "
                f"WHERE {' AND '.join(where)} ORDER BY {order} LIMIT 500", p)
    return [_pi_summary(r) for r in rows]


@app.get("/api/pis/{pid}")
def pi_detail(pid: int):
    p = db.one("SELECT * FROM pis WHERE id=?", (pid,))
    if not p:
        raise HTTPException(404)
    out = _pi_summary(p)
    out.update({
        "metrics": jload(p["metrics"], {}), "profile": jload(p["profile"], {}),
        "fit_detail": jload(p["fit_detail"], {}), "candidates": jload(p["candidates"], []),
        "orcid": p["orcid"], "openalex_id": p["openalex_id"], "notes": p["notes"], "lab_url": p["lab_url"],
        "watch_note": p["watch_note"], "user_confirmed": p["user_confirmed"],
        "jobs": db.q("SELECT j.id, j.title, j.org_name, j.deadline, j.score, j.relevance, j.first_seen, jp.role "
                     "FROM job_pis jp JOIN jobs j ON j.id=jp.job_id WHERE jp.pi_id=? ORDER BY j.first_seen DESC", (pid,)),
        "events": db.q("SELECT * FROM watch_events WHERE pi_id=? ORDER BY ts DESC LIMIT 30", (pid,)),
        "talking_points": pi_profile.talking_points(pid) if p["status"] == "enriched" else None,
        "scholar_url": "https://scholar.google.com/citations?view_op=search_authors&mauthors=" + (p["name"] or "").replace(" ", "+"),
    })
    return out


@app.post("/api/pis")
def pi_add(body: dict = Body(...)):
    name = (body.get("name") or "").strip()
    if len(name.split()) < 2:
        raise HTTPException(400, "请输入完整姓名（名 + 姓）")
    inst = institutions.by_name(body.get("institution", "")) if body.get("institution") else None
    pid = pipeline.upsert_pi(name, inst, body.get("institution", ""), watch=bool(body.get("watch", True)),
                             note=body.get("note", ""))
    pipeline.queue_enrich(pid)
    return {"id": pid}


@app.post("/api/pis/{pid}")
def pi_update(pid: int, body: dict = Body(...)):
    fields = {k: body[k] for k in ("watch", "notes", "lab_url", "watch_note", "email", "homepage") if k in body}
    if "watch" in fields:
        fields["watch"] = 1 if fields["watch"] else 0
    if "institution" in body:
        inst = institutions.by_name(body["institution"])
        fields.update({"institution": body["institution"], "institution_id": (inst or {}).get("id", ""),
                       "country": (inst or {}).get("country", ""), "region": (inst or {}).get("region", "")})
    fields["updated_at"] = now()
    db.update("pis", pid, fields)
    return {"ok": True}


@app.post("/api/pis/{pid}/enrich")
def pi_enrich(pid: int):
    pipeline.queue_enrich(pid)
    return {"ok": True}


@app.post("/api/pis/{pid}/choose")
def pi_choose(pid: int, body: dict = Body(...)):
    aid = body.get("openalex_id", "")
    if not re.fullmatch(r"A\d+", aid or ""):
        raise HTTPException(400, "无效 OpenAlex ID")
    db.update("pis", pid, {"openalex_id": aid, "user_confirmed": 1, "status": "queued"})
    threading.Thread(target=lambda: (pi_profile.enrich_pi(pid, aid),
                                     [pipeline.rescore_job(r["job_id"]) for r in
                                      db.q("SELECT job_id FROM job_pis WHERE pi_id=?", (pid,))]),
                     daemon=True).start()
    return {"ok": True}


@app.post("/api/pis/{pid}/email")
def pi_email(pid: int, body: dict = Body(default={})):
    if not llm.enabled():
        raise HTTPException(400, "请先在设置中配置大模型")
    tp = pi_profile.talking_points(pid)
    return {"draft": llm.draft_email(tp, body.get("job_title", ""))}


@app.delete("/api/pis/{pid}")
def pi_delete(pid: int):
    db.ex("DELETE FROM pis WHERE id=?", (pid,))
    db.ex("DELETE FROM job_pis WHERE pi_id=?", (pid,))
    db.ex("DELETE FROM watch_events WHERE pi_id=?", (pid,))
    return {"ok": True}


@app.get("/api/watch/events")
def watch_events(unseen: int = 0):
    sql = "SELECT w.*, p.name pi_name FROM watch_events w JOIN pis p ON p.id=w.pi_id"
    if unseen:
        sql += " WHERE w.seen=0"
    return db.q(sql + " ORDER BY w.ts DESC LIMIT 200")


@app.post("/api/watch/seen")
def watch_seen():
    return {"n": db.ex("UPDATE watch_events SET seen=1 WHERE seen=0")}


# ------------------------------------------------------------------ 数据源 / 院校
@app.get("/api/sources")
def sources():
    data = pipeline.load_sources()
    for b in data.get("boards", []):
        b["probe"] = db.get_meta(f"probe_{b['id']}")
        b["jobs"] = db.val("SELECT COUNT(*) FROM jobs WHERE sources LIKE ?", (f"%{b['name']}%",), 0)
    return data


@app.post("/api/sources")
def sources_save(body: dict = Body(...)):
    data = pipeline.load_sources()
    if "boards" in body:
        data["boards"] = [{k: v for k, v in b.items() if k not in ("probe", "jobs")} for b in body["boards"]]
    if "ats_sites" in body:
        data["ats_sites"] = body["ats_sites"]
    pipeline.save_sources(data)
    pipeline.BOARD_HOSTS.clear()
    return {"ok": True}


@app.post("/api/sources/add")
def sources_add(body: dict = Body(...)):
    name, url = (body.get("name") or "").strip(), (body.get("url") or "").strip()
    if not name or not url.startswith("http"):
        raise HTTPException(400, "请填写名称和以 http 开头的网址")
    data = pipeline.load_sources()
    bid = "custom_" + re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:30] + "_" + str(int(now()) % 100000)
    kind = "rss" if body.get("kind") == "rss" else "listing"
    data["boards"].append({"id": bid, "name": name, "kind": kind, "url": url,
                           "per_keyword": "{q}" in url, "max_pages": 2,
                           "executor": body.get("executor") if body.get("executor") in ("direct", "browser") else "auto",
                           "enabled": True, "verified": False})
    pipeline.save_sources(data)
    pipeline.BOARD_HOSTS.clear()
    return {"ok": True, "id": bid}


@app.delete("/api/sources/{bid}")
def sources_del(bid: str):
    data = pipeline.load_sources()
    data["boards"] = [b for b in data["boards"] if b["id"] != bid]
    pipeline.save_sources(data)
    return {"ok": True}


@app.post("/api/sources/{bid}/test")
def source_test(bid: str):
    return pipeline.test_source(bid)


@app.get("/api/institutions")
def insts(region: str = "", q: str = ""):
    out = []
    for r in institutions.load()["rows"]:
        if region and r["region"] != region:
            continue
        if q and q.lower() not in (r["name"] + " " + " ".join(r["aliases"])).lower():
            continue
        out.append({**r, "tier": institutions.tier(r), "tier_label": institutions.TIER_LABELS.get(institutions.tier(r)),
                    "jobs": db.val("SELECT COUNT(*) FROM jobs WHERE institution_id=? AND relevance IN ('core','related')",
                                   (r["id"],), 0)})
    return out


@app.post("/api/institutions/{iid}")
def inst_update(iid: str, body: dict = Body(...)):
    rows = institutions.load()["rows"]
    for r in rows:
        if r["id"] == iid:
            for k in ("enabled", "qs", "domains", "region", "note", "careers_url"):
                if k in body:
                    r[k] = body[k]
    institutions.save_rows(rows)
    return {"ok": True}


# ------------------------------------------------------------------ 设置 / 工具
@app.get("/api/config")
def get_config():
    c = config.all()
    return c


@app.post("/api/config")
def set_config(body: dict = Body(...)):
    return config.replace(body)


@app.post("/api/config/reset")
def reset_config():
    return config.reset()


@app.post("/api/reclassify")
def reclassify():
    threading.Thread(target=lambda: db.add_log("info", "classify", f"已重新分类 {pipeline.reclassify_all()} 个岗位"),
                     daemon=True).start()
    return {"ok": True}


@app.post("/api/llm/test")
def llm_test():
    return llm.test()


@app.get("/api/llm/presets")
def llm_presets():
    return llm.PRESETS


@app.get("/api/export/{kind}")
def export(kind: str, scope: str = "visible"):
    stamp = date.today().strftime("%Y%m%d")
    if kind == "jobs.csv":
        data, mt, fn = exporters.jobs_csv(scope != "all"), "text/csv", f"postdoc_jobs_{stamp}.csv"
    elif kind == "pis.csv":
        data, mt, fn = exporters.pis_csv(), "text/csv", f"postdoc_pis_{stamp}.csv"
    elif kind == "report.md":
        data, mt, fn = exporters.report_md(), "text/markdown", f"postdoc_report_{stamp}.md"
    elif kind == "deadlines.ics":
        data, mt, fn = exporters.deadlines_ics("tracked" if scope != "all" else "all"), "text/calendar", f"postdoc_deadlines_{stamp}.ics"
    elif kind == "backup.json":
        data, mt, fn = exporters.backup_json(), "application/json", f"postdoc_backup_{stamp}.json"
    else:
        raise HTTPException(404)
    return Response(data, media_type=mt + "; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{fn}"'})


@app.post("/api/shutdown")
def shutdown():
    from . import transfer
    if transfer.active():
        raise HTTPException(409, '备份或恢复尚未完成')
    def finish():
        try:
            engine.stop()
        finally:
            os._exit(0)
    threading.Timer(0.5, finish).start()
    return {"ok": True}
