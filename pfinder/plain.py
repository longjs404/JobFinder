"""Password-free data exports. Application secrets and nested backups are excluded."""
import json
import re
import sqlite3
from contextlib import closing
from pathlib import PurePosixPath

from .snapshots import BackupError, DBS, check_db

SENSITIVE=re.compile(r'secret|password|passwd|passphrase|credential|token|bearer|cookie|authorization|authheader|connectioncode|accesskey|privatekey|apikey|keyring|signingkey|sessionid|refreshkey|encryptionkey|^key$|^keys$|^sync$|^sync(key|password)|^oss|^relay|^hubserver|^llm$|^providers?$|^proxy$|^headers?$|^apikeys$|^vault|^secrets?|^auth$|^accessid|^accesssecret|^profiledirty',re.I)
CODES=re.compile(r'^(?:RN1|HS1)\.|^Bearer\s+|[?&](?:token|access_key|api_key|secret|password|signature|t)=|^https?://[^/]+@|^LTAI[A-Za-z0-9]{12,}$',re.I)
SAFE_MEDIA={'.png','.jpeg','.jpg','.webp','.gif','.mp3','.mp4','.m4a','.ogg','.wav','.webm','.flac','.pdf','.docx','.xlsx','.pptx','.enl','.md','.txt','.csv','.srt','.vtt','.aac','.opus'}


def sensitive(name):
    return bool(SENSITIVE.search(re.sub('[^a-z0-9]','',str(name).lower())))


def allowed_plain(app,rel):
    p=PurePosixPath(rel)
    if rel in DBS:return True
    if any(sensitive(s) or s.lower() in {'备份','backups','backup','logs','cache','cookies','sessions','browser','webview'} for s in p.parts):
        return False
    suffix=p.suffix.lower()
    if app=='JobFinder':
        return rel in {'data/config.json','data/model-selection.json','data/plan-draft.json','data/sources.json'}
    if app=='LinkHub':return suffix in {'.json','.md'}
    if suffix=='.json':return p.name in {'settings.json','config.json'} or app=='InterviewMate'
    if any(s in ('blobs','attachments') for s in p.parts) and re.fullmatch('[a-f0-9]{64}',p.name):
        return True
    return suffix in SAFE_MEDIA


def scrub(value):
    if isinstance(value,dict):
        return {k:scrub(v) for k,v in value.items() if not sensitive(k)}
    if isinstance(value,list):return [scrub(x) for x in value]
    if isinstance(value,str) and CODES.search(value.strip()):return ''
    return value


def _database(file):
    with closing(sqlite3.connect(file)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA secure_delete=ON')
        db.execute('PRAGMA journal_mode=DELETE')
        names={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        with db:
            for table in ('cache','logs'):
                if table in names:db.execute('DELETE FROM '+table)
            for table in ('meta','settings_synced'):
                if table not in names:continue
                cols={r[1] for r in db.execute('PRAGMA table_info('+table+')')}
                k,v=('k','v') if 'k' in cols else ('key','value')
                if {'id','value'} <= cols:k,v='id','value'
                if not {k,v}<=cols:raise BackupError('无法确认设置表结构，已停止明文备份')
                for name,val in db.execute(f'SELECT {k},{v} FROM {table}').fetchall():
                    if sensitive(name) or isinstance(val,bytes) or (isinstance(val,str) and CODES.search(val)):
                        db.execute(f'DELETE FROM {table} WHERE {k}=?',(name,))
                    elif isinstance(val,str) and val.lstrip().startswith(('{','[')):
                        try:obj=json.loads(val)
                        except ValueError:raise BackupError('设置格式不完整，无法生成明文备份') from None
                        clean=scrub(obj)
                        if clean!=obj:
                            db.execute(f'UPDATE {table} SET {v}=? WHERE {k}=?',(json.dumps(clean,ensure_ascii=False),name))
        db.execute('VACUUM')
    check_db(file)


def sanitize(file,rel):
    if rel in DBS:
        _database(file)
    elif rel.lower().endswith('.json'):
        obj=json.loads(file.read_text('utf-8-sig'))
        file.write_text(json.dumps(scrub(obj),ensure_ascii=False,indent=2),encoding='utf-8')

