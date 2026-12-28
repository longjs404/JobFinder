"""One offline model process, private to the local Windows desktop."""
import json
import os
import socket
import subprocess
import threading
import time
import urllib.request
from . import paths

BASE = paths.ROOT / 'portable-ai'
SERVER = BASE / 'llama-server.exe'
MODEL = BASE / 'model.gguf'
FLAG = paths.DATA_DIR / 'local-ai.off'
PORT = 18798
URL = 'http://127.0.0.1:18798/v1'
ALIAS = 'linkhub-local'
_lock = threading.RLock()
_proc = None
_http = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def installed():
    return SERVER.is_file() and MODEL.is_file()


def enabled():
    return not FLAG.exists() and installed()


def online():
    try:
        with _http.open(URL+'/models', timeout=1) as response:
            return any(v.get('id') == ALIAS for v in json.load(response)['data'])
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False


def busy():
    with socket.socket() as s:
        s.settimeout(0.25)
        return s.connect_ex(('127.0.0.1', PORT)) == 0


def cmdline(server,model,port=18798):
 return [str(server),'-m',str(model),'--alias','linkhub-local','--host','127.0.0.1','--port',str(port),'--ctx-size','8192','--parallel','1','--threads',str(min(6,max(2,(os.cpu_count() or 4)//2))),'--no-ui','--cors-origins','localhost','--offline','--sleep-idle-seconds','300','--no-warmup']


def start():
    global _proc
    if not enabled():
        return False
    with _lock:
        if _proc and _proc.poll() is None:
            return True
        if busy():
            return online()
        env = {k:v for k,v in os.environ.items() if not k.upper().startswith(('LLAMA_ARG_', 'HF_TOKEN'))}
        cache = BASE / 'cache'
        cache.mkdir(exist_ok=True)
        env.update(LLAMA_CACHE=str(cache), HF_HUB_OFFLINE='1')
        from . import models
        _proc = subprocess.Popen(cmdline(SERVER, models.path()), env=env, cwd=BASE,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True


def stop():
    with _lock:
        if _proc and _proc.poll() is None:
            _proc.terminate()
            _proc.wait(timeout=8)


def prepare():
    if not start():
        raise ValueError('本地模型未就绪，请检查便携包或 18798 端口占用')
    for _ in range(60):
        if online():
            return
        time.sleep(0.3)
    raise ValueError('本地模型启动超时，请在 LinkHub 检查')


def state():
    from . import models
    return dict(installed=installed(), enabled=enabled(), online=online() if enabled() else False,
                port=PORT, model='Qwen2.5 '+models.current()[0]+'B · Q4_K_M')
