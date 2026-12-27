"""岗位分类：职位类型 + 主题相关性（可解释：返回命中词与排除原因）。

相关性标签：
  core     核心：水文/冻土为主，且含 机器学习/冻土/模型 之一
  related  相关：明确水文岗位
  edge     边缘：水文信号弱
  excluded 排除：化学/地质/无关领域为主，或完全没有水文内容
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from functools import lru_cache

from . import config


@dataclass
class Term:
    raw: str
    rx: re.Pattern
    w: float


def compile_term(raw: str) -> Term:
    t = raw.strip()
    w = 1.0
    if "|" in t:
        t, ws = t.rsplit("|", 1)
        try:
            w = float(ws)
        except ValueError:
            w = 1.0
    cs = t.startswith("CS:")
    if cs:
        t = t[3:]
    star = t.endswith("*")
    if star:
        t = t[:-1]
    parts = [p for p in re.split(r"[\s\-]+", t.strip()) if p]
    body = r"[\s\-]+".join(re.escape(p) for p in parts)
    tail = r"[A-Za-zÀ-ÖØ-öø-ÿ]*" if star else ""
    pat = r"(?<![A-Za-z0-9])" + body + tail + r"(?![A-Za-z0-9])"
    disp = raw.split("|")[0]
    if disp.startswith("CS:"):
        disp = disp[3:]
    return Term(raw=disp, rx=re.compile(pat, 0 if cs else re.I), w=w)


@lru_cache(maxsize=8)
def _compiled_groups(key: str):
    groups = json.loads(key)
    out = {}
    for gname, g in groups.items():
        out[gname] = {
            "label": g.get("label", gname), "weight": float(g.get("weight", 1)),
            "positive": bool(g.get("positive", True)),
            "terms": [compile_term(t) for t in g.get("terms", [])],
        }
    return out


def groups():
    g = config.get("topics.groups", {})
    return _compiled_groups(json.dumps(g, sort_keys=True))


@lru_cache(maxsize=8)
def _compiled_profile(key: str):
    kw = json.loads(key)
    return [(compile_term(k), float(v)) for k, v in kw.items()]


def profile_terms():
    kw = config.get("profile.keywords", {}) or {}
    if isinstance(kw, list):
        kw = {k: 1 for k in kw}
    return _compiled_profile(json.dumps(kw, sort_keys=True))


def _hits(terms: list[Term], text: str) -> dict[str, tuple[int, float]]:
    out = {}
    if not text:
        return out
    for t in terms:
        n = len(t.rx.findall(text))
        if n:
            out[t.raw] = (n, t.w)
    return out


def _wsum(h: dict[str, tuple[int, float]], body: bool) -> float:
    if not body:
        return sum(w for (_, w) in h.values())
    return sum(w * (1 + math.log2(min(n, 8))) for (n, w) in h.values())


# ---------------------------------------------------------------- 主题
_DEPT_IN_TITLE = re.compile(r"\b(department|dept\.?|school|faculty|institute|division|centre|center|"
                            r"college)\s+(of|for)\s+[^|()\[\]]*$", re.I)


def topic_analysis(title: str, body: str) -> dict:
    title = _DEPT_IN_TITLE.sub("", title or "")
    body = (body or "")[:60000]
    gs = groups()
    per = {}
    for name, g in gs.items():
        th = _hits(g["terms"], title)
        bh = _hits(g["terms"], body)
        per[name] = {
            "label": g["label"], "positive": g["positive"], "weight": g["weight"],
            "title_hits": sorted(th), "body_hits": sorted(bh, key=lambda k: -bh[k][0]),
            "t": _wsum(th, False), "b": _wsum(bh, True),
        }

    def S(names, part):
        return sum(per[n][part] for n in names if n in per)

    hydro_t, hydro_b = S(["hydro", "cryo"], "t"), S(["hydro", "cryo"], "b")
    neg_t, neg_b = S(["chem", "geo"], "t"), S(["chem", "geo"], "b")
    off_t = S(["offtopic"], "t")
    meteo_t, meteo_b = S(["meteo"], "t"), S(["meteo"], "b")
    method_hits = S(["ml", "cryo"], "t") + S(["ml", "cryo"], "b") + \
        sum(1 for k in per.get("model", {}).get("body_hits", []) if not k.startswith("model"))

    pos = sum(per[n]["weight"] * (3 * per[n]["t"] + per[n]["b"]) for n in per if per[n]["positive"])
    neg = sum(per[n]["weight"] * (3 * per[n]["t"] + per[n]["b"]) for n in per if not per[n]["positive"])
    hydro_w = gs.get("hydro", {}).get("weight", 3) * (3 * hydro_t + hydro_b)
    negw = sum(per[n]["weight"] * (3 * per[n]["t"] + per[n]["b"]) for n in ("chem", "geo") if n in per)

    reason = ""
    if neg_t >= 1.0 and hydro_t == 0:
        label, reason = "excluded", "标题为化学/地质方向：" + ", ".join(
            per["chem"]["title_hits"] + per["geo"]["title_hits"])
    elif off_t > 0 and hydro_t == 0:
        label, reason = "excluded", "标题为无关领域：" + ", ".join(per["offtopic"]["title_hits"])
    elif hydro_t == 0 and hydro_b < 1.0:
        label = "excluded"
        reason = "没有水文/冻土相关内容"
        if S(["ml", "model"], "t") > 0:
            label, reason = "edge", ""
    elif hydro_t == 0 and negw > 1.3 * hydro_w and negw > 0.9 * pos:
        label, reason = "excluded", "正文以化学/地质为主"
    elif meteo_t > 0 and hydro_t == 0 and meteo_b > hydro_b:
        label, reason = "edge", "气象主导"
    elif (hydro_t > 0 or hydro_b >= 5) and method_hits > 0:
        label = "core"
    elif hydro_t > 0 or hydro_b >= 2.5:
        label = "related"
    else:
        label = "edge"

    s = max(0.0, pos - 0.7 * neg)
    score = round(100 * (1 - math.exp(-s / 60)), 1)
    if label == "excluded":
        score = min(score, 15)
    matched = []
    for n, g in per.items():
        hits = list(dict.fromkeys(g["title_hits"] + g["body_hits"]))[:8]
        if hits:
            matched.append({"group": n, "label": g["label"], "positive": g["positive"],
                            "terms": hits, "in_title": bool(g["title_hits"])})
    return {"label": label, "score": score, "reason": reason, "matched": matched,
            "pos": round(pos, 1), "neg": round(neg, 1)}


def profile_match(title: str, body: str) -> dict:
    terms = profile_terms()
    total = sum(w for _, w in terms) or 1
    hit = []
    got = 0.0
    for t, w in terms:
        in_t = bool(t.rx.search(title or ""))
        in_b = bool(t.rx.search((body or "")[:60000]))
        if in_t or in_b:
            got += w * (1.5 if in_t else 1.0)
            hit.append(t.raw)
    # 满分不要求全部命中：命中约 1/3 权重就接近满分
    score = round(100 * min(1.0, got / (total / 3)), 1)
    return {"score": score, "hits": hit}


# ---------------------------------------------------------------- 职位类型
_R = lambda *ps: [re.compile(p, re.I) for p in ps]  # noqa: E731
POSITION_RULES = {
    "postdoc": _R(r"post[\s\-]?doc", r"post[\s\-]?doctoral", r"postdoktorand", r"research fellow(ship)?",
                  r"research associate", r"\bmsca\b", r"marie\s+(sk[łl]odowska[\s\-])?curie",
                  r"humboldt", r"\bveni\b", r"\brubicon\b", r"\bfellowship\b",
                  r"wissenschaftliche[:*_/]?[rs]?\s+mitarbeiter[^\n]{0,20}postdoc", r"chercheur post"),
    "faculty": _R(r"(assistant|associate|full|adjunct|tenure[\s\-]track|visiting)\s+professor",
                  r"\bprofessor(ship)?\b", r"\blecturer\b", r"\breader in\b", r"tenure[\s\-]track",
                  r"faculty (position|member)", r"\bchair (of|in)\b", r"group lead(er)?\b",
                  r"\bw[123]\b[\s\-]*professur", r"juniorprofessur"),
    "phd": _R(r"\bph\.?\s?d\.?\s*(student|candidate|position|studentship|scholarship|fellowship|"
              r"researcher|project|opportunit|vacanc|thesis|program)",
              r"doctoral\s+(candidate|researcher|student|position|fellow|scholarship|programme|program)",
              r"studentship", r"\bdoktorand", r"\bpromovend", r"\bdoctorant", r"\bphd\b", r"\bph\.\s?d\b",
              r"graduate (research )?assistant", r"graduate (student|fellowship|position)", r"doctoral\b[^\n]{0,15}student",
              r"\bm\.?s\.? (student|position|assistantship)",
              r"\bdoctorate\b", r"\bpromotionsstelle"),
    "staff": _R(r"technician", r"\bengineer\b", r"software (engineer|developer)",
                r"(project|lab|laboratory|data|program(me)?|research)\s+manager", r"coordinator",
                r"administrat", r"\bofficer\b", r"\bintern(ship)?\b",
                r"\bm\.?sc\.?\s+(position|student|thesis|project)", r"master'?s?\s+(position|student|thesis)",
                r"\bassistant\b(?!\s+professor)", r"\bhiwi\b", r"\bdeveloper\b", r"\banalyst\b",
                r"\bconsultant\b", r"\bdirector\b", r"\bhead of\b"),
    "researcher": _R(r"\bresearcher\b", r"research scientist", r"\bscientist\b",
                     r"wissenschaftliche[:*_/]?[rs]?\s+mitarbeiter", r"\bforsker\b", r"\bonderzoeker\b",
                     r"\bchercheur\b", r"\bforskare\b"),
}
_PHD_REQUIRED = re.compile(r"(phd|ph\.d\.?|doctoral degree|doctorate)\s*(degree)?\s*(in|is required|required|"
                           r"or equivalent|completed|holders?)|(hold|have|completed|obtained|awarded)\s+(a|your)\s+"
                           r"(phd|ph\.d|doctorate|doctoral degree)", re.I)


def position_type(title: str, body: str = "", hints: list[str] | None = None) -> dict:
    t = title or ""
    found = {k: any(rx.search(t) for rx in rxs) for k, rxs in POSITION_RULES.items()}
    mixed = False
    if found["postdoc"]:
        typ = "postdoc"
        mixed = found["phd"] or found["faculty"]
    elif found["faculty"]:
        typ = "faculty"
    elif found["phd"]:
        typ = "phd"
    elif found["staff"]:
        typ = "staff"
    elif found["researcher"]:
        typ = "researcher"
    else:
        typ = "unknown"
    evidence = "标题"
    # 结构化提示（JSON-LD / Madgex 的 Job Type）
    for h in hints or []:
        hl = (h or "").lower()
        if typ == "unknown" and hl:
            if "postdoc" in hl or "post-doc" in hl:
                typ, evidence = "postdoc", "站点职位类型"
            elif "phd" in hl or "doctoral" in hl or "studentship" in hl:
                typ, evidence = "phd", "站点职位类型"
            elif "faculty" in hl or "professor" in hl or "lecturer" in hl:
                typ, evidence = "faculty", "站点职位类型"
    if typ in ("unknown", "researcher") and body:
        b = body[:6000]
        n_pd = len(re.findall(r"post[\s\-]?doc|postdoctoral", b, re.I))
        n_phd = len(re.findall(r"ph\.?d\.?\s+(student|candidate|position|project)|doctoral (candidate|student)", b, re.I))
        if n_pd >= 2 and n_pd > n_phd:
            typ, evidence = "postdoc", "正文"
        elif typ == "unknown" and n_phd >= 2 and n_pd == 0:
            typ, evidence = "phd", "正文"
        elif typ == "unknown" and _PHD_REQUIRED.search(b):
            typ, evidence = "researcher", "正文要求博士学位"
    return {"type": typ, "mixed": mixed, "evidence": evidence}


POSITION_LABELS = {"postdoc": "博后", "researcher": "研究员/科学家", "phd": "博士生", "faculty": "教职",
                   "staff": "工程/行政", "unknown": "未知"}
RELEVANCE_LABELS = {"core": "核心", "related": "相关", "edge": "边缘", "excluded": "已排除"}


def quick_title_filter(title: str, snippet: str = "") -> tuple[bool, str]:
    """列表页候选是否值得抓详情。返回 (fetch?, 原因)。"""
    if config.get("fetch.fetch_all_candidates", False):
        return True, ""
    pt = position_type(title)["type"]
    if pt in ("phd", "faculty", "staff"):
        return False, f"职位类型={POSITION_LABELS[pt]}"
    ta = topic_analysis(title, snippet)
    if ta["label"] == "excluded" and ta["reason"].startswith("标题"):
        return False, ta["reason"]
    return True, ""
