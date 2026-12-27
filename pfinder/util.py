"""通用工具：URL 规范化、域名、文本归一化、日志。"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import unicodedata
from logging.handlers import RotatingFileHandler
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from . import paths

# ---------------------------------------------------------------- 日志
_logger = logging.getLogger("pfinder")
if not _logger.handlers:
    _logger.setLevel(logging.INFO)
    fh = RotatingFileHandler(paths.LOG_DIR / "pfinder.log", maxBytes=5_000_000, backupCount=3,
                             encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    _logger.addHandler(fh)
    sh = logging.StreamHandler()
    sh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
    _logger.addHandler(sh)


def log() -> logging.Logger:
    return _logger


def now() -> float:
    return time.time()


def iso(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts if ts is not None else time.time()))


def jdump(v) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def jload(s, default=None):
    if s is None or s == "":
        return default
    if isinstance(s, (dict, list)):
        return s
    try:
        return json.loads(s)
    except Exception:
        return default


def sha1(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8", "ignore")).hexdigest()


# ---------------------------------------------------------------- URL
TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
    "gclid", "fbclid", "mc_cid", "mc_eid", "trackid", "trk", "trkinfo", "refid", "trackingid",
    "position", "pagenum", "_hsenc", "_hsmkt", "lipi", "originalsubdomain",
    "ebp", "currentjobid", "eborigin", "ved", "sa", "usg", "ei", "si", "igshid", "spm",
}

# 同一个页面在不同二级域名出现（如 dk.linkedin.com）时统一
_HOST_ALIASES = [
    (re.compile(r"^[a-z]{2}\.linkedin\.com$"), "www.linkedin.com"),
    (re.compile(r"^linkedin\.com$"), "www.linkedin.com"),
]

_LINKEDIN_JOB = re.compile(r"linkedin\.com/jobs/view/(?:[^/?#]*-)?(\d{6,})")


def canonical_url(url: str) -> str:
    """去跟踪参数、去 fragment、统一主机名，用于去重。"""
    if not url:
        return ""
    url = url.strip()
    m = _LINKEDIN_JOB.search(url)
    if m:
        return f"https://www.linkedin.com/jobs/view/{m.group(1)}/"
    try:
        p = urlparse(url)
    except Exception:
        return url
    if p.scheme not in ("http", "https"):
        return url
    host = (p.hostname or "").lower()
    for rx, rep in _HOST_ALIASES:
        if rx.match(host):
            host = rep
    netloc = host
    if p.port and p.port not in (80, 443):
        netloc += f":{p.port}"
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=False)
         if k.lower() not in TRACKING_PARAMS]
    path = re.sub(r"/{2,}", "/", p.path or "/")
    return urlunparse(("https" if p.scheme in ("http", "https") else p.scheme, netloc, path, "",
                       urlencode(q, doseq=True), ""))


def abs_url(base: str, href: str) -> str:
    try:
        return urljoin(base, href)
    except Exception:
        return href


def host_of(url: str) -> str:
    try:
        h = (urlparse(url).hostname or "").lower()
    except Exception:
        return ""
    return h[4:] if h.startswith("www.") else h


# 常见多级公共后缀（够用即可，不引第三方库）
_MULTI_SUFFIX = {
    "ac.uk", "co.uk", "gov.uk", "org.uk", "edu.au", "gov.au", "org.au", "com.au", "ac.nz", "co.nz",
    "govt.nz", "ac.at", "ac.be", "edu.cn", "ac.cn", "ac.jp", "ac.kr", "edu.hk", "edu.sg", "ac.il",
    "edu.tw", "ac.za", "com.br", "edu.br", "ac.in", "edu.pl", "ac.ir", "gc.ca",
}


def reg_domain(url_or_host: str) -> str:
    """注册域名：careers.tudelft.nl -> tudelft.nl；www.ox.ac.uk -> ox.ac.uk。"""
    h = url_or_host
    if "://" in h:
        h = host_of(h)
    h = h.lower().strip(".")
    parts = h.split(".")
    if len(parts) <= 2:
        return h
    last2 = ".".join(parts[-2:])
    if last2 in _MULTI_SUFFIX and len(parts) >= 3:
        return ".".join(parts[-3:])
    return last2


def domain_group(url: str) -> str:
    """限速分组：google.* 统一为 google 等。"""
    h = host_of(url)
    if re.search(r"(^|\.)google\.[a-z.]+$", h):
        return "google"
    if h.endswith("bing.com"):
        return "bing"
    if h.endswith("duckduckgo.com"):
        return "duckduckgo"
    if h.endswith("linkedin.com"):
        return "linkedin"
    return reg_domain(h)


def host_matches(url: str, domain: str) -> bool:
    h = host_of(url)
    d = domain.lower().lstrip(".")
    if d.startswith("www."):
        d = d[4:]
    return h == d or h.endswith("." + d)


# ---------------------------------------------------------------- 文本
_WS = re.compile(r"[ \t  -​]+")


def clean_ws(s: str) -> str:
    if not s:
        return ""
    s = s.replace("\r", "")
    s = _WS.sub(" ", s)
    s = re.sub(r"\n\s*\n\s*\n+", "\n\n", s)
    return s.strip()


def one_line(s: str, n: int = 300) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return s[:n]


def strip_accents(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.replace("ø", "o").replace("Ø", "O").replace("ß", "ss").replace("æ", "ae").replace("ł", "l")


def norm_name(s: str) -> str:
    s = strip_accents(s).lower()
    s = re.sub(r"[^a-z\s\-']", " ", s)
    return re.sub(r"\s+", " ", s).strip()


_GENDER_TAG = re.compile(
    r"\s*[\(\[]\s*(?:[fmwdxnai]\s*[/_|,\\]\s*){1,4}[fmwdxnai]\s*[\)\]]"
    r"|\s*\((?:all genders?|alle geschlechter|gn\*?|m/w/d|w/m/d)\)", re.I)


def clean_title(t: str) -> str:
    t = one_line(t, 400)
    t = re.sub(r"^(job details|view job|job|vacancy|position|open positions?|new position|we are hiring|"
               r"hiring|job offer|job opening|opening)\s*[:：\-–!]\s*", "", t, flags=re.I)
    t = _GENDER_TAG.sub("", t)
    t = re.sub(r"\s*[:\-–|]\s*(jobs?\.ac\.uk|linkedin|nature careers|euraxess|indeed).*$", "", t, flags=re.I)
    return t.strip(" -–|:")


_STOP = {"the", "a", "an", "of", "in", "on", "for", "and", "at", "to", "with", "on", "de", "der",
         "die", "und", "position", "positions", "job", "vacancy", "opening", "m", "f", "d", "x", "w"}


def title_tokens(t: str) -> set[str]:
    t = strip_accents(clean_title(t)).lower()
    toks = re.findall(r"[a-z0-9]+", t)
    return {x for x in toks if x not in _STOP and len(x) > 1}


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def text_hash(s: str) -> str:
    return sha1(re.sub(r"\s+", " ", (s or "")).strip().lower())[:16]
