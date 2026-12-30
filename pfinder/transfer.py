"""Local backup actions. The web service is stopped only for a confirmed restore."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from . import paths, work, console, db, config, engine, delta
from .snapshots import (BackupError, Remote, valid_name, PLAIN, roots, safe_folder, archive,
                        unpack, check_required, replace_data)
from suite_background import APPS

LOCK = threading.RLock()
BUSY = False
STATE = paths.DATA_DIR/'linkhub-transfer.json'
DEVICE = paths.DATA_DIR/'linkhub-device.dpapi'
DEFAULT = paths.ROOT.parent/'LinkHub'/'备份'


def active():
    return BUSY


def progress(message,stage='working',file=''):
    status=dict(stage=stage,message=message,file=file,time=datetime.now().isoformat(timespec='seconds'))
    tmp=STATE.with_suffix('.new')
    tmp.write_text(json.dumps(status,ensure_ascii=False),'utf8')
    tmp.replace(STATE)


def device():
    if not DEVICE.is_file():return {}
    try:return json.loads(console.protect(DEVICE.read_bytes(),True))
    except (ValueError,OSError):return {}


def options():
    prefs=device()
    try:status=json.loads(STATE.read_text('utf8'))
    except (ValueError,OSError):status={}
    if status.get('stage') in ('working','restarting') and not active():
        status=dict(stage='error',message='上次操作未结束，请先检查备份文件和恢复记录')
    return dict(folder=prefs.get('folder',str(DEFAULT)),remembered=bool(prefs.get('password')),
                default=str(DEFAULT),status=status,busy=active())


def remember(folder,password,keep):
    value=dict(folder=str(folder),password=password if keep else '')
    raw=json.dumps(value).encode()
    data=console.protect(raw)
    if console.protect(data,True)!=raw:raise BackupError('本机加密校验失败')
    tmp=DEVICE.with_suffix('.new')
    tmp.write_bytes(data)
    tmp.replace(DEVICE)


def source_folder(body):
    value=body.get('folder') or options()['folder']
    if not isinstance(value,str):raise BackupError('请选择本地文件夹')
    return safe_folder(value,roots(paths.ROOT,work.hub.root))


def get_remote():
    with console.LOCK:
        p=console.load().get('backup',{})
    if p.get('mode')!='oss':raise BackupError('请先在扫码与同步保存统一 OSS 账户')
    return Remote(p)


def listing(folder):
    if not folder.exists():return []
    return sorted([dict(name=p.name,size=p.stat().st_size) for p in folder.glob('LinkHub-*')
                   if valid_name(p.name) and p.is_file() and not p.is_symlink() and p.resolve()==p],
                  key=lambda v:v['name'],reverse=True)


def check_idle():
    running=console.processes()
    clients=[name for name in APPS if name.lower()+'.exe' in running]
    if clients:raise BackupError('请从托盘退出后恢复：'+'、'.join(clients))
    if db.val("SELECT COUNT(*) FROM tasks WHERE state IN ('running','pending','waiting_user')"):
        raise BackupError('请先等求职队列完成，再恢复数据')


def profiles():
    with console.LOCK:return console.raw()


def public_error(e):
    if isinstance(e,BackupError):return str(e)
    if isinstance(e,PermissionError):return '目录无权限或文件正在使用，请关闭相关程序后重试'
    if isinstance(e,OSError):return '读写失败，请检查磁盘空间、目录权限和文件占用'
    return '操作未完成，请检查备份格式、同步配置或 OSS 权限'


def snapshots(action,body):
    if action=='settings':return options()
    if action=='engine':
        if body.get('enable') is True:
            if not engine.installed():raise BackupError('未发现便携模型，请检查 portable-ai 文件夹')
            engine.FLAG.unlink(missing_ok=True)
            engine.prepare()
        elif body.get('enable') is False:
            engine.FLAG.touch()
            engine.stop()
        return engine.state()
    if action not in ('list','backup','verify','restore','preferences'):
        raise BackupError('未知的备份操作')
    folder=source_folder(body)
    cloud=body.get('cloud') is True
    if action=='list':
        return dict(items=get_remote().listing() if cloud else listing(folder))
    name=body.get('name') or ''
    plain=(body.get('plain') is True if action=='backup' else
           action in ('verify','restore') and isinstance(name,str) and bool(PLAIN.fullmatch(name)))
    if plain and action=='backup' and body.get('plainConfirm')!='data-only':
        raise BackupError('请先确认明文备份范围')
    password=None if plain else body.get('password') or device().get('password','')
    if action=='preferences' and body.get('forget') is True:
        remember(folder,'',False)
        return options()
    if not plain and (not isinstance(password,str) or not 10<=len(password)<=256):
        raise BackupError('请设置至少 10 个字符的迁移密码。换机时仍需要原密码')
    if action=='preferences':
        remember(folder,password,body.get('keep') is True)
        return options()
    if action in ('verify','restore') and not valid_name(name,cloud):
        raise BackupError('请先选择备份')
    if action=='restore':
        if body.get('confirm')!=name:raise BackupError('恢复前请确认所选文件')
        check_idle()
    global BUSY
    with LOCK:
        if BUSY:raise BackupError('已有任务在执行')
        progress('正在准备')
        BUSY=True
    threading.Thread(target=job,args=(action,folder,cloud,name,password,body.get('keep') is True,body.get('incremental') is True),
                     daemon=False,name='linkhub-transfer').start()
    return dict(started=True)


def job(action,folder,cloud,name,password,keep,incremental=False):
    global BUSY
    handing_off=False
    try:
        dirs=roots(paths.ROOT,work.hub.root)
        if action=='backup':
            try:sync=None if password is None else profiles()
            except (ValueError,OSError):raise BackupError('原同步方案无法解密，请先保留并检查凭据文件')
            plain=password is None
            file=archive(dirs,folder,password,sync,progress,plain=plain)
            if plain:
                previous=device().get('password','')
                remember(folder,previous,bool(previous))
            else:remember(folder,password,keep)
            if cloud:
                progress('本地备份已验证，正在上传')
                try:
                    remote=get_remote()
                    if incremental and not plain:
                        index,sent,reused=delta.upload(remote,file,password)
                        note=(f'新增上传 {sent/1048576:.2f} MiB，复用原始数据 {reused/1048576:.2f} MiB'
                              if sent else '数据未变化，已复用已有云端版本，未上传新对象')
                        progress('本地完整备份已校验。'+note,'done',index)
                        return
                    remote.upload(file)
                except Exception:
                    progress('本地备份成功，OSS 上传失败。请检查 Bucket、区域和读写权限','error',file.name)
                    return
            progress(('明文备份已排除凭据并验证' if plain else '已完成加密备份和还原校验')+('，已上传 OSS' if cloud else ''),'done',file.name)
            return
        with tempfile.TemporaryDirectory(prefix='lh-preview-') as temp:
            if cloud:
                progress('正在从 OSS 下载')
                src=Path(temp)/name
                if name.endswith('.idx'):
                    delta.download(get_remote(),name,src,password)
                else:
                    get_remote().download(name,src)
            else:
                src=folder/name
                if not src.is_file() or src.is_symlink() or src.resolve()!=src:raise BackupError('找不到所选备份')
            progress('检查密码、文件和数据库一致性')
            meta,_=unpack(src,password,Path(temp)/'verify',dirs,plain=password is None)
            check_required(meta)
            if action=='verify':
                progress('验证通过，共 '+str(len(meta['files']))+' 个文件，六款软件数据齐全','done',name)
                return
            check_idle()
            folder.mkdir(exist_ok=True,parents=True)
            # Transfer ciphertext to the worker. No secrets on the process command line.
            import shutil
            pending=paths.DATA_DIR/'linkhub-restore.pending'
            if pending.exists():raise BackupError('请先检查上次恢复未完成的暂存文件')
            with src.open('rb') as f,pending.open('xb') as out:shutil.copyfileobj(f,out)
            try:
                p=subprocess.Popen([sys.executable,str(paths.ROOT/'restore_worker.py')],cwd=paths.ROOT,
                                   stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                p.stdin.write(json.dumps(dict(folder=str(folder),password=password,name=name,
                                  port=int(config.get('server.port',8766)),pid=os.getpid())).encode())
                p.stdin.close()
                time.sleep(0.7)
                if p.poll() is not None:raise BackupError('无法启动恢复程序')
            except Exception:
                pending.unlink(missing_ok=True)
                raise
            handing_off=True
            progress('校验完成，正在切换数据并重启本机服务','restarting',name)
            try:engine.stop()
            finally:os._exit(0)
    except Exception as e:
        progress(public_error(e),'error')
    finally:
        if not handing_off:
            with LOCK:BUSY=False


def relocate_shared_folder(restored, manifest, dirs):
    """Update only verified, staged settings pointing to this backup's shared folder."""
    import sqlite3
    from contextlib import closing
    source=manifest.get('shared_folder')
    if not isinstance(source,str) or not source.strip() or not Path(source).is_absolute():
        return
    original=Path(source)
    target=dirs['LinkHub']
    if original == target:
        return
    # With sibling apps an empty preference follows any future moves as well.
    replacement='' if target == dirs['JobFinder'].parent/'LinkHub' else str(target)

    def update(obj, section, key):
        if not isinstance(obj,dict):
            return False
        part=obj.get(section) if section else obj
        if not isinstance(part,dict):
            return False
        text=part.get(key)
        if not isinstance(text,str) or Path(text.strip())!=original:
            return False
        part[key]=replacement
        return True

    settings=[
        ('LitDesk/data/settings.json','linkage','dir'),
        ('ResearchNote/data/settings.json',None,'linkage_dir'),
        ('ReviewMe/data/settings.json','linkhub','dir'),
        ('InterviewMate/userdata/settings.json','linkhub','dir'),
    ]
    for name,section,key in settings:
        if name not in manifest['files']:
            continue
        p=restored/name
        obj=json.loads(p.read_text('utf-8-sig'))
        if update(obj,section,key):
            p.write_text(json.dumps(obj,ensure_ascii=False,indent=2),'utf8')
    name='HydroSpeak/userdata/hydrospeak.db'
    if name not in manifest['files']:
        return
    with closing(sqlite3.connect((restored/name).as_uri()+'?mode=rw',uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone():
            return
        row=db.execute("SELECT v FROM meta WHERE k='local_settings'").fetchone()
        if row and update((obj:=json.loads(row[0])),None,'linkage_dir'):
            with db:
                db.execute("UPDATE meta SET v=? WHERE k='local_settings'",(json.dumps(obj,ensure_ascii=False),))
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)')


def apply_restore(pending,folder,password):
    dirs=roots(paths.ROOT,work.hub.root)
    folder=safe_folder(folder,dirs)
    with tempfile.TemporaryDirectory(prefix='lh-recover-') as tmp:
        restored=Path(tmp)/'ready'
        meta,sync=unpack(pending,password,restored,dirs,plain=password is None)
        check_required(meta)
        running=console.processes()
        if any(n.lower()+'.exe' in running for n in APPS):raise BackupError('检测到客户端重新启动，已取消恢复')
        before=None if password is None else archive(dirs,folder,password,profiles(),progress,strict=False)
        files=list(meta['files'])
        if sync:
            from .account import restore
            local=restore(profiles(),sync)
            value=console.protect(json.dumps(local).encode())
            (restored/'JobFinder/data/linkhub-profiles.dpapi').write_bytes(value)
            files.append('JobFinder/data/linkhub-profiles.dpapi')
        relocate_shared_folder(restored,meta,dirs)
        # Retain the local JobFinder port and refresh absolute protocol paths at startup.
        for location in ('JobFinder/data/config.json','ReviewMe/data/settings.json'):
            file=restored/location
            if file.is_file():
                value=json.loads(file.read_text('utf-8-sig'))
                if location.startswith('JobFinder'):
                    value.setdefault('server',{})['port']=int(config.get('server.port',8766))
                else:value.pop('scheme_exe',None)
                file.write_text(json.dumps(value,ensure_ascii=False,indent=2),'utf8')
        progress('正在切换已验证的应用数据')
        replace_data(dirs,restored,files)
        return before.name if before else None
