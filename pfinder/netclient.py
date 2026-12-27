"""服务端直连 HTTP：自动使用系统代理（Windows 注册表里的 Clash/V2Ray 代理也能读到），
失败时可通过你的 Chrome 扩展代为请求（走浏览器的网络与代理）。"""
from __future__ import annotations

import base64
import gzip
import json
import os
import threading
import time
import urllib.request

import httpx

from . import config, paths
from .util import log, sha1

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/142.0.0.0 Safari/537.36")
_lock = threading.Lock()
_clients: dict[str, httpx.Client] = {}


def _proxy() -> str | None:
    p = (config.get("net.proxy", "") or "").strip()
    if p.lower() == "none":
        return None
    if p:
        return p
    # 环境变量已有代理时交给 httpx 自己处理（trust_env）
    if any(os.environ.get(k) for k in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy")):
        return None
    try:
        sysp = urllib.request.getproxies()  # Windows 下会读取注册表里的系统代理
    except Exception:
        sysp = {}
    return sysp.get("https") or sysp.get("http")


def client() -> httpx.Client:
    key = _proxy() or "-"
    with _lock:
        c = _clients.get(key)
        if c is None:
            kw = dict(timeout=httpx.Timeout(25.0, connect=12.0), follow_redirects=True,
                      headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
                      trust_env=True, http2=False)
            if key != "-":
                kw["proxy"] = key
            c = httpx.Client(**kw)
            _clients[key] = c
        return c


def fetch(url: str, accept: str = "text/html,application/xhtml+xml,*/*;q=0.8", timeout: float = 25) -> dict:
    """返回 {ok, status, final_url, content_type, text, bytes_b64?, error}"""
    try:
        r = client().get(url, headers={"Accept": accept}, timeout=timeout)
        ct = r.headers.get("content-type", "")
        out = {"ok": True, "status": r.status_code, "final_url": str(r.url), "content_type": ct}
        if "pdf" in ct or url.lower().endswith(".pdf"):
            out["bytes_b64"] = base64.b64encode(r.content[:15_000_000]).decode()
        else:
            out["text"] = r.text[:4_000_000]
        return out
    except httpx.HTTPError as e:
        return {"ok": False, "status": None, "error": f"{type(e).__name__}: {e}"[:300]}


def _cache_file(key: str):
    return paths.CACHE_DIR / f"{sha1(key)}.json.gz"


def get_json(url: str, params: dict | None = None, ttl_s: float = 7 * 86400, use_bridge: bool = True,
             headers: dict | None = None) -> dict | list | None:
    full = str(httpx.URL(url, params=params or {}))
    cf = _cache_file(full)
    if ttl_s and cf.exists() and time.time() - cf.stat().st_mtime < ttl_s:
        try:
            return json.loads(gzip.decompress(cf.read_bytes()))
        except Exception:
            pass
    data = None
    err = ""
    for attempt in range(3):
        try:
            r = client().get(full, headers={"Accept": "application/json", **(headers or {})}, timeout=30)
            if r.status_code == 429 or r.status_code >= 500:
                err = f"HTTP {r.status_code}"
                time.sleep(2 + attempt * 3)
                continue
            if r.status_code >= 400:
                err = f"HTTP {r.status_code}: {r.text[:200]}"
                break
            data = r.json()
            break
        except (httpx.HTTPError, ValueError) as e:
            err = f"{type(e).__name__}: {e}"
            if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout, httpx.ProxyError)):
                break
            time.sleep(1.5)
    if data is None and use_bridge:
        from .bridge import bridge
        b = bridge()
        if b.connected():
            res = b.fetch_via_browser(full, timeout=60)
            if res.get("ok") and res.get("text"):
                try:
                    data = json.loads(res["text"])
                except ValueError:
                    data = None
    if data is None:
        log().warning("get_json failed %s: %s", full[:160], err)
        raise RuntimeError(err or "request failed")
    try:
        cf.write_bytes(gzip.compress(json.dumps(data).encode()))
    except OSError:
        pass
    return data


def pdf_to_text(b64: str) -> str:
    try:
        import io
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(base64.b64decode(b64)))
        return "\n".join((p.extract_text() or "") for p in reader.pages[:20])
    except Exception as e:  # pragma: no cover
        log().warning("pdf parse failed: %s", e)
        return ""
