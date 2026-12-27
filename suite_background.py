"""Start the Windows portable suite once without enabling autostart."""
import csv
import io
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
APPS = ('ReviewMe', 'ResearchNote', 'LitDesk', 'HydroSpeak', 'InterviewMate')


def portable(parent, name):
    options = []
    for d in parent.glob(name + '-*-portable'):
        version = re.fullmatch(re.escape(name) + r'-(\d+\.\d+\.\d+)-portable', d.name)
        marker = 'userdata' if name == 'InterviewMate' else 'portable.txt'
        exe = d / (name + '.exe')
        if version and exe.is_file() and (d / marker).exists() and exe.resolve().parent.parent == parent.resolve():
            options.append((tuple(map(int, version[1].split('.'))), exe))
    return max(options)[1] if options else None


def launch():
    if sys.platform != 'win32':
        raise SystemExit('Windows only')
    import msvcrt
    data = ROOT / 'data'
    data.mkdir(exist_ok=True)
    with (data / 'launcher.lock').open('a+b') as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return
        tasklist = Path(os.environ['SystemRoot']) / 'System32' / 'tasklist.exe'
        raw = subprocess.check_output([str(tasklist), '/FO', 'CSV', '/NH'], creationflags=subprocess.CREATE_NO_WINDOW)
        running = {row[0].lower() for row in csv.reader(io.StringIO(raw.decode('mbcs', 'replace'))) if row}
        with (data / 'launcher.log').open('a', encoding='utf8') as log:
            for name in APPS:
                exe = portable(ROOT.parent, name)
                if not exe or exe.name.lower() in running:
                    print(name, 'missing' if not exe else 'already running', file=log)
                    continue
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                si.wShowWindow = 7  # SW_SHOWMINNOACTIVE
                args = [str(exe)] + (['--minimized'] if name == 'ReviewMe' else [])
                try:
                    proc = subprocess.Popen(args, cwd=exe.parent, startupinfo=si)
                    print(name, proc.pid, file=log)
                except OSError as e:
                    print(name, e, file=log)
            config_path = data / 'config.json'
            config = json.loads(config_path.read_text('utf-8-sig')) if config_path.exists() else {}
            port = int(config.get('server', {}).get('port', 8766))
            with socket.socket() as s:
                s.settimeout(1)
                if s.connect_ex(('127.0.0.1', port)) == 0:
                    print('Port already in use:', port, file=log)
                    return
            p = subprocess.Popen([sys.executable, str(ROOT / 'run.py'), '--no-browser'], cwd=ROOT,
                                 creationflags=subprocess.CREATE_NO_WINDOW, stdout=log, stderr=log)
            print('JobFinder', p.pid, file=log)
            for _ in range(60):
                if p.poll() is not None:
                    print('Start failed:', p.returncode, file=log)
                    return
                time.sleep(0.25)
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=1):
                        return
                except OSError:
                    pass
            print('Startup timed out', file=log)


if __name__ == '__main__':
    launch()
