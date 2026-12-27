"""岗位推荐分（0-100，可解释）。PI 匹配分见 enrich/profile.py。"""
from __future__ import annotations

from datetime import date

from . import config, institutions

POSITION_W = {"postdoc": 1.0, "researcher": 0.8, "unknown": 0.45, "phd": 0.0, "faculty": 0.1, "staff": 0.0}
TIER_W = {"qs50": 1.0, "qs100": 0.85, "qs200": 0.7, "discipline": 0.65, "institute": 0.65, "other": 0.4,
          "unknown": 0.3}


def days_left(deadline: str) -> int | None:
    if not deadline:
        return None
    try:
        return (date.fromisoformat(deadline[:10]) - date.today()).days
    except ValueError:
        return None


def job_score(job: dict, pi_fits: list[float], profile_score: float) -> tuple[float, dict]:
    w = config.get("scoring.job", {}) or {}
    inst = institutions.get(job.get("institution_id") or "")
    tier = institutions.tier(inst)
    prefer = set(config.get("profile.prefer_regions", []) or [])
    region = job.get("region") or ""
    dl = days_left(job.get("deadline") or "")
    kind = job.get("deadline_kind") or ""

    parts = {}
    parts["topic"] = (job.get("topic_score") or 0) / 100 * w.get("topic", 40)
    parts["profile"] = (profile_score or 0) / 100 * w.get("profile", 10)
    parts["position"] = POSITION_W.get(job.get("position_type") or "unknown", 0.4) * w.get("position", 10)
    parts["institution"] = TIER_W.get(tier, 0.3) * w.get("institution", 15)
    parts["region"] = (1.0 if region in prefer else 0.5 if not region else 0.3) * w.get("region", 5)
    if pi_fits:
        parts["pi"] = max(pi_fits) / 100 * w.get("pi", 15)
    else:
        parts["pi"] = 0.0
    if dl is None:
        t = 0.6 if kind == "rolling" else 0.5
    elif dl < 0:
        t = 0.0
    elif dl < 3:
        t = 0.4
    elif dl < 14:
        t = 0.75
    else:
        t = 1.0
    parts["timeliness"] = t * w.get("timeliness", 5)
    total = sum(parts.values())
    mult = 1.0
    rel = job.get("relevance")
    if rel == "excluded":
        mult *= 0.3
    elif rel == "edge":
        mult *= 0.75
    if job.get("is_closed"):
        mult *= 0.5
    if dl is not None and dl < 0:
        mult *= 0.6
    total = round(max(0.0, min(100.0, total * mult)), 1)
    detail = {k: round(v, 1) for k, v in parts.items()}
    detail["multiplier"] = round(mult, 2)
    detail["tier"] = tier
    detail["days_left"] = dl
    return total, detail
