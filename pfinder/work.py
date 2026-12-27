"""General opportunities share the browser queue, not academic relevance thresholds."""
import hashlib
import re
from datetime import date
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, HTTPException

from . import VERSION, db, pipeline, paths
from .util import canonical_url, now
from linkhub import Hub, clean_doi, read

router = APIRouter(prefix="/api")
hub = Hub("jobfinder")
TYPES = {"part": "兼职 OR part-time", "freelance": "自由职业 OR freelance",
         "consult": "咨询 OR consulting", "contract": "合同工 OR contractor",
         "full": "全职 OR full-time", "all": "招聘 OR hiring"}
STATUS = {"new", "interested", "applying", "applied", "interview", "offer", "rejected", "ignored"}


def register():
    try:
        hub.register("JobFinder", VERSION)
    except OSError:
        db.add_log("warn", "linkhub", "联动目录不可写，求职功能仍可单独使用")


def valid_url(url):
    try:
        p = urlsplit(url)
        return p.scheme in ("http", "https") and bool(p.hostname) and not p.username and not p.password
    except ValueError:
        return False


def import_results(items, kind):
    count = 0
    with db.tx():
        for r in items:
            url = r.get("url", "").strip()
            title = r.get("title", "").strip()
            if not title or not valid_url(url) or re.search(r"博士后|博后|post[- ]?doc", title, re.I):
                continue
            row = dict(title=title, url=url, canon=canonical_url(url), work_type=kind,
                       description=r.get("snippet", "")[:5000], created=now(), updated=now())
            count += bool(db.insert("opportunities", row, or_ignore=True))
    return count


def capture(ex):
    url = ex["url"]
    if not valid_url(url):
        raise HTTPException(400, "仅支持网页地址")
    canon = canonical_url(url)
    with db.tx():
        fields = {key: ex[key] for key in ("title", "description", "salary", "deadline", "location", "org_name")
                  if ex.get(key)}
        row = db.one("SELECT * FROM opportunities WHERE canon=?", (canon,))
        if row:
            jid = row["id"]
            db.update("opportunities", jid, {k: v for k, v in fields.items() if not row[k] or k == "description"})
        else:
            fields.setdefault("title", url)
            jid = db.insert("opportunities", dict(fields, url=url, canon=canon, work_type="all",
                                                   created=now(), updated=now()))
    return dict(ok=True, job_id=jid, title=ex["title"], relevance="其他工作", people=[])


@router.get("/finder")
def info():
    plan = hub.plan()
    # Optional local draft, never published or written back to ReviewMe.
    if not plan["goals"] and not (hub.root / "reviewme/plan.json").exists():
        draft = read(paths.ROOT / "data/plan-draft.json", "jobfinder-draft")
        if isinstance(draft.get("goals"), list):
            plan.update(draft=True, goals=[g for g in draft["goals"]
                        if isinstance(g, dict) and isinstance(g.get("title"), str)])
    return dict(mode=db.get_meta("work_mode", "postdoc"), apps=hub.registry(), plan=plan,
                root=str(hub.root), search=db.get_meta("last_work_search", {}))


@router.post("/mode/{mode}")
def set_mode(mode: Literal["postdoc", "other"]):
    db.set_meta("work_mode", mode)
    return {"mode": mode}


@router.post("/work/search")
def search(body: dict = Body(...)):
    words = str(body.get("keywords", "")).strip()[:180]
    kind = body.get("work_type", "part")
    location = str(body.get("location", "")).strip()[:80]
    remote = body.get("remote") is True
    if not words or not isinstance(kind, str) or kind not in TYPES:
        raise HTTPException(400, "请填写搜索方向并选择工作类型")
    query = " ".join(filter(None, [words, f"({TYPES[kind]})", location,
                                  "(远程 OR remote)" if remote else "", "-postdoc -博士后"]))
    db.set_meta("last_work_search", dict(keywords=words, work_type=kind, location=location, remote=remote))
    return pipeline.start_campaign("work", dict(query=query, work_type=kind))


@router.get("/work")
def listing():
    return db.q("SELECT * FROM opportunities ORDER BY updated DESC, id DESC")


def checked_date(value):
    if value:
        try:
            date.fromisoformat(value)
        except (ValueError, TypeError):
            raise HTTPException(400, "日期无效")
    return value


@router.post("/work")
def save(body: dict = Body(...)):
    values = {k: str(body.get(k) or "").strip() for k in
              ("title", "url", "work_type", "org_name", "location", "deadline", "salary", "notes", "status")}
    if not values["title"] or not valid_url(values["url"]):
        raise HTTPException(400, "请填写岗位名和有效的招聘网页地址")
    if values["status"] not in STATUS or values["work_type"] not in TYPES:
        raise HTTPException(400, "未知申请状态或工作类型")
    checked_date(values["deadline"])
    values.update(canon=canonical_url(values["url"]), updated=now())
    try:
        jid = int(body.get("id") or 0)
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(400, "岗位编号无效")
    with db.tx():
        if db.one("SELECT id FROM opportunities WHERE canon=? AND id<>?", (values["canon"], jid)):
            raise HTTPException(409, "此岗位已收录，请编辑原记录")
        if jid:
            if not db.one("SELECT id FROM opportunities WHERE id=?", (jid,)):
                raise HTTPException(404, "找不到岗位")
            db.update("opportunities", jid, values)
        else:
            jid = db.insert("opportunities", dict(values, created=now()))
    return {"id": jid}


@router.post("/share/{mode}/{jid}")
def share(mode: Literal["postdoc", "other"], jid: int, body: dict = Body(...)):
    table = "jobs" if mode == "postdoc" else "opportunities"
    row = db.one(f"SELECT * FROM {table} WHERE id=?", (jid,))
    if not row:
        raise HTTPException(404, "岗位不存在")
    target, kind = str(body.get("target")), str(body.get("kind"))
    extra, refs = {}, []
    title = row["title"]
    link = row["url"] if valid_url(row["url"]) else ""
    text = str(body.get("text", "")).strip()[:6000]
    if kind in ("task", "action"):
        title = "跟进申请 · " + title
        extra["due"] = checked_date(body.get("due", ""))
        if kind == "task":
            extra.update(period="week", goal=str(body.get("goal", "")))
    if kind == "review_note":
        extra.update(period="day", date=date.today().isoformat())
    if kind == "sentence":
        if not text:
            raise HTTPException(400, "请填写需要练习的英文原句")
        extra.update(section=title, note=row["org_name"] or "")
    if kind == "paper":
        doi = clean_doi(text)
        if not re.fullmatch(r"10\.\d{4,9}/\S+", doi):
            raise HTTPException(400, "请填写论文 DOI")
        refs = [{"doi": doi}]
        extra.update(action="open")
    key = [mode, row["canon"], target, kind]
    if kind in ("sentence", "paper", "review_note"):
        key.extend([text, extra.get("date")])
    elif kind in ("task", "action", "note"):
        # A different follow-up or revised interview note is a new delivery.
        key.extend([text, extra.get("due"), extra.get("goal")])
    uid = "jobfinder-" + hashlib.sha256(repr(key).encode()).hexdigest()[:24]
    try:
        with db.tx():
            if db.get_meta(uid):
                return {"duplicate": True}
            hub.deliver(target, kind, uid, title, text, link, extra, refs)
            db.set_meta(uid, True)
    except (OSError, ValueError) as exc:
        raise HTTPException(409, str(exc))
    try:
        hub.activity(uid, "job_shared", "求职联动 · " + row["title"], link)
    except (OSError, ValueError):
        return {"duplicate": False, "warning": "已送达收件箱，但未能更新活动记录"}
    return {"duplicate": False}
