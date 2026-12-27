"""配置：默认值 + data/config.json 覆盖。

所有模块都通过 config.get("a.b.c") 读取“当前值”，设置页保存后立即生效，
不会出现旧版那种 import 时捕获旧字典导致改了不生效的问题。

关键词语法（topics.groups 内）：
  - 小写普通词：不区分大小写，整词匹配；空格/连字符可互换
  - 结尾 *：词干匹配，如 hydrolog* 可匹配 hydrology / hydrological / Hydrologie
  - 前缀 CS:：区分大小写，如 CS:AI
  - 后缀 |w：该词的权重系数，如 "hydrogeolog*|0.5"
"""
from __future__ import annotations

import copy
import json
import threading
from typing import Any

from . import paths

_lock = threading.RLock()

DEFAULTS: dict[str, Any] = {
    "server": {"host": "127.0.0.1", "port": 8766, "open_browser": True},

    # New installations have no personal profile. Local data/config.json overrides these fields.
    "profile": {
        "name": "", "affiliation": "", "phd_expected": "", "bio": "",
        "keywords": {}, "prefer_regions": [], "avoid_meteorology_groups": False,
    },

    # ---------------- 采集范围 ----------------
    "scope": {
        # 院校扫描启用的地区：europe / north_america / oceania / asia / middle_east
        "regions": ["europe", "north_america", "oceania", "asia", "middle_east"],
        "max_qs": 200,                 # 只扫描 QS 前 N（approx）
        "include_discipline_strong": True,   # 包含 QS200 外但水文学科强的院校
        "include_institutes": True,          # 包含研究所（Helmholtz、NCAR、WSL...）
        # 岗位列表默认显示的职位类型
        "visible_position_types": ["postdoc", "researcher", "unknown"],
        "hide_expired": True,
    },

    # ---------------- 主题分类（排除化学、地质；保留模型/冻土/机器学习） ----------------
    "topics": {
        "groups": {
            "hydro": {
                "label": "水文", "weight": 3.0, "positive": True,
                "terms": [
                    "hydrolog*", "hydrometeorolog*", "hydroclimat*", "ecohydrolog*",
                    "catchment*", "watershed*", "river basin*", "streamflow*", "stream flow",
                    "runoff", "river discharge", "flood*", "drought*", "groundwater",
                    "soil moisture", "evapotranspiration", "water resource*", "water cycle",
                    "water balance", "water security", "terrestrial water storage",
                    "snowmelt", "snow hydrology", "precipitation", "rainfall",
                    "inundation", "hydrodynamic*", "water management", "river*|0.5",
                    "grundwasser", "hochwasser", "abfluss", "grondwater",
                ],
            },
            "cryo": {
                "label": "冻土/冰冻圈", "weight": 2.5, "positive": True,
                "terms": [
                    "permafrost", "frozen ground", "frozen soil*", "active layer",
                    "thaw*", "cryospher*", "glacier*", "glaciolog*", "periglacial",
                    "snow*|0.5", "arctic|0.5", "third pole", "tibetan plateau", "high mountain asia",
                    "himalaya*", "mountain hydrolog*", "alpine|0.5",
                ],
            },
            "ml": {
                "label": "机器学习/AI", "weight": 2.5, "positive": True,
                "terms": [
                    "machine learning", "deep learning", "neural network*", "artificial intelligence",
                    "CS:AI", "lstm", "transformer*", "graph neural", "foundation model*",
                    "physics-informed", "differentiable", "hybrid model*", "data-driven",
                    "emulator*", "surrogate model*", "explainable", "xai", "random forest*",
                    "computer vision", "large language model*", "generative",
                ],
            },
            "model": {
                "label": "模型/方法", "weight": 1.5, "positive": True,
                "terms": [
                    "hydrological model*", "land surface model*", "earth system model*",
                    "process-based model*", "numerical model*", "data assimilation",
                    "remote sensing", "satellite*|0.5", "uncertainty quantification",
                    "model*|0.3", "simulation*|0.3", "reanalysis", "downscaling",
                ],
            },
            "climate_ok": {
                "label": "气候影响（可接受）", "weight": 1.0, "positive": True,
                "terms": [
                    "climate change impact*", "climate impact*", "extreme*|0.5", "compound event*",
                    "atmospheric river*", "monsoon", "land-atmosphere", "climate risk*",
                ],
            },
            "chem": {
                "label": "化学方向", "weight": 3.0, "positive": False,
                "terms": [
                    "chemistry", "chemical*", "geochemi*", "hydrochemi*", "biogeochemi*",
                    "isotope geochemi*", "contaminant*", "pollut*", "wastewater",
                    "water treatment", "desalination", "membrane*", "catalys*", "catalyst*",
                    "electrochemi*", "spectrometr*", "toxicolog*", "microplastic*", "pfas",
                    "water quality", "nutrient*", "organic matter", "mass spectrometry",
                ],
            },
            "geo": {
                "label": "地质方向", "weight": 3.0, "positive": False,
                "terms": [
                    "geology", "geological", "petrolog*", "mineralog*", "tectonic*",
                    "sedimentolog*", "stratigraph*", "volcan*", "seismolog*", "seismic",
                    "geodynamic*", "paleontolog*", "geochronolog*", "structural geology",
                    "ore deposit*", "mining engineering", "mineral exploration", "petroleum", "rock mechanic*", "geothermal",
                    "hydrogeolog*|0.5", "geophysic*|0.5", "magma*", "fault zone*",
                ],
            },
            "meteo": {
                "label": "气象主导", "weight": 1.5, "positive": False,
                "terms": [
                    "meteorolog*", "atmospheric chemistry", "aerosol*", "cloud physics",
                    "cloud microphysics", "boundary layer", "air quality", "numerical weather prediction",
                    "atmospheric dynamics", "stratospher*", "ozone",
                ],
            },
            "offtopic": {
                "label": "无关领域", "weight": 2.0, "positive": False,
                "terms": [
                    "biomedical", "clinical", "cancer", "neuroscien*", "astronom*", "astrophys*",
                    "particle physics", "quantum", "finance", "economics", "marine biolog*",
                ],
            },
        },
    },

    # ---------------- 搜索引擎（院校 site: 扫描、ATS 扫描、关注 PI） ----------------
    "search": {
        "engine": "google",           # google | bing | duckduckgo
        "position_terms": ["postdoc", "postdoctoral", "\"post-doctoral\"", "\"research fellow\"",
                           "\"research associate\""],
        "topic_terms": ["hydrology", "hydrological", "\"water resources\"", "groundwater",
                        "catchment", "permafrost", "flood", "drought", "runoff", "\"soil moisture\""],
        "time_filter": "m3",          # '' | d | w | m | m3 | m6 | y（Google tbs=qdr:...）
        "results_pages": 1,           # 每个查询翻几页
        "institutions_per_run": 40,   # 每次院校扫描轮转多少所，避免一次触发大量验证码
    },

    # ---------------- 招聘网站 ----------------
    "boards": {
        "keywords": ["hydrology", "hydrological", "permafrost", "water resources", "flood"],
        "max_pages": 2,
    },

    # ---------------- 领英 ----------------
    "linkedin": {
        "enabled": True,
        "queries": [
            {"keywords": "postdoc hydrology", "location": "European Union"},
            {"keywords": "postdoctoral hydrology", "location": "United States"},
            {"keywords": "postdoc hydrological modelling machine learning", "location": "Europe"},
            {"keywords": "postdoc permafrost", "location": "Worldwide"},
            {"keywords": "postdoc water resources", "location": "Switzerland"},
            {"keywords": "postdoc hydrology", "location": "United Kingdom"},
            {"keywords": "postdoctoral hydrology", "location": "Canada"},
        ],
        "time_posted": "r2592000",    # 近 30 天；留空不限
        "max_pages": 2,
    },

    # ---------------- 限速与浏览器 ----------------
    "rate": {
        "default_delay": [3, 6],      # 同一域名两次请求之间的间隔（秒，随机）
        "google_delay": [15, 30],
        "bing_delay": [8, 15],
        "duckduckgo_delay": [8, 15],
        "linkedin_delay": [8, 15],
        "google_max_per_hour": 60,
        "browser_concurrency": 1,     # 同时开几个工作标签页
        "direct_workers": 4,          # 服务端直连抓取线程数
        "page_timeout_s": 45,
        "captcha_timeout_s": 900,     # 等你手动过验证的最长时间
        "settle_ms": 2000,            # 页面加载完成后再等待（SPA 渲染）
        "refetch_days": 7,            # 已抓页面多少天内不重复抓
    },

    # ---------------- 抓取方式 ----------------
    "fetch": {
        # auto：普通页面先用服务端直连（快），被拦截/需要 JS 时自动改用你的 Chrome
        # browser：全部用你的 Chrome
        "mode": "auto",
        "browser_only_domains": [
            "google.com", "bing.com", "duckduckgo.com", "linkedin.com", "academicpositions.com",
            "scholarshipdb.net", "euraxess.ec.europa.eu", "jobs.ac.uk", "academictransfer.com",
            "myworkdayjobs.com", "varbi.com", "oraclecloud.com", "successfactors.com",
        ],
        "archive_html": True,         # 保存岗位原文 HTML（广告下架后仍可查看）
        "follow_listing_depth": 1,    # 搜索结果是列表页时，向下钻取几层
        "fetch_all_candidates": False, # False：标题明显是 PhD/教职/化学地质的不抓详情
    },

    # ---------------- PI 画像 ----------------
    "enrich": {
        "auto": True,
        "openalex_mailto": "",
        "openalex_api_key": "",
        "use_orcid": True,
        "min_relevance": "related",   # 只对 core/related 岗位的 PI 做画像
        "homepage_search": True,      # 用搜索引擎找 PI 主页（走你的 Chrome）
    },

    # ---------------- 可选：大模型（OpenAI 兼容接口） ----------------
    "llm": {
        "enabled": False,
        "base_url": "",               # 例：https://api.deepseek.com/v1
        "api_key": "",
        "model": "",                  # 例：deepseek-chat / qwen-plus
        "use_for_pi": True,
        "use_for_summary": True,
        "timeout_s": 60,
    },

    # ---------------- 定时任务 ----------------
    "schedule": {
        "enabled": False,
        "time": "21:00",
        "kinds": ["boards", "linkedin", "watchlist", "institutions", "ats"],
    },

    # ---------------- 评分权重 ----------------
    "scoring": {
        "job": {"topic": 40, "profile": 10, "position": 10, "institution": 15,
                "region": 5, "pi": 15, "timeliness": 5},
        "pi": {"overlap": 25, "ai": 15, "cryo": 10, "cns": 20, "grants": 15,
               "activity": 10, "region": 5, "meteo_penalty": 15},
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k not in ("keywords",):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


_CFG: dict[str, Any] = {}


def load() -> dict:
    global _CFG
    with _lock:
        data = {}
        if paths.CONFIG_PATH.exists():
            try:
                data = json.loads(paths.CONFIG_PATH.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        _CFG = _deep_merge(DEFAULTS, data)
        return _CFG


def all() -> dict:  # noqa: A001 - 有意命名
    with _lock:
        if not _CFG:
            load()
        return copy.deepcopy(_CFG)


def get(path: str, default: Any = None) -> Any:
    with _lock:
        if not _CFG:
            load()
        cur: Any = _CFG
        for part in path.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return default
        return copy.deepcopy(cur)


def update(partial: dict) -> dict:
    """深度合并保存（只写与默认值不同的部分也可以，这里简单写全量）。"""
    global _CFG
    with _lock:
        if not _CFG:
            load()
        _CFG = _deep_merge(_CFG, partial)
        paths.CONFIG_PATH.write_text(json.dumps(_CFG, ensure_ascii=False, indent=2), encoding="utf-8")
        return copy.deepcopy(_CFG)


def replace(full: dict) -> dict:
    global _CFG
    with _lock:
        _CFG = _deep_merge(DEFAULTS, full)
        paths.CONFIG_PATH.write_text(json.dumps(_CFG, ensure_ascii=False, indent=2), encoding="utf-8")
        return copy.deepcopy(_CFG)


def reset() -> dict:
    global _CFG
    with _lock:
        _CFG = copy.deepcopy(DEFAULTS)
        paths.CONFIG_PATH.write_text(json.dumps(_CFG, ensure_ascii=False, indent=2), encoding="utf-8")
        return copy.deepcopy(_CFG)
