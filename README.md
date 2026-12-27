"""JobFinder 启动入口。

用法：python run.py [--no-browser] [--port 8766]
"""
from __future__ import annotations

import argparse
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _in_use(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def main() -> None:
    from pfinder import VERSION, config

    ap = argparse.ArgumentParser()
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--port", type=int, default=0)
    args = ap.parse_args()
    port = args.port or int(config.get("server.port", 8766))
    if args.port and args.port != config.get("server.port"):
        config.update({"server": {"port": args.port}})
    url = f"http://127.0.0.1:{port}"
    if _in_use(port):
        import json
        import urllib.request
        try:
            with urllib.request.urlopen(url + "api/finder", timeout=2) as res:
                if "mode" not in json.load(res):
                    raise ValueError()
        except (OSError, ValueError, TypeError):
            print(f"端口 {port} 已被占用。请先在旧版的设置中退出服务，再启动 JobFinder。")
            raise SystemExit(1)
        print(f"JobFinder 已在运行：{url}")
        if not args.no_browser:
            webbrowser.open(url)
        return

    def opener():
        for _ in range(60):
            if _in_use(port):
                webbrowser.open(url)
                return
            time.sleep(0.25)

    if not args.no_browser and config.get("server.open_browser", True):
        threading.Thread(target=opener, daemon=True).start()
    print("=" * 60)
    print(f"  JobFinder {VERSION}")
    print(f"  界面：{url}")
    print("  关闭本窗口即退出程序")
    print("=" * 60, flush=True)
    import uvicorn
    from pfinder.server import app
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()

## Windows 桌面后台运行

将五个便携版放在 JobFinder 的同级目录，目录名采用 ReviewMe-2.1.1-portable 这样的格式。首次准备好 JobFinder 的 .venv 后，双击“全部后台运行.bat”。它跳过已经打开的程序，选择各自版本号最高的便携版，在本机后台启动求职服务。运行日志在 data/launcher.log。只在你信任的目录使用此入口。

ReviewMe 和 InterviewMate 支持托盘。其余三个请最小化窗口，点关闭会退出。浏览器关闭后求职服务继续运行，重新双击“启动.bat”可打开界面。启动器不会设置开机自启。不同日期、目标或内容的跟进会作为新消息发送，完全相同的重复点击只投递一次。
