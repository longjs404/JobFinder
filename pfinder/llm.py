"""可选：OpenAI 兼容大模型（DeepSeek / 通义千问 / Kimi / 本地 Ollama 等）。

不配置也能完整使用；配置后用于：岗位中文摘要、套磁邮件草稿、PI 识别复核。
所有输出只作辅助，原文证据始终保留。
"""
from __future__ import annotations

import json
import re

import httpx

from urllib.parse import urlsplit
from . import config, engine
from .netclient import _proxy

PRESETS = {
    "deepseek": {"base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat"},
    "qwen": {"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus"},
    "kimi": {"base_url": "https://api.moonshot.cn/v1", "model": "moonshot-v1-8k"},
    "zhipu": {"base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4-flash"},
    "ollama": {"base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b"},
}


def custom():
    url = config.get('llm.base_url') or ''
    if not (config.get('llm.enabled') and url and config.get('llm.model')):
        return False
    return bool((config.get('llm.api_key') or '').strip()) or urlsplit(url).hostname in ('localhost','127.0.0.1','::1')


def enabled() -> bool:
    return custom() or engine.enabled()


def chat(system: str, user: str, max_tokens: int = 900, temperature: float = 0.2) -> str:
    if not enabled():
        raise RuntimeError("未配置大模型")
    configured = custom()
    if not configured:
        engine.prepare()
    base = config.get("llm.base_url").rstrip("/") if configured else engine.URL
    headers = {"Content-Type": "application/json"}
    if configured and config.get("llm.api_key"):
        headers["Authorization"] = f"Bearer {config.get('llm.api_key')}"
    body = {"model": config.get("llm.model") if configured else engine.ALIAS, "messages": [{"role": "system", "content": system},
                                                         {"role": "user", "content": user}],
            "temperature": temperature, "max_tokens": max_tokens}
    local = urlsplit(base).hostname in ("127.0.0.1", "localhost", "::1")
    kw = {"timeout": float(config.get("llm.timeout_s", 60))}
    if local:
        kw.update(trust_env=False, timeout=150.0)
    if not local and _proxy():
        kw["proxy"] = _proxy()
    with httpx.Client(**kw) as c:
        r = c.post(f"{base}/chat/completions", headers=headers, json=body)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"].strip()


def test() -> dict:
    try:
        out = chat("You are a test endpoint.", "Reply with the single word: OK", max_tokens=5)
        return {"ok": True, "reply": out}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:300]}


def summarize_job(title: str, desc: str) -> str:
    if not enabled():
        return ""
    sys_p = ("你是学术招聘信息整理助手。只根据给定原文，用简体中文输出要点，不得编造原文没有的信息；"
             "原文没写的项写“未注明”。格式：\n研究内容：…\n要求：…\n合同/时长：…\n截止：…\n待遇：…\n联系人：…")
    try:
        return chat(sys_p, f"标题：{title}\n\n原文：\n{desc[:9000]}", max_tokens=600)
    except Exception:
        return ""


def extract_pis(text: str) -> list[dict]:
    """返回 [{name, role, evidence}]，并校验人名和证据确实出现在原文里。"""
    if not enabled():
        return []
    sys_p = ("Extract people named in this academic job ad who will supervise or host the position (PI), "
             "co-PIs, and scientific contacts. Exclude HR/administrative contacts. Return JSON only: "
             '{"people":[{"name":"...","role":"pi|co_pi|contact","evidence":"exact sentence from the text"}]}. '
             "Never invent names.")
    try:
        out = chat(sys_p, text[:9000], max_tokens=500, temperature=0)
    except Exception:
        return []
    m = re.search(r"\{.*\}", out, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return []
    low = re.sub(r"\s+", " ", text).lower()
    res = []
    for p in data.get("people", []) or []:
        nm = (p.get("name") or "").strip()
        ev = re.sub(r"\s+", " ", p.get("evidence") or "").strip()
        if not nm or nm.lower() not in low:
            continue
        if ev and ev[:60].lower() not in low:
            ev = ""
        res.append({"name": nm, "role": p.get("role") or "contact", "evidence": ev})
    return res


def draft_email(tp: dict, job_title: str = "") -> str:
    if not enabled():
        return ""
    sys_p = ("You help a PhD candidate write a concise, specific cold email (180-230 words) to a professor about "
             "postdoc opportunities. Use only the facts provided. Mention 1-2 of the professor's papers or projects "
             "by name, connect them to the candidate's work, ask about openings or co-developing a fellowship "
             "application. Plain, confident academic English, no flattery, no em dashes.")
    user = json.dumps({"professor": tp.get("name"), "institution": tp.get("institution"),
                       "papers": [{"title": p["title"], "year": p["year"], "venue": p["venue"]}
                                  for p in tp.get("papers_to_mention", [])[:3]],
                       "projects": [{"title": p.get("title"), "label": p.get("label") or p.get("hat")}
                                    for p in tp.get("projects", [])[:3]],
                       "shared_keywords": tp.get("shared_keywords", []), "job_title": job_title,
                       "candidate": tp.get("my_bio")}, ensure_ascii=False)
    try:
        return chat(sys_p, user, max_tokens=700, temperature=0.4)
    except Exception as e:
        return f"（生成失败：{e}）"
