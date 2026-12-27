"""任务队列与浏览器桥。

- 任务存在 SQLite（重启不丢），领取时按 优先级 + 域名限速 + 每小时 Google 上限 挑选。
- 浏览器任务由 Chrome 扩展长轮询领取；直连任务由服务端线程领取。
- 验证码：扩展上报 captcha → 任务进入 waiting_user，同域其他任务暂停，界面弹提醒；
  你在 Chrome 里完成验证后扩展自动继续，或在界面点“跳过”。
"""
from __future__ import annotations

import random
import threading
import time
from collections import Counter, deque
from typing import Any, Callable

from . import config, db
from .util import canonical_url, domain_group, host_matches, jdump, jload, log, now, reg_domain

ACTIVE = ("pending", "running", "waiting_user")


class Bridge:
    def __init__(self) -> None:
        self.cv = threading.Condition()
        self.cooldown: dict[str, float] = {}
        self.paused_groups: dict[str, float] = {}
        self.running_groups: Counter = Counter()
        self.google_starts: deque = deque()
        self.clients: dict[str, dict] = {}
        self.control: dict[int, str] = {}
        self.alerts: dict[int, dict] = {}
        self.waiters: dict[int, tuple[threading.Event, dict]] = {}
        self.backoff_until: dict[str, float] = {}
        self.paused = False
        self.handler: Callable[[dict, dict], None] | None = None
        self.learned_browser: set[str] = set(db.get_meta("learned_browser_domains", []) or [])

    # ------------------------------------------------------------ 入队
    def _executor_for(self, url: str, executor: str) -> str:
        if executor in ("browser", "direct"):
            return executor
        if config.get("fetch.mode", "auto") == "browser":
            return "browser"
        g = domain_group(url)
        rd = reg_domain(url) if "://" in url else g
        for d in config.get("fetch.browser_only_domains", []) or []:
            d = d.lower().strip()
            if not d:
                continue
            if host_matches(url, d) or (g in ("google", "bing", "duckduckgo", "linkedin") and d.startswith(g + ".")):
                return "browser"
        if rd in self.learned_browser:
            return "browser"
        return "direct"

    def enqueue(self, url: str, purpose: str, *, executor: str = "auto", kind: str = "page",
                priority: int = 50, options: dict | None = None, meta: dict | None = None,
                campaign_id: int | None = None, max_attempts: int = 2) -> int | None:
        if not url or not url.startswith("http"):
            return None
        canon = canonical_url(url)
        ex = self._executor_for(url, executor)
        t = now()
        tid = db.insert("tasks", {
            "campaign_id": campaign_id, "executor": ex, "kind": kind, "url": url, "canon": canon,
            "dgroup": domain_group(url), "purpose": purpose, "priority": int(priority), "state": "pending",
            "attempts": 0, "max_attempts": max_attempts, "options": jdump(options or {}),
            "meta": jdump(meta or {}), "created_at": t, "updated_at": t,
        }, or_ignore=True)
        if tid:
            with self.cv:
                self.cv.notify_all()
        return tid

    # ------------------------------------------------------------ 领取
    def _delay_for(self, group: str) -> float:
        rate = config.get("rate", {}) or {}
        rng = rate.get(f"{group}_delay") or rate.get("default_delay") or [3, 6]
        lo, hi = float(rng[0]), float(rng[-1])
        d = random.uniform(lo, max(lo, hi))
        if self.backoff_until.get(group, 0) > now():
            d *= 4
        return d

    def _eligible(self, row: dict, t: float) -> bool:
        g = row["dgroup"] or ""
        if self.cooldown.get(g, 0) > t:
            return False
        if self.paused_groups.get(g, 0) > t:
            return False
        if self.running_groups[g] > 0:
            return False
        if g == "google":
            cap = int(config.get("rate.google_max_per_hour", 60) or 60)
            while self.google_starts and t - self.google_starts[0] > 3600:
                self.google_starts.popleft()
            if len(self.google_starts) >= cap:
                return False
        return True

    def _pick(self, executor: str) -> dict | None:
        if self.paused:
            return None
        t = now()
        rows = db.q("SELECT id, dgroup FROM tasks WHERE state='pending' AND executor=? "
                    "ORDER BY priority DESC, id ASC LIMIT 400", (executor,))
        for r in rows:
            if not self._eligible(r, t):
                continue
            n = db.ex("UPDATE tasks SET state='running', started_at=?, updated_at=?, attempts=attempts+1 "
                      "WHERE id=? AND state='pending'", (t, t, r["id"]))
            if n:
                g = r["dgroup"] or ""
                self.running_groups[g] += 1
                if g == "google":
                    self.google_starts.append(t)
                return self.get(r["id"])
        return None

    def _next_wait(self, executor: str) -> float:
        t = now()
        nxt = [v - t for v in list(self.cooldown.values()) + list(self.paused_groups.values()) if v > t]
        return max(0.3, min(nxt) if nxt else 2.0)

    def next_task(self, executor: str, wait_s: float = 20.0, client_id: str = "") -> dict | None:
        deadline = time.time() + wait_s
        while True:
            with self.cv:
                task = self._pick(executor)
                if task:
                    if client_id:
                        db.update("tasks", task["id"], {"client_id": client_id})
                    return task
                left = deadline - time.time()
                if left <= 0:
                    return None
                self.cv.wait(timeout=min(left, self._next_wait(executor)))

    # ------------------------------------------------------------ 状态 / 完成
    def get(self, task_id: int) -> dict | None:
        r = db.one("SELECT * FROM tasks WHERE id=?", (task_id,))
        if r:
            r["options"] = jload(r["options"], {})
            r["meta"] = jload(r["meta"], {})
        return r

    def status(self, task_id: int, state: str, detail: str = "", url: str = "") -> str:
        """扩展上报中间状态，返回控制指令 continue / skip。"""
        task = self.get(task_id)
        if not task:
            return "abort"
        if state in ("captcha", "login"):
            with self.cv:
                g = task["dgroup"] or ""
                self.paused_groups[g] = now() + float(config.get("rate.captcha_timeout_s", 900))
                if task_id not in self.alerts:
                    self.alerts[task_id] = {"task_id": task_id, "kind": state, "url": url or task["url"],
                                            "dgroup": g, "since": now(), "detail": detail}
                    db.add_log("warn", "captcha", f"{'需要人机验证' if state == 'captcha' else '需要登录'}：{url or task['url']}")
            db.ex("UPDATE tasks SET state='waiting_user', status_detail=?, updated_at=? WHERE id=?",
                  (detail or state, now(), task_id))
        else:
            if task_id in self.alerts:
                self._clear_alert(task_id)
            db.ex("UPDATE tasks SET state='running', status_detail=?, updated_at=? WHERE id=? "
                  "AND state IN ('running','waiting_user')", (detail or state, now(), task_id))
        return self.control.get(task_id, "continue")

    def _clear_alert(self, task_id: int) -> None:
        with self.cv:
            a = self.alerts.pop(task_id, None)
            if a:
                self.paused_groups.pop(a["dgroup"], None)
                self.cv.notify_all()

    def complete(self, task_id: int, result: dict) -> None:
        task = self.get(task_id)
        if not task:
            return
        ok = bool(result.get("ok", True)) and not result.get("error")
        err = result.get("error") or ""
        blockers = result.get("blockers") or {}
        g = task["dgroup"] or ""
        if task_id in self.alerts:
            self._clear_alert(task_id)
            if not ok:
                self.backoff_until[g] = now() + 1800
        with self.cv:
            if self.running_groups[g] > 0:
                self.running_groups[g] -= 1
            self.cooldown[g] = now() + self._delay_for(g)
            self.control.pop(task_id, None)
            self.cv.notify_all()
        state = "done" if ok else ("skipped" if err == "skipped_by_user" else "failed")
        # 失败可重试
        if not ok and err not in ("skipped_by_user",) and task["attempts"] < task["max_attempts"] \
                and not blockers.get("captcha"):
            db.ex("UPDATE tasks SET state='pending', error=?, updated_at=? WHERE id=?", (err[:500], now(), task_id))
            with self.cv:
                self.cv.notify_all()
            return
        summary = result.get("summary") or ""
        db.ex("UPDATE tasks SET state=?, error=?, finished_at=?, updated_at=?, result_summary=? WHERE id=?",
              (state, err[:500], now(), now(), summary[:300], task_id))
        w = self.waiters.pop(task_id, None)
        if w:
            w[1].update(result)
            w[0].set()
        if ok and self.handler and task["purpose"] != "api":
            try:
                self.handler(task, result)
            except Exception as e:  # pragma: no cover
                log().exception("handler failed")
                db.add_log("error", "pipeline", f"处理结果失败 #{task_id}: {e}")

    def convert_to_browser(self, task_id: int, reason: str) -> None:
        task = self.get(task_id)
        if not task:
            return
        g = task["dgroup"] or ""
        rd = reg_domain(task["url"])
        with self.cv:
            if self.running_groups[g] > 0:
                self.running_groups[g] -= 1
            self.learned_browser.add(rd)
            self.cv.notify_all()
        db.set_meta("learned_browser_domains", sorted(self.learned_browser))
        db.ex("UPDATE tasks SET executor='browser', state='pending', attempts=0, status_detail=?, updated_at=? "
              "WHERE id=?", (f"直连失败，改用浏览器：{reason}"[:200], now(), task_id))
        db.add_log("info", "fetch", f"{rd} 直连不可用（{reason}），之后改用你的 Chrome 抓取")

    # ------------------------------------------------------------ 同步等待（API 走浏览器兜底）
    def fetch_via_browser(self, url: str, timeout: float = 60, accept: str = "application/json") -> dict:
        if not self.connected():
            return {"ok": False, "error": "no_browser"}
        tid = self.enqueue(url, "api", executor="browser", kind="fetch", priority=95,
                           options={"accept": accept}, max_attempts=1)
        if not tid:
            # 同 URL 已在队列
            row = db.one("SELECT id FROM tasks WHERE canon=? AND purpose='api' AND state IN "
                         "('pending','running')", (canonical_url(url),))
            if not row:
                return {"ok": False, "error": "enqueue_failed"}
            tid = row["id"]
        ev, box = threading.Event(), {}
        self.waiters[tid] = (ev, box)
        if not ev.wait(timeout):
            self.waiters.pop(tid, None)
            return {"ok": False, "error": "timeout"}
        return box

    # ------------------------------------------------------------ 客户端 / 控制
    def touch_client(self, client_id: str, info: dict | None = None) -> None:
        c = self.clients.setdefault(client_id, {"client_id": client_id, "first_seen": now()})
        c["last_seen"] = now()
        if info:
            c.update({k: v for k, v in info.items() if k in ("version", "ua", "state", "current")})

    def connected(self) -> bool:
        t = now()
        return any(t - c.get("last_seen", 0) < 45 for c in self.clients.values())

    def skip(self, task_id: int) -> None:
        self.control[task_id] = "skip"
        db.ex("UPDATE tasks SET state='skipped', finished_at=?, updated_at=? WHERE id=? AND state='pending'",
              (now(), now(), task_id))
        if task_id in self.alerts:
            self._clear_alert(task_id)

    def set_paused(self, p: bool) -> None:
        with self.cv:
            self.paused = p
            self.cv.notify_all()

    def cancel_pending(self, campaign_id: int | None = None, purpose: str | None = None) -> int:
        sql = "UPDATE tasks SET state='cancelled', finished_at=? WHERE state='pending'"
        params: list[Any] = [now()]
        if campaign_id:
            sql += " AND campaign_id=?"
            params.append(campaign_id)
        if purpose:
            sql += " AND purpose=?"
            params.append(purpose)
        return db.ex(sql, params)

    def retry_failed(self) -> int:
        n = db.ex("UPDATE tasks SET state='pending', attempts=0, error=NULL, updated_at=? WHERE state='failed'", (now(),))
        with self.cv:
            self.cv.notify_all()
        return n

    def requeue_stale(self) -> int:
        """扩展崩溃/浏览器关闭导致卡在 running 的任务重新排队。"""
        t = now()
        pt = float(config.get("rate.page_timeout_s", 45))
        ct = float(config.get("rate.captcha_timeout_s", 900))
        n = 0
        for r in db.q("SELECT id, dgroup, state, updated_at, attempts, max_attempts, executor FROM tasks "
                      "WHERE state IN ('running','waiting_user')"):
            limit = (ct + 60) if r["state"] == "waiting_user" else (pt * 3 + 60)
            if t - (r["updated_at"] or 0) > limit:
                new_state = "pending" if r["attempts"] < r["max_attempts"] else "failed"
                db.ex("UPDATE tasks SET state=?, error='超时未完成', updated_at=? WHERE id=?", (new_state, t, r["id"]))
                with self.cv:
                    g = r["dgroup"] or ""
                    if self.running_groups[g] > 0:
                        self.running_groups[g] -= 1
                    self.alerts.pop(r["id"], None)
                    self.paused_groups.pop(g, None)
                    self.cv.notify_all()
                n += 1
        return n

    def reset_running_on_start(self) -> None:
        db.ex("UPDATE tasks SET state='pending', updated_at=? WHERE state IN ('running','waiting_user')", (now(),))

    def stats(self) -> dict:
        rows = db.q("SELECT state, executor, COUNT(*) n FROM tasks GROUP BY state, executor")
        by_state: dict[str, int] = {}
        by_exec: dict[str, dict] = {}
        for r in rows:
            by_state[r["state"]] = by_state.get(r["state"], 0) + r["n"]
            by_exec.setdefault(r["executor"], {})[r["state"]] = r["n"]
        running = db.q("SELECT id, url, purpose, executor, state, status_detail, started_at FROM tasks "
                       "WHERE state IN ('running','waiting_user') ORDER BY started_at DESC LIMIT 10")
        t = now()
        return {
            "by_state": by_state, "by_executor": by_exec, "running": running,
            "alerts": sorted(self.alerts.values(), key=lambda a: a["since"]),
            "clients": [c for c in self.clients.values() if t - c.get("last_seen", 0) < 120],
            "connected": self.connected(), "paused": self.paused,
            "cooldowns": {g: round(v - t, 1) for g, v in self.cooldown.items() if v > t},
            "google_last_hour": len([x for x in self.google_starts if t - x < 3600]),
        }


BRIDGE: Bridge | None = None


def bridge() -> Bridge:
    global BRIDGE
    if BRIDGE is None:
        BRIDGE = Bridge()
    return BRIDGE
