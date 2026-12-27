"""ORCID 公开 API：任职经历、基金、教育（博士年份）。"""
from __future__ import annotations

from ..netclient import get_json

BASE = "https://pub.orcid.org/v3.0"


def _y(d) -> str:
    try:
        return str(((d or {}).get("year") or {}).get("value") or "")
    except AttributeError:
        return ""


def _oid(orcid: str) -> str:
    return (orcid or "").rstrip("/").split("/")[-1]


def employments(orcid: str) -> list[dict]:
    d = get_json(f"{BASE}/{_oid(orcid)}/employments", ttl_s=14 * 86400)
    out = []
    for g in (d or {}).get("affiliation-group", []) or []:
        for s in g.get("summaries", []) or []:
            e = s.get("employment-summary") or {}
            out.append({"org": (e.get("organization") or {}).get("name", ""), "role": e.get("role-title") or "",
                        "department": e.get("department-name") or "", "start": _y(e.get("start-date")),
                        "end": _y(e.get("end-date"))})
    out.sort(key=lambda x: (x["end"] == "", x["start"]), reverse=True)
    return out


def fundings(orcid: str) -> list[dict]:
    d = get_json(f"{BASE}/{_oid(orcid)}/fundings", ttl_s=14 * 86400)
    out = []
    for g in (d or {}).get("group", []) or []:
        for s in (g.get("funding-summary") or [])[:1]:
            out.append({"title": ((s.get("title") or {}).get("title") or {}).get("value", ""),
                        "type": s.get("type") or "", "funder": (s.get("organization") or {}).get("name", ""),
                        "start": _y(s.get("start-date")), "end": _y(s.get("end-date")),
                        "url": ((s.get("url") or {}) or {}).get("value", "") if s.get("url") else ""})
    out.sort(key=lambda x: x["start"], reverse=True)
    return out


def educations(orcid: str) -> list[dict]:
    d = get_json(f"{BASE}/{_oid(orcid)}/educations", ttl_s=30 * 86400)
    out = []
    for g in (d or {}).get("affiliation-group", []) or []:
        for s in g.get("summaries", []) or []:
            e = s.get("education-summary") or {}
            out.append({"org": (e.get("organization") or {}).get("name", ""), "role": e.get("role-title") or "",
                        "start": _y(e.get("start-date")), "end": _y(e.get("end-date"))})
    return out
