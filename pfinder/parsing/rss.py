"""RSS / Atom 解析（Madgex 系招聘站：Nature Careers、AGU、THE 都提供 RSS）。"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from ..util import canonical_url, one_line
from .dates import parse_date, to_iso
from .html import html_to_text


def _t(el, tag):
    x = el.find(tag)
    return (x.text or "").strip() if x is not None and x.text else ""


def parse_feed(xml_text: str) -> list[dict]:
    if not xml_text:
        return []
    xml_text = re.sub(r"^[^<]+", "", xml_text.strip())
    try:
        root = ET.fromstring(xml_text.encode("utf-8", "ignore"))
    except ET.ParseError:
        return []
    items = []
    ns_atom = "{http://www.w3.org/2005/Atom}"
    for it in root.iter("item"):
        title = _t(it, "title")
        link = _t(it, "link") or _t(it, "guid")
        desc = html_to_text(_t(it, "description"))
        pub = _t(it, "pubDate")
        org = ""
        m = re.match(r"^(.{3,120}?):\s+(.+)$", title)
        if m and not re.search(r"(post[\s\-]?doc|ph\.?d|position|fellowship|vacanc|job)", m.group(1), re.I):
            org, title = m.group(1).strip(), m.group(2).strip()
        items.append({"url": link, "canon": canonical_url(link), "title": one_line(title, 300),
                      "org": org, "snippet": one_line(desc, 600),
                      "posted": to_iso(parse_date(pub)) if pub else ""})
    for it in root.iter(ns_atom + "entry"):
        title = _t(it, ns_atom + "title")
        l = it.find(ns_atom + "link")
        link = l.get("href") if l is not None else ""
        desc = html_to_text(_t(it, ns_atom + "summary") or _t(it, ns_atom + "content"))
        pub = _t(it, ns_atom + "updated") or _t(it, ns_atom + "published")
        items.append({"url": link, "canon": canonical_url(link), "title": one_line(title, 300), "org": "",
                      "snippet": one_line(desc, 600), "posted": to_iso(parse_date(pub)) if pub else ""})
    return [i for i in items if i["url"].startswith("http")]
