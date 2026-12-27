"""PI 画像：OpenAlex 消歧 + 指标 + ORCID + 与你的匹配分（可解释）+ 套磁要点。"""
from __future__ import annotations

import re

from .. import classify, config, db, institutions
from ..util import jdump, jload, log, now
from . import openalex, orcid


def enrich_pi(pi_id: int, force_openalex_id: str | None = None) -> dict:
    pi = db.one("SELECT * FROM pis WHERE id=?", (pi_id,))
    if not pi:
        return {}
    inst_id = pi["institution_id"] or ""
    chosen, status, cands = None, "ok", []
    if force_openalex_id or (pi["user_confirmed"] and pi["openalex_id"]):
        aid = force_openalex_id or pi["openalex_id"]
        raw = openalex.author(aid)
        chosen = {"openalex_id": aid, "_raw": raw}
    else:
        cands = openalex.search_candidates(pi["name"], inst_id)
        chosen, status = openalex.choose(cands, bool(inst_id))
    slim = [{k: v for k, v in c.items() if k != "_raw"} for c in cands[:6]]
    if not chosen:
        db.update("pis", pi_id, {"status": status, "candidates": jdump(slim), "updated_at": now(),
                                 "enriched_at": now()})
        db.add_log("info", "enrich", f"PI {pi['name']}：OpenAlex {'未找到' if status == 'not_found' else '有多个同名候选，请在 PI 页面确认'}")
        return {"status": status}
    aid = chosen["openalex_id"]
    m = openalex.metrics(aid, chosen.get("_raw"))
    prof = jload(pi["profile"], {}) or {}
    orc = m.get("orcid") or pi["orcid"]
    if orc and config.get("enrich.use_orcid", True):
        try:
            prof["orcid_employment"] = orcid.employments(orc)[:8]
            prof["orcid_funding"] = orcid.fundings(orc)[:15]
            edu = orcid.educations(orc)
            phd = [e for e in edu if re.search(r"(ph\.?\s?d|doctor|dr\.)", e["role"] or "", re.I)]
            prof["phd"] = phd[0] if phd else None
            for f in prof["orcid_funding"]:
                h = openalex.hat_of(f["title"] + " " + f["type"])
                if h and not any(x["label"] == h[0] for x in m["hats"]):
                    m["hats"].append({"label": h[0], "cn": h[1], "title": f["title"], "year": f["start"],
                                      "url": f.get("url", ""), "source": "ORCID 基金记录"})
                if "european research council" in (f["funder"] or "").lower() or re.search(r"\bERC\b", f["title"]):
                    m["has_erc"] = True
        except Exception as e:
            log().warning("orcid failed %s: %s", orc, e)
    cur = [e for e in prof.get("orcid_employment") or [] if not e.get("end")]
    rank = lambda r: (0 if re.search(r"^(full )?professor|chair|director|head", r, re.I) else  # noqa: E731
                      1 if re.search(r"associate professor", r, re.I) else
                      2 if re.search(r"assistant professor|tenure", r, re.I) else 3)
    cur.sort(key=lambda e: (rank(e.get("role") or ""), -(int(e["start"]) if (e.get("start") or "").isdigit() else 0)))
    prof["current_role"] = "；".join(f"{e['role']}（{e['org']}）" for e in cur[:3] if e.get("role"))
    # 若 PI 单位未知，用 OpenAlex 最近单位补
    upd = {"openalex_id": aid, "orcid": orc or "", "metrics": jdump(m), "profile": jdump(prof),
           "candidates": jdump(slim), "status": "enriched", "enriched_at": now(), "updated_at": now()}
    if not inst_id:
        for nm in m.get("institutions") or []:
            r = institutions.by_name(nm)
            if r:
                upd.update({"institution_id": r["id"], "institution": r["name"], "country": r["country"],
                            "region": r["region"]})
                break
    db.update("pis", pi_id, upd)
    fit, detail = fit_score(db.one("SELECT * FROM pis WHERE id=?", (pi_id,)))
    db.update("pis", pi_id, {"fit_score": fit, "fit_detail": jdump(detail)})
    return {"status": "enriched", "fit": fit}


def _sat(x: float, full: float) -> float:
    return max(0.0, min(1.0, x / full)) if full else 0.0


def fit_score(pi: dict) -> tuple[float, dict]:
    w = config.get("scoring.pi", {}) or {}
    m = jload(pi["metrics"], {}) or {}
    prof = jload(pi["profile"], {}) or {}
    if not m:
        return 0.0, {}
    text = " ".join([t["name"] or "" for t in m.get("topics", [])] +
                    [x["title"] for x in m.get("recent_works", [])] + [prof.get("homepage_excerpt", "")])
    terms = classify.profile_terms()
    total = sum(wt for _, wt in terms) or 1
    hit_w, hits = 0.0, []
    for t, wt in terms:
        if t.rx.search(text):
            hit_w += wt
            hits.append(t.raw)
    parts, notes = {}, []
    parts["overlap"] = _sat(hit_w, total / 4) * w.get("overlap", 25)
    ml = m.get("ml_works_6y") or 0
    parts["ai"] = (1.0 if ml >= 8 else 0.7 if ml >= 4 else 0.4 if ml >= 1 else 0.0) * w.get("ai", 15)
    cr = m.get("cryo_works_6y") or 0
    parts["cryo"] = (1.0 if cr >= 5 else 0.6 if cr >= 2 else 0.3 if cr >= 1 else 0.0) * w.get("cryo", 10)
    cns_s = (m.get("cns") or {}).get("senior", 0)
    top_s = (m.get("top_venues") or {}).get("senior", 0)
    c = 1.0 if cns_s >= 3 else 0.8 if cns_s == 2 else 0.6 if cns_s == 1 else (0.4 if top_s >= 3 else 0.25 if top_s >= 1 else 0)
    parts["cns"] = c * w.get("cns", 20)
    hats = m.get("hats") or []
    g = 1.0 if m.get("has_erc") else 0.9 if m.get("has_erc_equiv") else 0.6 if hats else \
        0.3 if (m.get("grants") or m.get("grants_inferred")) else 0.0
    parts["grants"] = g * w.get("grants", 15)
    wl = m.get("works_last3") or 0
    parts["activity"] = (1.0 if wl >= 30 else 0.8 if wl >= 15 else 0.5 if wl >= 6 else 0.2) * w.get("activity", 10)
    prefer = set(config.get("profile.prefer_regions", []) or [])
    reg = pi.get("region") or ""
    parts["region"] = (1.0 if reg in prefer else 0.5 if not reg else 0.3) * w.get("region", 5)
    pen = 0.0
    if config.get("profile.avoid_meteorology_groups", True) and m.get("meteo_dominant"):
        pen = w.get("meteo_penalty", 15)
        notes.append("课题组研究以气象/大气为主（按你的偏好扣分）")
    total_s = round(max(0.0, min(100.0, sum(parts.values()) - pen)), 1)
    detail = {k: round(v, 1) for k, v in parts.items()}
    detail["meteo_penalty"] = -pen
    detail["overlap_hits"] = hits[:12]
    detail["notes"] = notes
    return total_s, detail


def talking_points(pi_id: int) -> dict:
    """套磁要点（规则生成，不调用大模型）：近期相关论文、项目、与你的交集。"""
    pi = db.one("SELECT * FROM pis WHERE id=?", (pi_id,))
    if not pi:
        return {}
    m = jload(pi["metrics"], {}) or {}
    fd = jload(pi["fit_detail"], {}) or {}
    terms = classify.profile_terms()
    rel = []
    for wk in m.get("recent_works", []):
        sc = sum(wt for t, wt in terms if t.rx.search(wk["title"]))
        if sc:
            rel.append((sc, wk))
    rel.sort(key=lambda x: (-x[0], -(x[1]["year"] or 0)))
    projects = [h for h in m.get("hats", [])] + [g for g in m.get("grants", []) if not g.get("hat")][:3]
    bio = config.get("profile.bio", "")
    jobs = db.q("SELECT j.id, j.title, j.deadline FROM job_pis jp JOIN jobs j ON j.id=jp.job_id WHERE jp.pi_id=? "
                "ORDER BY j.first_seen DESC", (pi_id,))
    return {
        "name": pi["name"], "institution": pi["institution"],
        "shared_keywords": fd.get("overlap_hits", []),
        "papers_to_mention": [x[1] for x in rel[:4]],
        "projects": projects[:5],
        "jobs": jobs,
        "my_bio": bio,
        "hooks": [f"你在 {x[1]['venue'] or '期刊'}（{x[1]['year']}）发表的《{x[1]['title']}》与我的研究直接相关"
                  for x in rel[:2]],
    }
