"""Local research history. Source apps remain authoritative for notes, papers and goals."""
import json
import sqlite3
import threading
import uuid
from contextlib import closing
from datetime import date,datetime,timedelta
from urllib.parse import urlencode
from . import paths,work
from suite_background import portable

LOCK=threading.RLock()
PHASES=('博士','博后','高校任教','退休')
DRAFTS=('完成博士论文，保留可验证的研究线索','形成独立课题，推进论文、合作与教职申请',
        '持续积累研究成果，兼顾教学与学生培养','整理研究档案与方法，延续有兴趣的合作')
STATES=('待验证','推进中','待复核','暂停','完成')
VERSION=1

def folder():
    p=work.hub.root/'research'
    if p.resolve()!=p:raise ValueError('请使用真实的科研档案目录')
    p.mkdir(parents=True,exist_ok=True)
    return p

def load():
    p=folder()/'timeline.json'
    if not p.exists():return dict(version=VERSION,events=[])
    if p.is_symlink():raise ValueError('请检查档案路径')
    data=json.loads(p.read_text('utf8'))
    if data.get('version')!=VERSION or not isinstance(data.get('events'),list):
        raise ValueError('档案版本不兼容，原件已保留')
    return data

def state(data):
    cards={}
    goals={}
    phase=PHASES[0]
    for e in data['events']:
        if e['kind']=='phase':
            phase=e['phase']
            goals[phase]=e['goal']
        else:cards[e['id']]=e
    return phase,goals,cards

def field(obj,name,limit=200,required=False):
    s=obj.get(name,'')
    if not isinstance(s,str) or len(s)>limit or '\0' in s:raise ValueError('请检查输入内容及长度')
    if required and not s.strip():raise ValueError('请补全想法、进展或下一步')
    return s.strip()

def query(app,name,sql,params=()):
    exe=portable(paths.ROOT.parent,app)
    if not exe:return []
    path=exe.parent/'data'/name
    if not path.is_file() or path.resolve()!=path:return []
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2)) as c:
        c.execute('PRAGMA query_only=ON')
        c.row_factory=sqlite3.Row
        return [dict(r) for r in c.execute(sql,params)]

def ideas():
    return query('ResearchNote','researchnote.db',
        "SELECT id,substr(body,1,4000) AS body,created FROM entries WHERE kind='idea' AND deleted=0 AND trim(body)<>'' ORDER BY created DESC")

def papers(q='',uid=''):
    select="SELECT uid,doi,enl_id,title,first_author,year,journal FROM papers WHERE status='active'"
    if uid:
        sql=select+" AND uid=?"
        args=(uid,)
    else:
        terms=q.lower().split()[:6]
        sql=select+" AND instr(lower(coalesce(title,'')||' '||coalesce(doi,'')||' '||coalesce(authors,'')||' '||coalesce(journal,'')||' '||coalesce(year,'')),?)>0"*len(terms)
        sql+=" ORDER BY updated_at DESC LIMIT 20"
        args=terms
    return query('LitDesk','litdesk2.db',sql,args)

def citation(p):
    return ' · '.join(str(p.get(k)) for k in ('first_author','year','title','journal','doi','locator') if p.get(k))

def paper_link(p):
    return 'litdesk://paper?'+urlencode({k:str(p[k]) for k in ('doi','title') if p.get(k)} or {'enlId':p.get('enl_id','')})

def atomic(name,text):
    p=folder()/name
    tmp=folder()/(name+'.tmp')
    if tmp.is_symlink() or p.is_symlink():raise ValueError('文件指向异常，已停止写入')
    tmp.write_text(text,'utf8')
    tmp.replace(p)

def render(data):
    phase,goals,cards=state(data)
    lines=['# 科研想法与推进记录','','当前阶段 · '+phase,'']
    for stage,draft in zip(PHASES,DRAFTS):
        lines.extend(['## '+stage,goals.get(stage) or '【草案】'+draft,''])
    lines.extend(['## 时间线',''])
    for e in data['events']:
        lines.append('### '+e['time']+' · '+e['phase'])
        if e['kind']=='phase':
            lines.extend([e['goal'] or '使用阶段草案',''])
            continue
        lines.extend([e['title']+' · '+e['state'],'','记录编号 '+e['id'],e['detail'],'',
                      '本次进展 · '+e['update'],'下一步 · '+e['next'],'回看日期 · '+e['due'],
                      '关联目标 · '+e['goalTitle']])
        if e['source']:lines.append('ResearchNote 记录 '+e['source'])
        for p in e['papers']:lines.append('- '+citation(p)+' · '+paper_link(p))
        lines.append('')
    atomic('科研档案.md','\n'.join(lines)+'\n')
    atomic('focus.json',json.dumps(dict(version=1,phase=phase,goal=goals.get(phase) or '',rev=len(data['events'])),ensure_ascii=False))

def snapshot(data):
    phase,goals,cards=state(data)
    warnings=[]
    try:notes=ideas()
    except sqlite3.Error:
        notes=[]
        warnings.append('ResearchNote 索引暂不可读，档案未改动')
    used={x['source'] for x in cards.values()}
    today=date.today()
    values=[]
    for card in cards.values():
        row=dict(card)
        row['papers']=[dict(p,link=paper_link(p)) for p in card['papers']]
        row['review']=card['state'] not in ('暂停','完成') and (
            (card['due'] and card['due']<=today.isoformat()) or
            (today-date.fromisoformat(card['time'][:10])).days>=14)
        values.append(row)
    values.sort(key=lambda e:(e['state'] in ('暂停','完成'),not e['review'],e['due'] or '9999',e['title']))
    return dict(phase=phase,phases=list(PHASES),drafts=list(DRAFTS),goals=goals,states=list(STATES),cards=values,
                fresh=[v for v in notes if v['id'] not in used],rev=len(data['events']),
                warnings=warnings,today=today.isoformat(),nextWeek=(today+timedelta(days=7)).isoformat())

def action(op,app,body):
    with LOCK:
        if op=='papers':
            try:return dict(items=papers(field(body,'q'),field(body,'uid')))
            except sqlite3.Error:raise ValueError('LitDesk 文献库暂不可用，请检查便携目录') from None
        data=load()
        if op=='status':return snapshot(data)
        if op=='history':
            uid=field(body,'id')
            return dict(items=[r for r in data['events'] if r.get('id')==uid])
        phase,goals,cards=state(data)
        if op=='export':
            render(data)
            return dict(path=str(folder()/'科研档案.md'))
        if op=='task':
            row=cards.get(field(body,'id'))
            if not row or not row['next']:raise ValueError('请先记录下一步')
            import hashlib
            due=row['due'] or date.today().isoformat()
            token=hashlib.sha256(json.dumps([row['id'],row['next'],row['goal'],due]).encode()).hexdigest()[:24]
            work.hub.deliver('reviewme','task','idea-'+token,row['next'],row['title'],
                             'researchnote://entry?'+urlencode({'id':row['source']}) if row['source'] else '',
                             {'due':due,'period':'week','goal':row['goal']},[{'doi':p['doi']} for p in row['papers'] if p.get('doi')])
            return {'ok':True}
        if body.get('rev')!=len(data['events']):raise ValueError('另一窗口已修改记录，刷新后再保存')
        now=datetime.now().isoformat(timespec='seconds')
        if op=='phase':
            stage=field(body,'phase')
            if stage not in PHASES:raise ValueError('请选择阶段')
            event=dict(kind='phase',phase=stage,goal=field(body,'goal',1500),time=now)
        elif op=='save':
            uid=field(body,'id')
            if uid and uid not in cards:raise ValueError('找不到原记录，请刷新')
            previous=cards.get(uid,{})
            source=field(body,'source')
            if previous and source!=previous.get('source'):raise ValueError('不允许更换原始记录')
            if source and not previous:
                if not any(x['id']==source for x in ideas()):raise ValueError('找不到原始想法')
                if any(x['source']==source for x in cards.values()):raise ValueError('已关联这条想法')
            due=field(body,'due')
            if due:due=date.fromisoformat(due).isoformat()
            status=field(body,'state')
            if status not in STATES:raise ValueError('请选择推进状态')
            gid=field(body,'goal')
            target=next((g for g in work.info()['plan']['goals'] if g.get('id')==gid),{})
            saved={x['uid']:x for x in previous.get('papers',[])}
            refs=[]
            if not isinstance(body.get('papers'),list) or len(body['papers'])>60:raise ValueError('请检查文献清单')
            for p in body['papers']:
                key=field(p,'uid',200,True)
                if any(x['uid']==key for x in refs):continue
                old=saved.get(key)
                current=(papers(uid=key) or [None])[0]
                if old and (not current or old.get('doi')!=current.get('doi')):current=old
                if not current:raise ValueError('文献已移出有效库，未保存更改')
                refs.append(dict(current,locator=field(p,'locator',800)))
            event=dict(kind='record',time=now,id=uid or uuid.uuid4().hex,phase=phase,source=source,
                       title=field(body,'title',240,True),detail=field(body,'detail',12000),state=status,
                       update=field(body,'update',6000,bool(previous)),next=field(body,'next',1000,status not in ('暂停','完成')),
                       due=due,papers=refs,goal=gid,goalTitle=target.get('title') or (previous.get('goalTitle','') if gid else ''))
        else:raise ValueError('不支持的操作')
        event['rev']=len(data['events'])+1
        data['events'].append(event)
        atomic('timeline.json',json.dumps(data,ensure_ascii=False,indent=2))
        result=snapshot(data)
        try:render(data)
        except (OSError,ValueError):result['warnings'].append('记录已保存，Markdown 正被占用，请稍后重新导出')
        return result
