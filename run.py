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
    ap.add_argument("--linkhub", action="store_true", help="打开统一管理工作台")
    args = ap.parse_args()
    port = args.port or int(config.get("server.port", 8766))
    if args.port and args.port != config.get("server.port"):
        config.update({"server": {"port": args.port}})
    url = f"http://127.0.0.1:{port}"
    page = url + ("/linkhub" if args.linkhub else "/")
    if _in_use(port):
        import json
        import urllib.request
        try:
            with urllib.request.urlopen(url + "/api/finder", timeout=2) as res:
                if "mode" not in json.load(res):
                    raise ValueError()
        except (OSError, ValueError, TypeError):
            print(f"端口 {port} 已被占用。请先在旧版的设置中退出服务，再启动 JobFinder。")
            raise SystemExit(1)
        print(f"JobFinder 已在运行：{url}")
        if not args.no_browser:
            webbrowser.open(page)
        return

    def opener():
        for _ in range(60):
            if _in_use(port):
                webbrowser.open(page)
                return
            time.sleep(0.25)

    if not args.no_browser and (args.linkhub or config.get("server.open_browser", True)):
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
