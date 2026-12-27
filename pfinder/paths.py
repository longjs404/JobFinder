"""路径集中管理。数据目录可用环境变量 PF_DATA_DIR 覆盖（测试用）。"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RES_DIR = ROOT / "resources"
WEB_DIR = ROOT / "web"
EXT_DIR = ROOT / "chrome_extension"


def data_dir() -> Path:
    return Path(os.environ.get("PF_DATA_DIR") or (ROOT / "data"))


DATA_DIR = data_dir()
DB_PATH = DATA_DIR / "postdoc.db"
CONFIG_PATH = DATA_DIR / "config.json"
PAGES_DIR = DATA_DIR / "pages"        # 岗位原文 HTML 存档（gzip）
CACHE_DIR = DATA_DIR / "cache"        # API 响应缓存
LOG_DIR = DATA_DIR / "logs"
EXPORT_DIR = DATA_DIR / "exports"
USER_RES_DIR = DATA_DIR / "resources"  # 用户可编辑的数据表副本（院校、数据源）


def ensure_dirs() -> None:
    for d in (DATA_DIR, PAGES_DIR, CACHE_DIR, LOG_DIR, EXPORT_DIR, USER_RES_DIR):
        d.mkdir(parents=True, exist_ok=True)


ensure_dirs()
