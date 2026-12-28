"""LinkHub v1 file transport. Shared conventions and helpers from HydroSpeak Hub."""
import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

def default_dir() -> Path:
    home = os.environ.get("USERPROFILE") or os.environ.get("HOME") or str(Path.home())
    setting = Path(home) / ".longjs-linkhub.json"
    try:
        cfg = json.loads(setting.read_text("utf-8"))
        if isinstance(cfg, dict) and cfg.get("version") == 1 and isinstance(cfg.get("directory"), str):
            folder = Path(cfg["directory"])
            if folder.is_absolute():
                return folder
    except (ValueError, OSError):
        pass
    if os.name=='nt':
        return Path(__file__).resolve().parents[2]/'LinkHub'
    return Path(home) / "Documents" / "LinkHub"


def clean_doi(doi: str) -> str:
    return re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", doi.strip().lower()).strip()


def _iso_local(t: float | None = None) -> str:
    return datetime.fromtimestamp(t if t is not None else time.time()).astimezone().isoformat(timespec="seconds")



ROUTES = json.loads(Path(__file__).with_name("routes.json").read_text("utf-8"))
_lock = threading.RLock()


def read(path, fmt):
    try:
        obj = json.loads(path.read_text("utf-8-sig"))
        if isinstance(obj, dict) and obj.get("format") == fmt and obj.get("version") == 1:
            return obj
    except (OSError, ValueError):
        pass
    return {}


def write(path, obj):
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)


class Hub:
    def __init__(self, app, root=None):
        if not re.fullmatch("[a-z0-9_-]+", app):
            raise ValueError("无效应用编号")
        self.app = app
        self.root = Path(root or os.environ.get("LINKHUB_DIR") or default_dir())

    def register(self, name, version, accepts=()):
        write(self.root / "apps" / (self.app + ".json"),
              dict(format="linkhub-app", version=1, app=self.app, name=name, scheme="",
                   app_version=version, updated=_iso_local(), accepts=list(accepts)))

    def registry(self):
        result = {}
        for app, routes in ROUTES.items():
            obj = read(self.root / "apps" / (app + ".json"), "linkhub-app")
            if obj.get("app") != app or not isinstance(obj.get("accepts"), list):
                obj = {}
            result[app] = dict(version=obj.get("app_version", ""), registered=bool(obj),
                               routes={k: label for k, label in routes.items() if k in obj.get("accepts", [])})
        return result

    def plan(self):
        data = read(self.root / "reviewme" / "plan.json", "reviewme-plan")
        goals = data.get("goals")
        week = data.get("week")
        return dict(updated=data.get("updated",""), goals=[g for g in goals if isinstance(g, dict) and isinstance(g.get("title"), str)]
                    if isinstance(goals, list) else [], week=week if isinstance(week, dict) else {})

    def deliver(self, target, kind, uid, title, text, link, extra, refs):
        if kind not in self.registry().get(target, {}).get("routes", {}):
            raise ValueError("目标应用尚未登记此功能，请检查 LinkHub 目录和软件版本")
        if not re.fullmatch("[a-z0-9_-]+", uid):
            raise ValueError("条目编号无效")
        item = dict(format="linkhub-item", version=1, id=uid, to=target, created=_iso_local(),
                    kind=kind, title=title, text=text, link=link, extra=extra, refs=refs)
        item["from"] = self.app
        write(self.root / "inbox" / target / (uid + ".json"), item)

    def activity(self, uid, kind, title, link):
        with _lock:
            stamp = _iso_local()
            day, month = stamp[:10], stamp[:7]
            path = self.root / "activity" / self.app / (month + ".json")
            data = read(path, "linkhub-activity")
            if path.exists() and (data.get("app") != self.app or not isinstance(data.get("days"), dict)):
                raise ValueError("活动文件格式不兼容，已保留原件")
            days = data.get("days", {})
            records = days.setdefault(day, [])
            if not isinstance(records, list) or any(not isinstance(r, dict) for r in records):
                raise ValueError("活动记录格式异常")
            days[day] = [r for r in records if r.get("id") != uid] + [
                dict(id=uid, kind=kind, time=stamp, title=title, link=link, count=1, refs=[])]
            write(path, dict(format="linkhub-activity", version=1, app=self.app, month=month,
                             updated=stamp, days=days))
