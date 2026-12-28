"""Constrained, revision-pinned CPU model catalogue and atomic activation."""
import hashlib
import json
import re
import shutil
import threading
import urllib.request
from . import engine
from .paths import DATA_DIR

BASE=engine.BASE/'weights'
PREF=DATA_DIR/'model-selection.json'
SEEDS={
 '0.5':('9217f5db79a29953eb74d5343926648285ec7e67',491400032,'74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db'),
 '1.5':('91cad51170dc346986eccefdc2dd33a9da36ead9',1117320736,'6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e'),
 '3':('7dabda4d13d513e3e842b20f0d435c732f172cbe',2104932768,'626b4a6678b86442240e33df819e00132d3ba7dddfe1cdc4fbb18e0a9615c62d')}
CAT=dict(SEEDS)
LOCK=threading.RLock()
CANCEL=threading.Event()
STATE=dict(busy=False,message='',percent=0)

def file(digest):
    if not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest):raise ValueError('无效的模型编号')
    if digest==SEEDS['1.5'][2]:return engine.MODEL
    return BASE/(digest+'.gguf')

def present(item):
    f=file(item[2])
    return f.resolve()==f and f.is_file() and f.stat().st_size==item[1]

def current():
    try:
        s=json.loads(PREF.read_text('utf8'))
        key=s['id']
        item=(s['revision'],s['size'],s['digest'])
        if key in SEEDS and present(item):return key,item
    except (TypeError,KeyError,OSError,ValueError):pass
    return '1.5',SEEDS['1.5']

def path():return file(current()[1][2])

def latest(key):
    repo='Qwen/Qwen2.5-'+key+'B-Instruct-GGUF'
    name='qwen2.5-'+key+'b-instruct-q4_k_m.gguf'
    with urllib.request.urlopen('https://huggingface.co/api/models/'+repo+'?blobs=true',timeout=15) as r:
        meta=json.loads(r.read(2000000))
    entry=next(x for x in meta['siblings'] if x['rfilename']==name)
    item=meta['sha'],int(entry['size']),entry['lfs']['sha256']
    if meta['id']!=repo or not re.fullmatch('[0-9a-f]{40}',item[0]) or not 100000000<item[1]<4000000000:
        raise ValueError('官方元数据异常')
    file(item[2])
    return item

def installed(k):
    entry=BASE/(k+'.json')
    try:
        data=json.loads(entry.read_text('utf8'))
        if len(data)==3 and present(data):return tuple(data)
    except (OSError,ValueError,TypeError):pass
    return SEEDS[k] if present(SEEDS[k]) else None

def write(p,data):
    tmp=p.with_suffix('.pending')
    tmp.write_text(json.dumps(data),'utf8')
    tmp.replace(p)

def download(k,m):
    rev,size,digest=m
    BASE.mkdir(exist_ok=True)
    target=file(digest)
    if target.resolve()!=target:raise ValueError('模型路径异常')
    tmp=BASE/(digest+'.part')
    if tmp.resolve()!=tmp:raise ValueError('模型临时路径异常')
    offset=tmp.stat().st_size if tmp.is_file() else 0
    if offset>size:offset=0
    if shutil.disk_usage(BASE).free<size-offset+64000000:raise ValueError('磁盘可用空间不足')
    if not present(m):
        url='https://huggingface.co/Qwen/Qwen2.5-'+k+'B-Instruct-GGUF/resolve/'+rev+'/qwen2.5-'+k+'b-instruct-q4_k_m.gguf'
        if offset<size:
            request=urllib.request.Request(url,headers={'Range':f'bytes={offset}-'} if offset else {})
            with urllib.request.urlopen(request,timeout=90) as r:
                if r.status==200:offset=0
                elif r.status!=206 or not r.headers.get('Content-Range','').startswith(f'bytes {offset}-'):
                    raise ValueError('服务未能续传，请重试')
                with tmp.open('ab' if offset else 'wb') as out:
                    while True:
                        if CANCEL.is_set():raise ValueError('已暂停，再次下载会尝试续传')
                        chunk=r.read(1048576)
                        if not chunk:break
                        offset+=len(chunk)
                        if offset>size:raise ValueError('模型大小不正确')
                        out.write(chunk)
                        STATE.update(percent=int(100*offset/size))
        if tmp.stat().st_size!=size:raise ValueError('下载中断，可继续下载')
    STATE.update(message='验证 SHA-256')
    src=target if present(m) else tmp
    h=hashlib.sha256()
    with src.open('rb') as f:
        for chunk in iter(lambda:f.read(1048576),b''):h.update(chunk)
    if h.hexdigest()!=digest:
        if src==tmp:tmp.unlink()
        raise ValueError('模型校验未通过，未切换')
    if src==tmp:tmp.replace(target)
    write(BASE/(k+'.json'),m)

def activate(k,m):
    if not m or not present(m):raise ValueError('请先下载此模型')
    previous=PREF.read_bytes() if PREF.is_file() else None
    paused=engine.FLAG.exists()
    with engine._lock:
        engine.stop()
        if engine.busy():raise ValueError('模型端口被其他程序占用')
        try:
            write(PREF,dict(id=k,revision=m[0],size=m[1],digest=m[2]))
            engine.FLAG.unlink(missing_ok=True)
            engine.prepare()
        except Exception:
            engine.stop()
            if previous is None:PREF.unlink(missing_ok=True)
            else:PREF.write_bytes(previous)
            if paused:engine.FLAG.touch()
            else:engine.start()
            raise ValueError('新模型无法启动，已恢复原选择') from None

def run(op,k):
    try:
        if op=='check':
            updates={key:latest(key) for key in SEEDS}
            with LOCK:CAT.update(updates)
            result='已从官方仓库检查模型版本'
        elif op=='download':
            download(k,CAT[k])
            result='下载并校验完成，点击切换启用'
        else:
            activate(k,installed(k))
            result='已启用 Qwen2.5 '+k+'B'
    except Exception as e:
        result=str(e) if isinstance(e,ValueError) and str(e) and ord(str(e)[0])>127 else '操作失败，检查网络和磁盘空间后重试'
    with LOCK:STATE.update(busy=False,message=result,percent=0)

def action(op,app,body):
    with LOCK:
        key=body.get('key','')
        if op in ('download','check','activate'):
            if STATE['busy']:raise ValueError('其他模型操作尚未结束')
            if op!='check' and key not in SEEDS:raise ValueError('未知模型')
            STATE.update(busy=True,message={'download':'正在下载，可暂停续传','check':'正在检查更新','activate':'正在加载本地模型'}[op],percent=0)
            CANCEL.clear()
            threading.Thread(target=run,args=(op,key),daemon=True).start()
        elif op=='pause':CANCEL.set()
        elif op!='status':raise ValueError('没有这个操作')
        active=current()[1]
        items=[]
        for k,m in CAT.items():
            v=installed(k)
            items.append(dict(key=k,size=m[1],installed=bool(v),update=bool(v and v!=m and m!=SEEDS[k] and v[2]!=m[2]),
                selected=v==active,version=(v or m)[0][:9]))
        return dict(**STATE,items=items)
