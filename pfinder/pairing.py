"""Produce native mobile connection codes locally. Never return clear tokens in status."""
import base64
import io
import ipaddress
import json
import socket
import zlib
from urllib.parse import urlencode
from . import paths,console,account
from suite_background import portable

NAMES={'researchnote':'ResearchNote','hydrospeak':'HydroSpeak','interviewmate':'InterviewMate','reviewme':'ReviewMe'}

def addresses():
    found=[]
    for a in socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET):
        ip=ipaddress.ip_address(a[4][0])
        if not (ip.is_private or ip in ipaddress.ip_network('100.64.0.0/10')) or ip.is_loopback or ip.is_link_local or ip.is_unspecified:continue
        if str(ip) not in found:found.append(str(ip))
    return found

def source(app):
    parent=paths.ROOT.parent
    if app in console.CLOUD:
        with console.LOCK:doc=console.raw()
        if account.unified(doc):
            profile=account.expand(doc)[app]
            profile['policy']=dict(target=app,managed=True,auto=doc['auto'],minutes=doc['minutes'])
            return (doc['port'] if app=='hydrospeak' else None),profile['token'],profile
    if app=='reviewme':
        with console.LOCK:
            profile=console.load().get('reviewme',{})
        return None,'',profile
    if app=='interviewmate':
        exe=portable(parent,'InterviewMate')
        if not exe:raise ValueError('缺少 InterviewMate')
        file=exe.parent/'userdata/settings.json'
    elif app=='researchnote':file=parent/'ResearchNoteHub/ResearchNoteHub.json'
    elif app=='hydrospeak':file=parent/'HydroSpeakHub/hub_data/config.json'
    else:raise ValueError('未知设备')
    if file.resolve()!=file or not file.is_file():raise ValueError('请先启动对应的同步服务并完成初始化')
    cfg=json.loads(file.read_text('utf-8-sig'))
    if app=='interviewmate':cfg=cfg.get('lan',{})
    endpoint=cfg.get('server',cfg)
    if endpoint.get('allow_lan') is False or endpoint.get('host') in ('localhost','127.0.0.1') or cfg.get('enabled') is False:
        raise ValueError('该服务未启用局域网配对')
    token=cfg.get('token')
    port=int(endpoint.get('port') or 0)
    if not 0<port<=65535 or not isinstance(token,str) or not token.strip():raise ValueError('请先设置同步端口与配对口令')
    return port,token,{}

def encode(app,address):
    port,token,profile=source(app)
    if profile.get('policy'):
        data=console.connection(app,profile)[4:]
        doc=json.loads(zlib.decompress(base64.urlsafe_b64decode(data+'='*(-len(data)%4))))
        doc['a']=profile['policy']
        if app=='hydrospeak' and address:
            if address not in addresses():raise ValueError('请选择电脑当前的局域网地址')
            doc['u']=['http://'+address+':'+str(port)]
    elif app=='reviewme':
        if profile.get('mode')!='oss':raise ValueError('请在同步配置中保存 ReviewMe OSS 方案')
        msg=console.connection(app,profile)
        data=msg[4:]
        doc=json.loads(zlib.decompress(base64.urlsafe_b64decode(data+'='*(-len(data)%4))))
        doc['a']={'target':'reviewme'}
    else:
        if address not in addresses():raise ValueError('请选择电脑当前的局域网地址')
        if app=='interviewmate':
            return 'interviewmate://connect?'+urlencode({'h':address,'p':port,'t':token})
        url='http://'+address+':'+str(port)
        doc={'v':1,'t':token,('u' if app=='hydrospeak' else 'h'):[url],'a':{'target':app}}
    prefix='HS1.' if app=='hydrospeak' else 'RN1.'
    return prefix+base64.urlsafe_b64encode(zlib.compress(json.dumps(doc,separators=(',',':')).encode(),9)).decode().rstrip('=')

def action(op,app,body):
    if op=='options':
        items=[]
        for key,label in NAMES.items():
            try:
                port,_,profile=source(key)
                reason='' if port or profile else '请先保存 OSS 方案'
            except (ValueError,OSError):port,reason=None,'需启动或检查配置'
            online=False
            if port:
                with socket.socket() as s:
                    s.settimeout(.15)
                    online=s.connect_ex(('127.0.0.1',port))==0
            items.append(dict(id=key,label=label,port=port,online=online,reason=reason))
        return dict(ips=addresses(),items=items)
    if op!='code' or body.get('confirm')!=app or app not in NAMES:raise ValueError('请确认配对目标')
    try:import segno
    except ImportError:raise ValueError('二维码依赖未就绪，请更新便携包') from None
    code=encode(app,body.get('address'))
    stream=io.BytesIO()
    segno.make_qr(code,error='m').save(stream,kind='png',scale=7,border=4)
    return {'image':'data:image/png;base64,'+base64.b64encode(stream.getvalue()).decode()}
