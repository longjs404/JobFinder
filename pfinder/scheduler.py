"""每日定时采集（纯线程实现，无额外依赖）。电脑/软件没开时错过的那次，会在下次启动后补跑。"""
from __future__ import annotations

import threading
import time
from datetime import datetime

from . import config, db

_started = False


def _due(now: datetime) -> bool:
    if db.get_meta("work_mode") == "other" or not config.get("schedule.enabled", True):
        return False
    hh, mm = (config.get("schedule.time", "21:00") or "21:00").split(":")[:2]
    target = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
    last = db.get_meta("schedule_last_date", "")
    today = now.strftime("%Y-%m-%d")
    return now >= target and last != today


def _loop() -> None:
    from .pipeline import start_campaign
    time.sleep(30)
    while True:
        try:
            now = datetime.now()
            if _due(now):
                db.set_meta("schedule_last_date", now.strftime("%Y-%m-%d"))
                kinds = config.get("schedule.kinds", []) or ["boards"]
                for k in kinds:
                    start_campaign(k)
                db.add_log("info", "schedule", f"定时采集已启动：{kinds}")
        except Exception as e:  # pragma: no cover
            db.add_log("error", "schedule", f"定时任务失败：{e}")
        time.sleep(60)


def start() -> None:
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="scheduler").start()
