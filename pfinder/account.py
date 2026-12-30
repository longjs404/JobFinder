"""A single OSS account. Channel prefixes never come from the browser."""
import json
import secrets
from . import paths

SCHEMA='linkhub.account.v1'
PREFIXES={'reviewme':'reviewme/','researchnote':'researchnote/',
          'hydrospeak':'hydrospeak/','backup':'linkhub-backup/'}
FIELDS=('endpoint','region','bucket','key','secret')


def unified(doc):
    return doc.get('schema')==SCHEMA


def expand(doc):
    if 'schema' not in doc:return doc
    if not unified(doc):raise ValueError('请检查统一账户版本')
    return {app:dict(**doc['account'],prefix=prefix,mode='oss',urls='',
                     token=doc['token'] if app=='hydrospeak' else '',
                     password=doc['passwords'].get(app,''))
            for app,prefix in PREFIXES.items()}


def overview(doc):
    source=preferred(doc)
    return dict(managed=unified(doc),minutes=doc.get('minutes',30),
                auto=doc.get('auto','inherit'),prefixes=PREFIXES,
                source=source,encrypted=bool(doc.get('passwords',{}).get('reviewme')),
                port=doc.get('port',8790))


def preferred(doc):
    profiles=expand(doc)
    return next((name for name in PREFIXES if profiles.get(name,{}).get('mode') in ('both','oss')), '')


def hub_defaults():
    f=paths.ROOT.parent/'HydroSpeakHub/hub_data/config.json'
    if f.is_file():
        if f.resolve()!=f:raise ValueError('请检查 HydroSpeakHub 路径')
        v=json.loads(f.read_text('utf-8-sig'))
        return v.get('token') or secrets.token_urlsafe(24),int(v['server']['port'])
    return secrets.token_urlsafe(24),8790


def checked(doc):
    from .console import validate
    if not unified(doc):raise ValueError('未知的账户版本')
    a=doc['account']
    if set(a)!=set(FIELDS):raise ValueError('统一账户字段错误')
    v=validate('reviewme',dict(**a,mode='oss',prefix=PREFIXES['reviewme']),{})
    if v['region']!=v['endpoint'][4:].split('.')[0].removesuffix('-internal'):
        raise ValueError('地域与 Endpoint 不匹配')
    if doc['auto'] not in ('inherit','auto','manual'):raise ValueError('同步开关无效')
    for field,maximum in [('minutes',1440),('port',65535)]:
        if type(doc[field]) is not int or not 1<=doc[field]<=maximum:raise ValueError('时间或端口超出范围')
    if not isinstance(doc['token'],str) or not 1<=len(doc['token'])<=512:raise ValueError('中转令牌无效')
    pw=doc['passwords']
    if not isinstance(pw,dict) or set(pw)!={'reviewme','researchnote'} or any(
        not isinstance(x,str) or len(x)>256 or (x and len(x)<6) for x in pw.values()):
        raise ValueError('同步口令至少 6 个字符')
    return dict(schema=SCHEMA,account={k:v[k] for k in FIELDS},
                minutes=doc['minutes'],auto=doc['auto'],passwords=pw,
                port=doc['port'],token=doc['token'])


def compose(doc,body):
    if body.get('confirm')!='apply':raise ValueError('请确认统一配置')
    source=body.get('source') or preferred(doc)
    if source and source not in PREFIXES:raise ValueError('未知方案')
    base=expand(doc).get(source,{})
    a={k:body.get(k,'').strip() or base.get(k,'') for k in FIELDS}
    if body.get('endpoint') and not body.get('region'):a['region']=''
    if bool(body.get('key'))!=bool(body.get('secret')):raise ValueError('请同时更新 ID 和 Secret')
    if base and not body.get('key') and (a['bucket']!=base['bucket'] or a['endpoint']!=base['endpoint']):
        raise ValueError('换桶或地域需要重新提供 ID 和 Secret')
    if body.get('encryption')=='plain':
        passwords={'reviewme':'','researchnote':''}
    elif body.get('encryption')=='password':
        pw=body.get('password') or doc.get('passwords',{}).get('reviewme','')
        if not pw:raise ValueError('请输入日常同步口令')
        passwords={'reviewme':pw,'researchnote':pw}
    else:
        raise ValueError('请选择同步加密方式')
    token,port=(doc['token'],doc['port']) if unified(doc) else hub_defaults()
    return checked(dict(schema=SCHEMA,account=a,token=token,port=port,
                        auto=body.get('auto','inherit'),minutes=int(body.get('minutes',30)),
                        passwords=passwords))


def restore(doc,saved):
    from .console import validate
    if 'schema' in saved:return checked(saved)
    if unified(doc):return doc
    return {**doc,**{k:validate(k,v,{}) for k,v in saved.items() if k in PREFIXES}}

