"""Encrypted, data-only portable snapshots. All relative paths are validated twice."""
from contextlib import closing
from datetime import datetime
from pathlib import Path, PureWindowsPath
import hashlib
import sys
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
import uuid
import zipfile

_lib=Path(__file__).resolve().parents[1]/'.venv'/'backup-lib'
if _lib.is_dir():sys.path.append(str(_lib))

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from suite_background import APPS, portable

MAGIC = b'LinkHub-Backup-1\n'
CHUNK = 1024 * 1024
MAX_BYTES = 128 * 1024**3
PATTERN = re.compile(r'LinkHub-[0-9]{8}-[0-9]{6}-[0-9a-f]{8}\.lhb')
REQUIRED = {'ResearchNote':'data/researchnote.db','ReviewMe':'data/reviewme.db',
            'LitDesk':'data/litdesk2.db','HydroSpeak':'userdata/hydrospeak.db',
            'InterviewMate':'userdata/settings.json','JobFinder':'data/postdoc.db'}
SKIP = {'logs','cache','tmp','flutter_assets','app.so','icudtl.dat','models','snapshots',
        'launcher.lock','launcher.log','linkhub-profiles.dpapi','linkhub-device.dpapi',
        'linkhub-transfer.json','linkhub-restore.pending','linkhub-transfer.new','linkhub-device.new','__pycache__','desktop.ini','thumbs.db'}
RUNTIME = ('.exe','.com','.ps1','.bat','.cmd','.dll','.lnk','.url','.msi','.pyd','.scr','.vbs','.js','.py','.pyw')
DBS = {v for v in REQUIRED.values() if v.endswith('.db')}


PLAIN = re.compile(r'LinkHub-[0-9]{8}-[0-9]{6}-[0-9a-f]{8}-plain\.zip')


def valid_name(name,cloud=False):
    return isinstance(name,str) and bool(PLAIN.fullmatch(name) or PATTERN.fullmatch(
        name.removesuffix('.idx') if cloud else name))


class BackupError(ValueError):
    pass


def roots(jf, shared):
    dirs = {'JobFinder':jf, 'LinkHub':shared}
    for name in APPS:
        exe = portable(jf.parent,name)
        if not exe:
            raise BackupError('请先解压同级便携程序，缺少 '+name)
        dirs[name] = exe.parent
    for name,root in dirs.items():
        if not root.is_absolute() or root.is_symlink() or root.resolve()!=root.absolute():
            raise BackupError('请使用真实的本地目录，检查 '+name)
        for other in dirs.values():
            if other is not root and (root==other or root in other.parents):
                raise BackupError('应用目录不能互相嵌套')
    return dirs


def scopes(name):
    if name=='LinkHub':return ['activity','apps','inbox','reviewme','researchnote','hydrospeak','interviewmate','litdesk','jobfinder','research']
    if name in ('HydroSpeak','InterviewMate'):return ['userdata']
    return ['data'] + (['备份','复盘数据'] if name=='ReviewMe' else ['备份'] if name=='ResearchNote' else [])


def allowed(name, rel):
    parts=rel.split('/')
    if not rel or any(not p or p in ('.','..') or p.endswith((' ','.')) or ':' in p or '\\' in p or
                      any(ord(c)<32 or c in '<>"|?*' for c in p) or getattr(os.path,'isreserved',lambda x:PureWindowsPath(x).is_reserved())(p) for p in parts):
        return False
    if name!='LinkHub' and (len(parts)<2 or parts[0] not in scopes(name)):
        return False
    if name=='LinkHub' and parts[0] not in ('activity','apps','inbox','reviewme','researchnote',
                                            'hydrospeak','interviewmate','litdesk','jobfinder','research'):
        return False
    if any(p.casefold() in SKIP for p in parts):
        return False
    return not rel.lower().endswith(('-wal','-shm','-journal','.tmp','.part','.lock','.log')+RUNTIME)


def scan(dirs):
    for name,root in dirs.items():
        for sub in scopes(name):
            start=root/sub
            if start.is_symlink() or start.resolve()!=start:
                raise BackupError('检测到重定向目录 '+name)
            if not start.exists():continue
            def fail(exc):
                raise BackupError('无法读取 '+name+' 数据目录') from exc
            for folder,children,files in os.walk(start,onerror=fail,followlinks=False):
                d=Path(folder)
                children[:]=[c for c in children if c.lower() not in SKIP and not c.startswith('.linkhub-')]
                for c in children:
                    if (d/c).is_symlink() or getattr(d/c,'is_junction',lambda:False)():
                        raise BackupError('发现目录链接，请先检查 '+name)
                for fn in files:
                    src=d/fn
                    rel=src.relative_to(root).as_posix()
                    if allowed(name,rel):
                        if src.is_symlink() or src.resolve()!=src:
                            raise BackupError('不支持文件链接 '+name)
                        yield name+'/'+rel,src


def check_db(path):
    with closing(sqlite3.connect(path.as_uri()+'?immutable=1',uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        if db.execute('PRAGMA quick_check').fetchone()!=('ok',):
            raise BackupError('数据库一致性检查失败')


def copy_data(src,dest,rel):
    dest.parent.mkdir(exist_ok=True,parents=True)
    if rel in DBS:
        end=time.monotonic()+90
        def progress(*_):
            if time.monotonic()>end:raise BackupError('数据库忙，请稍后重试')
        with closing(sqlite3.connect(src.as_uri()+'?mode=ro',uri=True)) as db, closing(sqlite3.connect(dest)) as out:
            db.backup(out,pages=512,progress=progress)
        check_db(dest)
    else:
        old=src.stat()
        shutil.copyfile(src,dest)
        now=src.stat()
        if (old.st_size,old.st_mtime_ns)!=(now.st_size,now.st_mtime_ns):
            raise BackupError('有文件正在修改，暂停录音或编辑后重试')


def sha(file):
    with file.open('rb') as stream:
        h=hashlib.sha256()
        for chunk in iter(lambda:stream.read(CHUNK),b''):h.update(chunk)
        return h.hexdigest()


def key(password,salt):
    if not isinstance(password,str) or not 10<=len(password)<=256:
        raise BackupError('迁移密码请使用 10 至 256 个字符，并独立保管')
    return Scrypt(salt=salt,length=32,n=2**15,r=8,p=1).derive(password.encode())


def seal(src,out,password):
    salt,nonce=os.urandom(16),os.urandom(12)
    header=MAGIC+salt+nonce
    cipher=Cipher(algorithms.AES(key(password,salt)),modes.GCM(nonce)).encryptor()
    cipher.authenticate_additional_data(header)
    with src.open('rb') as f,out.open('xb') as g:
        g.write(header)
        for chunk in iter(lambda:f.read(CHUNK),b''):g.write(cipher.update(chunk))
        g.write(cipher.finalize())
        g.write(cipher.tag)
        g.flush()
        os.fsync(g.fileno())


def unseal(src,out,password):
    from cryptography.exceptions import InvalidTag
    with src.open('rb') as f:
        header=f.read(len(MAGIC)+28)
        left=src.stat().st_size-len(header)-16
        if not header.startswith(MAGIC) or left<=0 or left>MAX_BYTES:
            raise BackupError('文件格式或大小不支持')
        f.seek(-16,2)
        tag=f.read(16)
        f.seek(len(header))
        cipher=Cipher(algorithms.AES(key(password,header[-28:-12])),modes.GCM(header[-12:],tag)).decryptor()
        cipher.authenticate_additional_data(header)
        with out.open('xb') as g:
            while left:
                chunk=f.read(min(CHUNK,left))
                if not chunk:raise BackupError('文件不完整')
                g.write(cipher.update(chunk))
                left-=len(chunk)
            try:g.write(cipher.finalize())
            except InvalidTag:raise BackupError('迁移密码错误或备份已损坏，原数据未改动') from None


def archive(dirs,target,password,profiles=None,notify=lambda _:None,strict=True,plain=False):
    from .plain import allowed_plain,sanitize
    target.mkdir(exist_ok=True,parents=True)
    name='LinkHub-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]+'.lhb'
    if plain:
        name=name[:-4]+'-plain.zip'
        profiles=None
    final=target/name
    part=target/(name+'.part')
    counts={}
    try:
        with tempfile.TemporaryDirectory(prefix='lh-pack-') as tmp:
            tmp=Path(tmp)
            raw=tmp/'archive.zip'
            listing={}
            seen=set()
            with zipfile.ZipFile(raw,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=3) as z:
                for path,src in scan(dirs):
                    if path.casefold() in seen:raise BackupError('存在同名文件')
                    seen.add(path.casefold())
                    app,rel=path.split('/',1)
                    if plain and not allowed_plain(app,rel):continue
                    if app not in counts:notify('复制并校验 '+app)
                    counts[app]=counts.get(app,0)+1
                    f=tmp/'item'
                    copy_data(src,f,rel)
                    if plain:sanitize(f,rel)
                    listing[path]=[f.stat().st_size,sha(f)]
                    z.write(f,path)
                    f.unlink()
                if profiles:
                    z.writestr('sync.json',json.dumps(profiles,ensure_ascii=False).encode())
                z.writestr('manifest.json',json.dumps({'format':1,'created':datetime.now().isoformat(timespec='seconds'),
                           'apps':list(dirs),'shared_folder':str(dirs.get('LinkHub','')),'files':listing},ensure_ascii=False).encode())
            if plain:
                notify('核对明文文件和数据库')
                shutil.copyfile(raw,part)
            else:
                notify('加密并验证可恢复性')
                seal(raw,part,password)
            raw.unlink()
            data,_=unpack(part,password,tmp/'verified',dirs,plain=plain)
            if strict:check_required(data)
            if final.exists():raise BackupError('备份重名')
            part.rename(final)
        return final
    finally:
        if part.exists():part.unlink()


def unpack(src,password,dest,dirs,plain=False):
    from .plain import allowed_plain
    dest.mkdir(parents=True,exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='lh-check-') as tmp:
        raw=Path(tmp)/'archive.zip'
        if plain:raw=src
        else:unseal(src,raw,password)
        with zipfile.ZipFile(raw) as z:
            info=z.infolist()
            if len(info)>250000 or sum(e.file_size for e in info)>MAX_BYTES or len({e.filename.casefold() for e in info})!=len(info):
                raise BackupError('备份大小或文件名异常')
            if z.getinfo('manifest.json').file_size>64*1024**2:raise BackupError('文件清单异常')
            meta=json.loads(z.read('manifest.json'))
            if meta.get('format')!=1 or set(meta['apps'])!=set(dirs):raise BackupError('软件列表或备份版本不符')
            listing=meta['files']
            if set(listing)!=(set(z.namelist())-{'manifest.json','sync.json'}):raise BackupError('文件清单不完整')
            profiles=None
            if 'sync.json' in z.namelist():
                if plain:raise BackupError('明文包不允许附带凭据')
                if z.getinfo('sync.json').file_size>1024**2:raise BackupError('配置异常')
                profiles=json.loads(z.read('sync.json'))
                if not isinstance(profiles,dict):raise BackupError('配置异常')
            for path,(size,checksum) in listing.items():
                app,rel=path.split('/',1)
                if plain and not allowed_plain(app,rel):raise BackupError('明文包包含不允许的文件')
                if app not in dirs or not allowed(app,rel) or z.getinfo(path).file_size!=size:
                    raise BackupError('备份路径或文件大小不符合要求')
                f=dest/path
                f.parent.mkdir(parents=True,exist_ok=True)
                with z.open(path) as r,f.open('xb') as w:shutil.copyfileobj(r,w,CHUNK)
                if sha(f)!=checksum:raise BackupError('备份文件校验失败')
                if rel in DBS:check_db(f)
                if rel in ('userdata/settings.json','data/settings.json','data/config.json'):
                    if not isinstance(json.loads(f.read_text('utf-8-sig')),dict):raise BackupError('配置文件不完整')
            return meta,profiles


def replace_data(dirs,staged,files,swap=os.replace):
    """Stage on each target volume, then replace files. Reverse on any failure."""
    token='.linkhub-'+uuid.uuid4().hex
    done=[]
    temp=[]
    clean=True
    try:
        for name,root in dirs.items():
            work=root/token
            work.mkdir(parents=True,exist_ok=False)
            temp.append(work)
        # Stage everything first. Never overwrite launchers, models or native libraries.
        plan=[]
        for path in files:
            app,rel=path.split('/',1)
            if app not in dirs or not (allowed(app,rel) or path=='JobFinder/data/linkhub-profiles.dpapi'):
                raise BackupError('恢复目标不合法')
            root=dirs[app]
            dst=root/rel
            if dst.is_symlink() or dst.resolve()!=dst or (dst.exists() and not dst.is_file()):
                raise BackupError('目标目录或文件链接不安全')
            incoming=root/token/'new'/rel
            incoming.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(staged/path,incoming)
            if sha(staged/path)!=sha(incoming):raise BackupError('写入目标磁盘时校验失败')
            if rel in DBS:
                for suffix in ('-wal','-shm','-journal'):
                    old=Path(str(dst)+suffix)
                    if old.is_symlink() or old.resolve()!=old:raise BackupError('数据库辅助文件异常')
                    if old.exists():plan.append((old,None,root/token/'old'/(rel+suffix)))
            plan.append((dst,incoming,root/token/'old'/rel))
        for dst,incoming,undo in plan:
            dst.parent.mkdir(exist_ok=True,parents=True)
            exists=dst.exists()
            if exists:
                undo.parent.mkdir(exist_ok=True,parents=True)
                swap(dst,undo)
            done.append((dst,undo if exists else None))
            if incoming:swap(incoming,dst)
    except BaseException:
        for dst,undo in reversed(done):
            try:
                if undo:os.replace(undo,dst)
                elif dst.exists():dst.unlink()
            except OSError:
                clean=False
        if not clean:
            raise BackupError('回退时有文件被占用。请保留各目录下的 '+token+' 和恢复前备份')
        raise
    finally:
        if clean:
            for work in temp:
                if work.name==token and work.parent in dirs.values() and work.resolve()==work:
                    shutil.rmtree(work,ignore_errors=True)


def check_required(meta):
    for app,rel in REQUIRED.items():
        if app+'/'+rel not in meta['files']:
            raise BackupError('缺少 '+app+' 主要数据，请先启动该应用完成初始化')


def safe_folder(value,dirs):
    raw=str(value).strip()
    loc=Path(raw)
    if not raw or not loc.is_absolute() or loc.parent==loc or raw.startswith(('\\\\','//')) or '..' in loc.parts:
        raise BackupError('请填写本地磁盘的绝对文件夹路径')
    real=loc.resolve()
    def nested(name,d):
        if real==d:return True
        if d not in real.parents:return False
        return name!='LinkHub' or real.relative_to(d).parts[0]!='备份'
    if loc!=real or any(nested(n,d) for n,d in dirs.items()) or (real.exists() and not real.is_dir()):
        raise BackupError('请使用独立的本地备份文件夹，不可放进程序或共享数据目录')
    return real


class Remote:
    """Alibaba Cloud OSS V4 signing, multipart handling and CRC checks via the official SDK."""
    def __init__(self,profile):
        import alibabacloud_oss_v2 as oss
        if not re.fullmatch(r'oss-[a-z0-9-]+\.aliyuncs\.com',profile['endpoint']):
            raise BackupError('无效的 OSS Endpoint')
        self.oss=oss
        cfg=oss.config.load_default()
        cfg.region=profile['region']
        cfg.endpoint='https://'+profile['endpoint']
        cfg.credentials_provider=oss.credentials.StaticCredentialsProvider(profile['key'],profile['secret'])
        self.client=oss.Client(cfg)
        self.bucket=profile['bucket']
        self.prefix=profile['prefix'].rstrip('/')+'/'

    def listing(self):
        req=self.oss.ListObjectsV2Request(bucket=self.bucket,prefix=self.prefix+'LinkHub-')
        rows=[]
        for page in self.client.list_objects_v2_paginator().iter_page(req):
            for obj in page.contents or []:
                name=obj.key.removeprefix(self.prefix)
                if valid_name(name,cloud=True):
                    rows.append({'name':name,'size':obj.size,'incremental':name.endswith('.idx')})
        return sorted(rows,key=lambda item:item['name'],reverse=True)

    def pack_sizes(self):
        req=self.oss.ListObjectsV2Request(bucket=self.bucket,prefix=self.prefix+'packs-v1/')
        return {obj.key.removeprefix(self.prefix):int(obj.size)
                for page in self.client.list_objects_v2_paginator().iter_page(req)
                for obj in page.contents or []}

    def put_new(self,name,data):
        result=self.client.put_object(self.oss.PutObjectRequest(
            bucket=self.bucket,key=self.prefix+name,body=data,forbid_overwrite=True,
            content_type='application/octet-stream'))
        if result.status_code!=200:raise BackupError('OSS 上传未成功')

    def read_object(self,name,limit):
        result=self.client.get_object(self.oss.GetObjectRequest(bucket=self.bucket,key=self.prefix+name))
        with closing(result.body) as stream:
            if not 0<int(result.content_length)<=limit:raise BackupError('备份对象过大')
            data=stream.read()
            if len(data)!=int(result.content_length):raise BackupError('备份对象不完整')
            return data

    def upload(self,src):
        if not valid_name(src.name):raise BackupError('无法识别的文件名')
        key=self.prefix+src.name
        self.client.uploader().upload_file(self.oss.PutObjectRequest(bucket=self.bucket,key=key,
            content_type='application/octet-stream',forbid_overwrite=True), str(src))
        result=self.client.head_object(self.oss.HeadObjectRequest(bucket=self.bucket,key=key))
        if int(result.content_length)!=src.stat().st_size:raise BackupError('OSS 文件大小校验未通过，已保留本地文件')

    def download(self,name,dest):
        if not valid_name(name):raise BackupError('无法识别的文件名')
        key=self.prefix+name
        size=int(self.client.head_object(self.oss.HeadObjectRequest(bucket=self.bucket,key=key)).content_length)
        if not 0<size<=MAX_BYTES:raise BackupError('云端备份大小异常')
        self.client.downloader().download_file(self.oss.GetObjectRequest(bucket=self.bucket,key=key),str(dest))
        if dest.stat().st_size!=size:raise BackupError('下载不完整')
