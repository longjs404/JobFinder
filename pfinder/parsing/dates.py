"""日期解析与截止日期抽取（英/德/荷/法/北欧常见写法）。"""
from __future__ import annotations

import re
from datetime import date, datetime

MONTHS = {
    # en
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4,
    "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8, "september": 9,
    "sep": 9, "sept": 9, "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
    # de
    "januar": 1, "jänner": 1, "februar": 2, "märz": 3, "maerz": 3, "mai": 5, "juni": 6, "juli": 7,
    "oktober": 10, "okt": 10, "dezember": 12, "dez": 12,
    # nl
    "januari": 1, "februari": 2, "maart": 3, "mei": 5, "augustus": 8,
    # fr
    "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "juin": 6, "juillet": 7,
    "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11, "décembre": 12, "decembre": 12,
    # sv / da / no（januari/februari/mars/oktober 已在上面）
    "maj": 5, "augusti": 8, "desember": 12,
}
_MON_RX = "|".join(sorted((re.escape(k) for k in MONTHS), key=len, reverse=True))

_P_ISO = re.compile(r"\b(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")
_P_DMY_NUM = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](20\d{2}|\d{2})\b")
_P_D_MON_Y = re.compile(rf"\b(\d{{1,2}})\s?(?:st|nd|rd|th|\.)?\s*(?:of\s+)?({_MON_RX})\.?,?\s+(20\d{{2}})\b", re.I)
_P_MON_D_Y = re.compile(rf"\b({_MON_RX})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(20\d{{2}})\b", re.I)
_P_MON_Y = re.compile(rf"\b({_MON_RX})\.?\s+(20\d{{2}})\b", re.I)


def _mk(y: int, m: int, d: int) -> date | None:
    try:
        if y < 100:
            y += 2000
        return date(y, m, d)
    except ValueError:
        return None


def parse_date(s: str, prefer_us: bool = False) -> date | None:
    """从一个短字符串里解析第一个日期。prefer_us=True 时 03/04/2027 解析为 3 月 4 日。"""
    if not s:
        return None
    s = s.strip()
    # ISO 8601（含 JSON-LD 的 2027-01-19T23:59:59Z）
    m = _P_ISO.search(s)
    if m:
        return _mk(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = _P_D_MON_Y.search(s)
    if m:
        return _mk(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))
    m = _P_MON_D_Y.search(s)
    if m:
        return _mk(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))
    m = _P_DMY_NUM.search(s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if prefer_us and a <= 12:
            a, b = b, a
        if b > 12 and a <= 12:  # 显然是 M/D
            a, b = b, a
        return _mk(y, b, a)
    m = _P_MON_Y.search(s)
    if m:  # 只有月份，取月底
        mo = MONTHS[m.group(1).lower()]
        y = int(m.group(2))
        nxt = date(y + (mo == 12), (mo % 12) + 1, 1)
        return date.fromordinal(nxt.toordinal() - 1)
    return None


def to_iso(d: date | None) -> str:
    return d.isoformat() if d else ""


# ---------------------------------------------------------------- 截止日期
DEADLINE_LABELS = [
    "application deadline", "deadline for applications", "deadline for application",
    "closing date for applications", "closing date", "closes", "closing", "deadline",
    "apply by", "apply before", "applications close", "application closing date",
    "last date to apply", "last day to apply", "last application date", "end date",
    "bewerbungsfrist", "bewerbungsschluss", "einsendeschluss", "sluitingsdatum",
    "reageren kan tot", "date limite", "date limite de candidature", "sista ansökningsdag",
    "ansök senast", "søknadsfrist", "ansøgningsfrist", "hakuaika päättyy", "valid through",
    "start reviewing process", "review of applications begins", "apply by:",
]
POSTED_LABELS = ["posted", "date posted", "published", "publication date", "posting date",
                 "advertised", "listed", "veröffentlicht", "date de publication", "date placed"]
START_LABELS = ["start date", "starting date", "expected start", "earliest start", "starting",
                "start of employment", "beginning", "commencement", "eintrittsdatum", "beginn"]

_DEADLINE_SENT = re.compile(
    r"(?:applications?|deadline|closing date|apply|submit|submissions?)"
    r"[^.\n]{0,120}?(?:by|before|until|no later than|not later than|on or before|is|:|close[sd]? on)"
    r"\s*([^\n]{4,70})", re.I)
_REVIEW_SENT = re.compile(
    r"(?:review of applications|screening|evaluation of applications|applications will be reviewed)"
    r"[^.\n]{0,60}?(?:begin|start|commence)s?[^.\n]{0,20}?(?:on|by)?\s*([^\n]{4,70})", re.I)
_OPEN_UNTIL_FILLED = re.compile(r"(until (?:the )?(?:position|post|role) is filled|open until filled|"
                                r"rolling basis|until filled)", re.I)


def find_labeled(kv: dict[str, str], labels: list[str], exact: bool = False) -> str:
    """先找完全匹配；exact=False 时再允许 “标签 + 括号/补充说明” 的前缀匹配。"""
    for lab in labels:
        v = kv.get(lab)
        if v:
            return v
    if exact:
        return ""
    for lab in labels:
        for k, v in kv.items():
            if v and k.startswith(lab) and re.match(r"^\s*(\(|for|of|date|:|$)", k[len(lab):]):
                return v
    return ""


def extract_deadline(text: str, kv: dict[str, str] | None = None, prefer_us: bool = False,
                     today: date | None = None) -> dict:
    """返回 {date: 'YYYY-MM-DD'|'', text: 原文片段, kind: deadline|review|rolling|''}"""
    today = today or date.today()
    kv = kv or {}
    v = find_labeled(kv, DEADLINE_LABELS)
    if v:
        d = parse_date(v, prefer_us)
        if d:
            kind = "review" if "review" in v.lower() else "deadline"
            return {"date": to_iso(d), "text": v[:120], "kind": kind}
    t = text or ""
    best = None
    for m in _DEADLINE_SENT.finditer(t[:60000]):
        d = parse_date(m.group(1), prefer_us)
        if d and (date(today.year - 2, 1, 1) <= d <= date(today.year + 3, 12, 31)):
            best = {"date": to_iso(d), "text": m.group(0)[:160], "kind": "deadline"}
            break
    if best:
        return best
    m = _REVIEW_SENT.search(t[:60000])
    if m:
        d = parse_date(m.group(1), prefer_us)
        if d:
            return {"date": to_iso(d), "text": m.group(0)[:160], "kind": "review"}
    m = _OPEN_UNTIL_FILLED.search(t[:60000])
    if m:
        return {"date": "", "text": m.group(0)[:120], "kind": "rolling"}
    return {"date": "", "text": "", "kind": ""}


def extract_labeled_date(kv: dict[str, str], labels: list[str], prefer_us=False) -> str:
    v = find_labeled(kv, labels)
    return to_iso(parse_date(v, prefer_us)) if v else ""


_START_SENT = re.compile(r"(?:start(?:ing)? date|expected to start|start(?:s)? (?:on|in|from|as soon as)|"
                         r"earliest start|starting (?:on|in|from))[^.\n]{0,80}", re.I)


def extract_start(text: str, kv: dict[str, str]) -> str:
    v = find_labeled(kv, START_LABELS)
    if v:
        return v[:80]
    m = _START_SENT.search(text or "")
    return m.group(0)[:100] if m else ""


_DURATION = re.compile(
    r"\b(?:(\d{1,2}(?:[.,]\d)?|one|two|three|four|five|six)[\s\-]*(?:\+\s*\d+\s*)?(years?|yrs?|months?|jahre?|monate?|jaar|maanden))"
    r"(?:[^.\n]{0,40}?(?:position|contract|appointment|fixed[\s\-]term|duration|initial|period|"
    r"employment|funding|postdoc|befristet|with (?:the )?possibility))", re.I)


def extract_duration(text: str, kv: dict[str, str]) -> str:
    v = find_labeled(kv, ["duration", "contract duration", "length of contract", "term", "befristung",
                          "contract type", "type of contract", "employment type"])
    if v and re.search(r"\d|year|month|fixed|temporary|permanent", v, re.I):
        return v[:60]
    m = _DURATION.search(text or "")
    return m.group(0)[:80] if m else ""


_NUM = r"(?:(?!(?:19|20)\d\d\b)\d{1,3}(?:[,.' ]\d{3})+(?:[.,]\d+)?|\d{5,}|\d{1,3}(?:[.,]\d)?\s?k\b)"
_CUR = r"(?:€|£|\$|\b(?:eur|euro|gbp|usd|chf|sek|nok|dkk|aud|cad|nzd)\b)"
_SALARY = re.compile(
    rf"({_CUR}\s?{_NUM}(?:\s?(?:-|–|to)\s?{_CUR}?\s?{_NUM})?(?:\s?(?:per|/|a)\s?(?:year|annum|month|yr|mo)\b)?"
    rf"|{_NUM}\s?(?:-|–|to)?\s?(?:{_NUM}\s?)?{_CUR}(?:\s?(?:per|/)\s?(?:year|annum|month)\b)?"
    r"|(?:tv-?l|tvöd|tv-?öd)\s?e\s?1[3-5]|scale\s?1[01]|salary scale [^\n.]{0,40}|grade \d+[^\n.]{0,30})", re.I)


def extract_salary(text: str, kv: dict[str, str]) -> str:
    v = find_labeled(kv, ["salary", "salary range", "pay", "remuneration", "compensation", "gehalt",
                          "salaris", "stipend", "annual salary"])
    if v and v.lower() not in ("open", "competitive", "-", "n/a"):
        return v[:100]
    m = _SALARY.search(text or "")
    return m.group(0).strip()[:100] if m else (v[:60] if v else "")
