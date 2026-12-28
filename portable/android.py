"""Personal Windows signing for isolated Android package IDs. No upload or install."""
import argparse
import ctypes
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile


def protect(raw, decrypt=False):
    class Blob(ctypes.Structure):
        _fields_ = [('size',ctypes.c_ulong), ('data',ctypes.c_void_p)]
    buf = ctypes.create_string_buffer(raw)
    src = Blob(len(raw),ctypes.addressof(buf))
    dst = Blob()
    api = ctypes.windll.crypt32
    fn = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not fn(ctypes.byref(src),None,None,None,None,1,ctypes.byref(dst)):
        raise RuntimeError('请使用原 Windows 账户，或从离线密钥恢复')
    try:
        return ctypes.string_at(dst.data,dst.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dst.data))


def run(*cmd, password=''):
    if cmd[0] in ('java','keytool'):
        tool=shutil.which(cmd[0])
        if not tool:raise RuntimeError('请安装 JDK 并将 bin 加入 PATH')
        cmd=(tool,*cmd[1:])
    result = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL,
                            env={**os.environ,'LH_ANDROID_PASSWORD':password}, timeout=240)
    if result.returncode:
        raise RuntimeError('工具未完成，请检查 Android SDK、JDK、安装包或密钥 · '+str(cmd[0]))
    return result.stdout.decode('utf-8','replace')


def material(root, name, action):
    root.mkdir(parents=True,exist_ok=True)
    key = root/(name+'.p12')
    secret = root/(name+'.dpapi')
    opt = ['-storepass:env','LH_ANDROID_PASSWORD']
    if action=='create':
        if key.exists() or secret.exists() or (root/(name+'.sha256')).exists():
            raise ValueError('密钥已存在，禁止替换')
        passwd=secrets.token_urlsafe(36)
        raw=protect(passwd.encode())
        assert protect(raw,True)==passwd.encode()
        with secret.open('xb') as f:
            f.write(raw)
        run('keytool','-genkeypair','-keystore',key,'-storetype','PKCS12',
            '-alias','portable','-keyalg','RSA','-keysize','3072','-validity','18000',
            '-dname','CN='+name+' Portable',*opt,password=passwd)
    elif action=='recover':
        passwd=getpass.getpass('输入离线保存的原密钥密码　')
    else:
        passwd=protect(secret.read_bytes(),True).decode()
    run('keytool','-list','-storetype','PKCS12','-keystore',key,'-alias','portable',*opt,password=passwd)
    if action=='recover':
        tmp=secret.with_suffix('.new')
        tmp.write_bytes(protect(passwd.encode()))
        tmp.replace(secret)
    if action=='offline':
        if not os.isatty(1):
            raise ValueError('密码仅可在本机交互终端离线查看')
        print('单独保管此密码，切勿截图或同步至代码仓库。',passwd)
    return key,passwd


def examine(sdk, apk):
    info=run(sdk/'aapt.exe','dump','badging',apk)
    m=re.search("package: name='([^']+)' versionCode='([0-9]+)'",info)
    cert=run('java','-jar',sdk/'apksigner.jar','verify','--verbose','--print-certs',apk)
    hashes=re.findall(r'certificate SHA-256 digest: ([a-f0-9]{64})',cert)
    if not m or len(hashes)!=1 or 'Verified using v2 scheme (APK Signature Scheme v2): true' not in cert:
        raise ValueError('包名或 APK 签名校验失败')
    return dict(package=m[1],version=int(m[2]),certificate=hashes[0])


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def latest(name, dst):
    base='https://api.github.com/repos/longjs404/'+name
    with urllib.request.urlopen(base+'/releases/tags/latest',timeout=40) as r:
        release=json.load(r)
    apk,=[x for x in release['assets'] if x['name'].endswith('.apk')]
    url=apk['browser_download_url']
    if not url.startswith('https://github.com/longjs404/'+name+'/releases/download/latest/'):
        raise ValueError('请检查官方发布地址')
    with urllib.request.urlopen(url,timeout=120) as response, dst.open('xb') as out:
        shutil.copyfileobj(response,out)
    if 'sha256:'+digest(dst)!=apk.get('digest'):
        raise ValueError('GitHub 文件摘要不匹配')


def main():
    args=argparse.ArgumentParser()
    args.add_argument('action',choices=['create','recover','offline','update'])
    args.add_argument('name',choices=['ResearchNote','ReviewMe'])
    args.add_argument('--private',type=Path,required=True)
    args.add_argument('--sdk',type=Path)
    args.add_argument('--out',type=Path)
    args.add_argument('--source',type=Path)
    args.add_argument('--digest')
    a=args.parse_args()
    key,password=material(a.private,a.name,a.action)
    if a.action!='update':
        print(a.name,'密钥验证通过')
        return
    sdk=a.sdk.resolve()
    a.out.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(dir=a.out) as temp:
        src=Path(temp)/'input.apk'
        if a.source:
            shutil.copyfile(a.source,src)
            if digest(src)!=a.digest:
                raise ValueError('请用 GitHub 发布页的 SHA-256 校验输入')
        else:
            latest(a.name,src)
        meta=examine(sdk,src)
        if meta['package']!='com.longjs.'+a.name.lower()+'.portable':
            raise ValueError('包名变更，已停止')
        with zipfile.ZipFile(src) as z:
            if z.testzip() is not None:
                raise ValueError('APK 解压校验失败')
        dst=a.out/(a.name+'-portable-'+str(meta['version'])+'.apk')
        previous=list(a.out.glob(a.name+'-portable-*.apk'))
        if any(int(p.stem.rsplit('-',1)[-1])>meta['version'] for p in previous):
            raise ValueError('不能降级')
        tmp=Path(temp)/'signed.apk'
        run('java','-jar',sdk/'apksigner.jar','sign','--ks',key,'--ks-key-alias','portable',
            '--ks-pass','env:LH_ANDROID_PASSWORD','--key-pass','env:LH_ANDROID_PASSWORD',
            '--out',tmp,src,password=password)
        new=examine(sdk,tmp)
        if (new['version'],new['package'])!=(meta['version'],meta['package']):
            raise ValueError('签名前后信息不一致')
        pin=key.with_suffix('.sha256')
        if pin.exists() and new['certificate']!=pin.read_text('ascii').strip():
            raise ValueError('签名证书变更，已停止')
        if not pin.exists():
            with pin.open('x',encoding='ascii') as f:
                f.write(new['certificate'])
        if dst.exists():
            if examine(sdk,dst)!=new or digest(dst)!=digest(tmp):
                raise ValueError('同一版本内容发生变化，保留原文件')
        else:
            tmp.rename(dst)
        print(json.dumps(dict(**new,name=dst.name,sha256=digest(dst))))


if __name__=='__main__':
    main()
