"""One location for all desktop apps. Never copy or delete existing data."""
import argparse
import os
from pathlib import Path
from . import Hub, write

parser = argparse.ArgumentParser()
parser.add_argument("--directory", type=Path, help="已有联动目录的绝对路径，重启客户端后生效")
args = parser.parse_args()
if args.directory:
    if not args.directory.is_absolute() or not args.directory.is_dir():
        parser.error("请指定已存在的绝对目录")
    if os.environ.get("LINKHUB_DIR"):
        parser.error("请先移除优先级更高的 LINKHUB_DIR 环境变量")
    write(Path.home() / ".longjs-linkhub.json", dict(version=1, directory=str(args.directory)))
hub = Hub("jobfinder")
print("LinkHub", hub.root)
for app, info in hub.registry().items():
    print(app, info["version"] or "未登记", " / ".join(info["routes"].values()))
