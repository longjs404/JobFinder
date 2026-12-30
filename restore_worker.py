"""Restore after the web server releases SQLite handles. Only invoked via a private pipe."""
from pathlib import Path
import json
import os
import socket
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
from pfinder import transfer, paths


def run(data):
    pending=paths.DATA_DIR/'linkhub-restore.pending'
    for _ in range(150):
        with socket.socket() as s:
            s.settimeout(.25)
            if s.connect_ex(('127.0.0.1',data['port']))!=0:break
        time.sleep(.2)
    else:
        transfer.progress('本机服务仍被占用，已取消恢复','error')
        pending.unlink(missing_ok=True)
        return
    time.sleep(.6)
    try:
        undo=transfer.apply_restore(pending, Path(data['folder']),data['password'])
        transfer.progress(('已恢复。恢复前另存为 '+undo if undo else '已恢复明文数据，请在 LinkHub 核对本机账户'),'done',data['name'])
    except Exception as e:
        transfer.progress(transfer.public_error(e),'error')
    finally:
        pending.unlink(missing_ok=True)
        subprocess.Popen([sys.executable,str(ROOT/'run.py'),'--no-browser'],cwd=ROOT,
                         stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))


if __name__=='__main__':
    if sys.stdin is None or sys.stdin.isatty():raise SystemExit(2)
    run(json.loads(sys.stdin.buffer.read(8192)))
