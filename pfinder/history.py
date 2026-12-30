"""User-initiated OSS browsing. Never issue a prefix-wide delete."""
from datetime import datetime,timezone
import secrets,time
from . import account, snapshots

_tickets={}


def _stamp(value):
    return value.astimezone(timezone.utc).isoformat() if isinstance(value,datetime) else str(value or '')


def _ticket(entry):
    code=secrets.token_urlsafe(24)
    if len(_tickets)>2000:_tickets.pop(next(iter(_tickets)))
    _tickets[code]=(time.monotonic()+600,entry)
    return code


def _get(key):
    value=_tickets.get(key)
    if not value or value[0]<time.monotonic():raise ValueError('列表已过期，请刷新后重新选择')
    return value[1]


def _list(remote,app,body,scope):
    prefix=account.PREFIXES[app]
    cursor=body.get('cursor','')
    token=None
    if cursor:
        channel,token=_get(cursor)
        if channel!=scope:raise ValueError('请刷新列表')
    page=remote.client.list_objects_v2(remote.oss.ListObjectsV2Request(
        bucket=remote.bucket,prefix=prefix,max_keys=100,continuation_token=token))
    rows=[]
    for obj in page.contents or []:
        if not obj.key.startswith(prefix):continue
        name=obj.key[len(prefix):]
        if not name:continue
        reason=''
        if app=='backup' and not snapshots.valid_name(name,cloud=True):
            reason='共享数据包受保护' if name.startswith('packs-v1/') else '保留的系统文件'
        if any(p in ('','.','..') for p in name.split('/')) or chr(92) in name or not obj.etag:
            reason='受保护的对象'
        identity=(scope,obj.key,obj.etag,int(obj.size),_stamp(obj.last_modified))
        rows.append(dict(name=name,size=int(obj.size),modified=identity[-1],reason=reason,
                         id='' if reason else _ticket(identity)))
    next_token=page.next_continuation_token if page.is_truncated else None
    return dict(items=rows,cursor=_ticket((scope,next_token)) if next_token else '')


def _delete(remote,app,body,scope):
    ids=body.get('ids')
    if (not isinstance(ids,list) or not 1<=len(ids)<=100 or
        not all(isinstance(i,str) for i in ids) or len(set(ids))!=len(ids) or
        body.get('confirm')!=account.PREFIXES[app] or body.get('bucket')!=remote.bucket):
        raise ValueError('请核对存储桶和所选对象')
    selected=[_get(key) for key in ids]
    for channel,key,_,_,_ in selected:
        if channel!=scope or not key.startswith(account.PREFIXES[app]):
            raise ValueError('存储目标已变更，请刷新列表')
    done=0
    for ticket,(_,key,etag,size,modified) in zip(ids,selected):
        try:
            head=remote.client.head_object(remote.oss.HeadObjectRequest(bucket=remote.bucket,key=key))
            if (head.etag,int(head.content_length),_stamp(head.last_modified))!=(etag,size,modified):
                raise ValueError('内容已变化，请刷新列表')
            result=remote.client.delete_object(remote.oss.DeleteObjectRequest(bucket=remote.bucket,key=key))
            if result.status_code not in (200,204):raise RuntimeError()
        except Exception as exc:
            reason='对象已变化或操作失败，请刷新核对'
            if getattr(exc,'status_code',0)==403:reason='当前身份没有相应读取或删除权限'
            return dict(deleted=done,error=reason)
        _tickets.pop(ticket,None)
        done+=1
    return dict(deleted=done,error='')


def action(op,app,body):
    from . import console
    if app not in account.PREFIXES:raise ValueError('无效目录')
    doc=console.raw()
    if not account.unified(doc):raise ValueError('请先保存统一账户')
    v=account.expand(doc)[app]
    scope=(v['endpoint'],v['bucket'],app)
    try:
        remote=snapshots.Remote(v)
        if op=='history-list':return _list(remote,app,body,scope)
        if op=='history-delete':return _delete(remote,app,body,scope)
        raise ValueError('未知操作')
    except ValueError:raise
    except Exception:
        raise ValueError('读取 OSS 失败，请核对网络、账户及该目录权限') from None

