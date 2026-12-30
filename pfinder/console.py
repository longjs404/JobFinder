"""Local LinkHub console. No sync secrets are placed in the shared folder."""
import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
from urllib.parse import urlsplit
import zlib

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from linkhub import read
from . import config, paths, work, account
import csv
import io
from suite_background import APPS, portable

router = APIRouter()
NAMES = {n.lower():n for n in (*APPS, 'JobFinder')}
CLOUD = ('reviewme','researchnote','hydrospeak')
VAULT = paths.DATA_DIR / 'linkhub-profiles.dpapi'
LOCK = threading.RLock()


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.c_void_p)]


def protect(raw, decrypt=False):
    if os.name != 'nt':
        raise ValueError('加密配置仅支持 Windows')
    buf = ctypes.create_string_buffer(raw)
    source = Blob(len(raw), ctypes.addressof(buf))
    out = Blob()
    api = ctypes.windll.crypt32
    fn = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(out)):
        raise ValueError('当前 Windows 无法读取或保存此账户的加密配置，已保留原文件')
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(out.data))


def load():
    return account.expand(raw())


def raw():
    if not VAULT.exists():
        return {}
    obj = json.loads(protect(VAULT.read_bytes(), True))
    if not isinstance(obj, dict):
        raise ValueError('原配置无法读取')
    return obj


def save(obj):
    raw = json.dumps(obj, ensure_ascii=False).encode()
    secret = protect(raw)
    if protect(secret,True) != raw:
        raise ValueError('本机加密校验失败')
    tmp = VAULT.with_suffix('.tmp')
    tmp.write_bytes(secret)
    tmp.replace(VAULT)


def public(value):
    return {k:v for k,v in value.items() if k in ('endpoint','region','prefix','bucket','urls','mode')} | {
        'filled':[k for k in ('key','secret','token','password') if value.get(k)]}


def parse_code(app, code):
    prefix = 'HS1.' if app=='hydrospeak' else 'RN1.'
    if not code.startswith(prefix):
        raise ValueError('连接码应以 '+prefix+' 开头')
    try:
        z = zlib.decompressobj()
        raw = z.decompress(base64.urlsafe_b64decode(code[4:]+'==='),65536)
        if not z.eof or z.unused_data:
            raise ValueError()
        msg = json.loads(raw)
        if msg.get('v') != 1:raise ValueError()
        oss=msg.get('o',{})
        urls=msg.get('u' if app=='hydrospeak' else 'h',[]) if app!='reviewme' else []
        if not isinstance(urls,list):raise ValueError()
        pref=oss.get('p',app+'/')
        if app=='reviewme' and pref.strip('/')=='researchnote':pref='reviewme/'
        return dict(mode='both' if urls and oss else 'hub' if urls else 'oss',
                    urls='\n'.join(urls), token=msg.get('t',''), password=msg.get('x',''),
                    endpoint=oss.get('e',''),region=oss.get('r',''),prefix=pref,
                    bucket=oss.get('b',''),key=oss.get('k',''),secret=oss.get('s',''))
    except (TypeError,ValueError,zlib.error,AttributeError):
        raise ValueError('连接码不完整或版本不兼容') from None


def validate(app, body, existing):
    base=existing.get(app,{})
    if body.get('reuse'):
        source=existing.get(body['reuse'],{})
        if body['reuse'] not in CLOUD or body['reuse']==app or source.get('mode') not in ('oss','both'):
            raise ValueError('来源没有可用的 OSS 方案')
        if body.get('mode') not in ('oss','both') or body.get('code'):
            raise ValueError('请先选择 OSS 同步')
        body.update({k:source[k] for k in ('endpoint','region','bucket','key','secret')})
    if body.get('code'):
        body=parse_code(app,body['code'].strip())
        base={}
    if any(not isinstance(v,str) or len(v)>4096 for v in body.values()):
        raise ValueError('请检查字段格式或长度')
    v={k:body.get(k,'').strip() for k in ('endpoint','region','bucket','prefix','urls','mode')}
    for k in ('key','secret','token','password'):
        v[k]=body.get(k) or base.get(k,'')
    if v['mode'] not in (('oss',) if app=='reviewme' else ('hub','oss','both')):
        raise ValueError('此软件不支持所选同步方式')
    if v['mode']=='hub':
        v.update(endpoint='',bucket='',region='',prefix=app+'/',key='',secret='')
    if v['mode']=='oss':
        v.update(urls='')
        if app!='hydrospeak':v['token']=''
    if v['mode']!='hub':
        host=re.sub(r'^https?://','',v['endpoint']).strip('/').lower()
        m=re.fullmatch(r'oss-([a-z0-9-]+?)(?:-internal)?\.aliyuncs\.com',host)
        if not m or not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,61}[a-z0-9]',v['bucket']):
            raise ValueError('请输入阿里云 OSS Endpoint 和有效的 Bucket 名')
        v.update(endpoint=host,region=v['region'] or m[1])
        if not re.fullmatch('[a-z0-9-]+',v['region']):raise ValueError('地域格式无效')
        v['prefix']=v['prefix'].replace('\\','/').strip('/')+'/'
        if v['prefix'].split('/')[0].lower() in set(CLOUD)-{app}:
            raise ValueError('该前缀已预留给其他软件')
        if v['prefix']=='/' or any(s in ('','.','..') for s in v['prefix'][:-1].split('/')):
            raise ValueError('请给每个应用使用独立的非空前缀')
        if not v['key'].strip() or not v['secret'].strip():
            raise ValueError('请填写 AccessKey ID 与 Secret')
        if base and (base.get('bucket'),base.get('endpoint'))!=(v['bucket'],host) and not (body.get('key') and body.get('secret')):
            raise ValueError('更换存储目标时请重新输入密钥')
        for other,prev in existing.items():
            if other!=app and prev.get('bucket')==v['bucket'] and prev.get('prefix') and (
                    v['prefix'].startswith(prev['prefix']) or prev['prefix'].startswith(v['prefix'])):
                raise ValueError('与其他应用的 OSS 前缀重叠，请使用独立目录')
    if v['mode']!='oss':
        urls=v['urls'].split()
        if not urls:raise ValueError('请填写 Hub 地址')
        for url in urls:
            u=urlsplit(url)
            if '\\' in url or '@' in u.netloc or u.scheme not in ('http','https') or not u.hostname or u.username or u.password or u.query or u.fragment:
                raise ValueError('Hub 地址须包含 http:// 或 https://，不能含口令或查询参数')
            if u.port==0:raise ValueError('端口范围为 1 至 65535')
        v['urls']='\n'.join(urls)
        if app!='hydrospeak' and v['mode']=='hub' and not v['token']:
            raise ValueError('请填写 Hub 令牌')
        if base.get('urls')!=v['urls'] and not body.get('token'):
            raise ValueError('更换 Hub 时请重新输入令牌')
    if (v['mode']!='oss' or app=='hydrospeak') and not v['token'].strip():
        raise ValueError('请填写 Hub 令牌')
    if app=='hydrospeak':v['password']=''
    if app=='reviewme':v['token']=''
    return v


def connection(app,v):
    msg={'v':1}
    hs=app=='hydrospeak'
    if v['mode']!='hub':
        msg['o']=dict(zip('erbksp',[v[k] for k in ('endpoint','region','bucket','key','secret','prefix')]))
    if hs or v['mode']!='oss':
        msg.update(t=v['token'])
        msg['u' if hs else 'h']=v['urls'].split() if v['mode']!='oss' else []
    if v['password'] and not hs:msg['x']=v['password']
    return ('HS1.' if hs else 'RN1.')+base64.urlsafe_b64encode(zlib.compress(json.dumps(msg).encode(),9)).decode().rstrip('=')


SERVICES={'researchnotehub':'ResearchNoteHub','hydrospeakhub':'HydroSpeakHub'}


def processes():
    if os.name!='nt':return {}
    output=subprocess.check_output([str(Path(os.environ['SystemRoot'])/'System32/tasklist.exe'),'/fo','csv','/nh'],
          timeout=8,creationflags=subprocess.CREATE_NO_WINDOW)
    return {row[0].lower():int(row[1]) for row in csv.reader(io.StringIO(output.decode('mbcs','replace'))) if len(row)>1 and row[1].isdigit()}


def restore(pid):
    # Restore an existing Flutter window without creating a second database writer.
    user=ctypes.windll.user32
    found=[]
    @ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
    def visit(hwnd,_):
        owner=wintypes.DWORD()
        user.GetWindowThreadProcessId(wintypes.HWND(hwnd),ctypes.byref(owner))
        if owner.value==pid:
            cls=ctypes.create_unicode_buffer(256)
            user.GetClassNameW(wintypes.HWND(hwnd),cls,256)
            if cls.value=='FLUTTER_RUNNER_WIN32_WINDOW':
                found.append(hwnd)
                return False
        return True
    user.EnumWindows(visit,0)
    if found:
        hwnd=wintypes.HWND(found[0])
        user.ShowWindowAsync(hwnd,9)
        user.SetForegroundWindow(hwnd)
    return bool(found)


def service_exe(name):
    path=paths.ROOT.parent/name/(name+'.exe')
    return path if path.is_file() and path.resolve().parent.parent==paths.ROOT.parent.resolve() else None


def port(path,group,fallback):
    try:
        value=json.loads(path.read_text('utf-8-sig'))
        number=int((value[group] if group else value)['port'])
        if 0<number<65536:return number
    except (TypeError,ValueError,KeyError,OSError):
        pass
    return fallback


def status():
    root=work.hub.root
    names=processes()
    info=work.info()
    apps=[]
    for app,name in NAMES.items():
        meta=read(root/'apps'/(app+'.json'),'linkhub-app')
        box=root/'inbox'/app
        apps.append(dict(id=app,name=name,running=app=='jobfinder' or name.lower()+'.exe' in names,
            installed=app=='jobfinder' or portable(paths.ROOT.parent,name) is not None,
            version=meta.get('app_version',''), updated=meta.get('updated',''),
            routes=list(info['apps'].get(app,{}).get('routes',{}).values()),
            pending=len(list(box.glob('*.json'))), failed=len(list((box/'failed').glob('*.json')))))
    try:
        with LOCK:
            doc=raw()
            profiles={k:public(v) for k,v in account.expand(doc).items()}
            shared=account.overview(doc)
        warning=''
    except (OSError,ValueError):
        profiles={}
        shared=account.overview({})
        warning='本机加密配置不可用，原件保留。'
    parent=paths.ROOT.parent
    im=portable(parent,'InterviewMate')
    mobile=port(im.parent/'userdata/settings.json','lan',8796) if im else 8796
    services=[dict(id=k,name=n,installed=bool(service_exe(n)),running=n.lower()+'.exe' in names) for k,n in SERVICES.items()]
    ports=[('本地大模型 · 仅本机','TCP 18798'),('JobFinder · LinkHub','TCP '+str(config.get('server.port',8766))),
           ('InterviewMate · 手机','TCP '+str(mobile)+' · UDP 8797'),
           ('ResearchNoteHub · 可选','TCP '+str(port(parent/'ResearchNoteHub/ResearchNoteHub.json','',8764))),
           ('HydroSpeakHub · 可选','TCP '+str(port(parent/'HydroSpeakHub/hub_data/config.json','server',8790)))]
    return dict(apps=apps,root=str(root),profiles=profiles,account=shared,warning=warning,plan=info['plan'],ports=ports,services=services)


@router.get('/api/linkhub/icon/{app}')
def icon(app:str):
    if app not in NAMES:raise HTTPException(404)
    return FileResponse(paths.ROOT/'linkhub/icons'/(NAMES[app]+'.svg'))


@router.get('/linkhub')
def page():
    return FileResponse(paths.WEB_DIR/'hub.html',headers={'Cache-Control':'no-store',
        'Referrer-Policy':'no-referrer','Content-Security-Policy':"default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"})


@router.post('/api/linkhub/{action}')
async def manage(action:str,request:Request):
    if request.headers.get('origin') and request.headers['origin']!='http://'+request.headers.get('host',''):
        raise HTTPException(403,'仅允许当前管理界面')
    if request.headers.get('sec-fetch-site','same-origin')!='same-origin':
        raise HTTPException(403,'只允许本机管理界面')
    payload=await request.body()
    if len(payload)>65536:raise HTTPException(413,'内容太长')
    try:
        body=json.loads(payload or b'{}')
        if not isinstance(body,dict):raise ValueError('无效参数')
        app=body.pop('app','')
        if action.startswith(('research-', 'pair-', 'model-')):
            from starlette.concurrency import run_in_threadpool
            from . import research, pairing, models
            from .transfer import active
            group,op=action.split('-',1)
            if active() and group=='research' and op not in ('status','papers'):
                raise ValueError('备份或恢复期间暂不能修改科研档案')
            fn={'research':research.action,'pair':pairing.action,'model':models.action}[group]
            result=await run_in_threadpool(fn,op,app,body)
            return JSONResponse(result,headers={'Cache-Control':'no-store','Pragma':'no-cache'})
        if action in ('account-save','history-list','history-delete'):
            from . import history, transfer
            from starlette.concurrency import run_in_threadpool
            def change():
                with LOCK:
                    if transfer.active():raise ValueError('备份或恢复中，请稍后操作')
                    if action=='account-save':
                        saved=account.compose(raw(),body)
                        if len(json.dumps(saved,ensure_ascii=False).encode())>32768:raise ValueError('账户内容过长')
                        save(saved)
                        return dict(ok=True)
                    return history.action(action,app,body)
            response=await run_in_threadpool(change)
            return JSONResponse(response,headers={'Cache-Control':'no-store'})
        if action.startswith('transfer-'):
            from . import transfer
            from starlette.concurrency import run_in_threadpool
            try:
                payload=await run_in_threadpool(transfer.snapshots,action[9:],body)
                return JSONResponse(payload,headers={'Cache-Control':'no-store'})
            except Exception as e:
                raise HTTPException(400,transfer.public_error(e)) from None
        if action=='status':
            from starlette.concurrency import run_in_threadpool
            return JSONResponse(await run_in_threadpool(status),headers={'Cache-Control':'no-store'})
        if action=='launch':
            if app not in (*NAMES,*SERVICES,'all'):raise ValueError('无效应用')
            if app=='jobfinder':return {'url':'/'}
            if app=='all':
                cmd=[sys.executable,str(paths.ROOT/'suite_background.py')]
            else:
                name=SERVICES.get(app) or NAMES[app]
                from starlette.concurrency import run_in_threadpool
                pid=(await run_in_threadpool(processes)).get(name.lower()+'.exe')
                if pid:return {'ok':True,'tray':not restore(pid)}
                exe=service_exe(name) if app in SERVICES else portable(paths.ROOT.parent,name)
                if not exe:raise ValueError('找不到同级便携目录')
                cmd=[str(exe)]
            subprocess.Popen(cmd,cwd=Path(cmd[-1]).parent,creationflags=subprocess.CREATE_NO_WINDOW)
            return {'ok':True}
        if app not in (*CLOUD,'backup'):raise ValueError('该应用没有独立的 OSS 配置')
        with LOCK:
            doc=raw()
            saved=account.expand(doc)
            if account.unified(doc) and action in ('save','forget'):
                raise ValueError('已由 LinkHub 统一管理，请在统一账户修改')
            if app=='backup' and (action=='copy' or body.get('code') or
                                  (action=='save' and body.get('mode')!='oss')):
                raise ValueError('整套备份请单独填写 OSS 参数')
            if action=='save':
                saved[app]=validate(app,body,saved)
                save(saved)
                return {'profile':public(saved[app])}
            if action=='forget' and app in saved:
                del saved[app]
                save(saved)
                return {'ok':True}
            if action=='copy' and app in saved:
                code=connection(app,saved[app])
                subprocess.run([str(Path(os.environ['SystemRoot'])/'System32/clip.exe')],input=code.encode('ascii'),
                               check=True,timeout=4,creationflags=subprocess.CREATE_NO_WINDOW)
                return {'ok':True}
        raise ValueError('请先保存本机方案')
    except (TypeError,AttributeError,json.JSONDecodeError):
        raise HTTPException(400,'请检查输入格式') from None
    except ValueError as exc:
        raise HTTPException(400,str(exc) if str(exc) and ord(str(exc)[0])>127 else '请检查连接配置') from None
    except (OSError,subprocess.SubprocessError):
        raise HTTPException(503,'本机操作未完成，请检查运行环境') from None
