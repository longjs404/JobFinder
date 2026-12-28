import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from pfinder import snapshots as s


class Snapshots(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=self.root=Path(tmp.name).resolve()
        self.dirs={n:root/n for n in [*s.REQUIRED,'LinkHub']}
        self.folder=root/'backup'
        self.password='portable-test-密码'
        for n,rel in s.REQUIRED.items():
            f=self.dirs[n]/rel
            f.parent.mkdir(parents=True)
            if f.suffix=='.db':
                db=sqlite3.connect(f)
                db.execute('create table items (id text)')
                db.execute("insert into items values ('example')")
                db.commit()
                db.close()
            else:f.write_text('{"lan":{"port":18796}}','utf8')
        self.plan=self.dirs['LinkHub']/'reviewme/plan.json'
        self.plan.parent.mkdir(parents=True)
        self.plan.write_text('{"goals":["测试"]}','utf8')
        self.cache=self.dirs['JobFinder']/'data/cache'
        self.cache.mkdir()
        (self.cache/'foo').write_bytes(b'test')
        self.asset=self.dirs['ReviewMe']/'data/app.so'
        self.asset.write_bytes(b'program')

    def pack(self):
        return s.archive(self.dirs,self.folder,self.password,{'profile':{'password':'bogus-pass'}})

    def test_round_trip_live_wal_and_unicode(self):
        db=sqlite3.connect(self.dirs['ReviewMe']/s.REQUIRED['ReviewMe'])
        self.addCleanup(db.close)
        db.execute('PRAGMA journal_mode=WAL')
        db.execute("insert into items values ('second')")
        db.commit()
        file=self.pack()
        self.assertNotIn(b'bogus-pass',file.read_bytes())
        tmp=self.root/'out'
        meta,cfg=s.unpack(file,self.password,tmp,self.dirs)
        self.assertEqual(cfg['profile']['password'],'bogus-pass')
        self.assertEqual(len(meta['files']),7)
        self.assertEqual((tmp/'LinkHub/reviewme/plan.json').read_bytes(),self.plan.read_bytes())
        copy=sqlite3.connect(tmp/'ReviewMe/data/reviewme.db')
        self.assertEqual(copy.execute('select count(*) from items').fetchone()[0],2)
        copy.close()
        db.close()
        self.plan.write_text('{}')
        s.replace_data(self.dirs,tmp,meta['files'])
        self.assertIn('测试',self.plan.read_text('utf8'))
        self.assertEqual(self.asset.read_bytes(),b'program')

    def test_refuse_wrong_password_or_modified_data(self):
        file=self.pack()
        with self.assertRaises(s.BackupError):s.unpack(file,'unrelated-password',self.root/'bad',self.dirs)
        data=bytearray(file.read_bytes())
        data[len(data)//2]^=1
        file.write_bytes(data)
        with self.assertRaises(s.BackupError):s.unpack(file,self.password,self.root/'bad2',self.dirs)
        self.assertEqual(list((self.root/'bad2').iterdir()),[])

    def test_rollback_on_busy_file(self):
        meta,_=s.unpack(self.pack(),self.password,self.root/'restore',self.dirs)
        self.plan.write_bytes(b'newer')
        calls=[]
        def fail(a,b):
            calls.append(a)
            if len(calls)==6:raise PermissionError('busy')
            os.replace(a,b)
        baseline={k:s.sha(p) for k,p in s.scan(self.dirs)}
        with self.assertRaises(PermissionError):s.replace_data(self.dirs,self.root/'restore',meta['files'],fail)
        self.assertEqual({k:s.sha(p) for k,p in s.scan(self.dirs)},baseline)

    def test_rebase_shared_folder_on_verified_staging_only(self):
        from pfinder.transfer import relocate_shared_folder
        original=str(self.dirs['LinkHub'])+os.sep
        alternative=str(self.root/'shared-by-user')
        records={
            'LitDesk':('data',{'linkage':{'dir':original,'enabled':True}}),
            'ReviewMe':('data',{'linkhub':{'dir':alternative}}),
            'ResearchNote':('data',{'linkage_dir':original}),
            'InterviewMate':('userdata',{'linkhub':{'dir':original},'lan':{'port':18796}}),
        }
        for app,(folder,obj) in records.items():
            p=self.dirs[app]/folder/'settings.json'
            p.write_text(json.dumps(obj),'utf8')
        db=sqlite3.connect(self.dirs['HydroSpeak']/s.REQUIRED['HydroSpeak'])
        db.execute('CREATE TABLE meta(k TEXT PRIMARY KEY,v TEXT NOT NULL)')
        db.execute('INSERT INTO meta VALUES(?,?)',('local_settings',json.dumps(dict(linkage_dir=original,volume=51))))
        db.commit()
        db.close()
        dest=self.root/'ready'
        meta,_=s.unpack(self.pack(),self.password,dest,self.dirs)
        relocated={n:self.root/'新 电脑'/n for n in self.dirs}
        self.assertEqual(Path(meta['shared_folder']),self.dirs['LinkHub'])
        relocate_shared_folder(dest,meta,relocated)
        def obj(app):
            return json.loads((dest/app/records[app][0]/'settings.json').read_text('utf8'))
        self.assertEqual(obj('LitDesk')['linkage'],dict(dir='',enabled=True))
        self.assertEqual(obj('ReviewMe')['linkhub']['dir'],alternative)
        self.assertEqual(obj('ResearchNote')['linkage_dir'],'')
        self.assertEqual(obj('InterviewMate'),dict(linkhub=dict(dir=''),lan=dict(port=18796)))
        db=sqlite3.connect(dest/'HydroSpeak'/s.REQUIRED['HydroSpeak'])
        self.assertEqual(json.loads(db.execute('SELECT v FROM meta').fetchone()[0]),dict(linkage_dir='',volume=51))
        db.close()
        self.assertEqual(json.loads((self.dirs['LitDesk']/'data/settings.json').read_text('utf8')),records['LitDesk'][1])

    def test_paths_and_missing_data(self):
        for p in ['data/../try','data/c:/foo','data\\x','data/aa.exe','data/tmp/log','data/CON','data/a.','data/ab:cd','data/./p','other.txt']:
            self.assertFalse(s.allowed('JobFinder',p),p)
        for p in ('other',str(self.cache),str(self.dirs['LinkHub'])):
            with self.assertRaises(s.BackupError):s.safe_folder(p,self.dirs)
        (self.dirs['LitDesk']/s.REQUIRED['LitDesk']).unlink()
        with self.assertRaises(s.BackupError):self.pack()
        self.assertFalse(list(self.folder.glob('*.lhb')))

    def test_transport(self):
        import types
        profile={'region':'cn-hangzhou','bucket':'sample-store','endpoint':'oss-cn-hangzhou.aliyuncs.com',
                 'prefix':'backups/','key':'demo','secret':'bogus'}
        r=s.Remote(profile)
        file=self.pack()
        dest=self.root/'copy'
        stored={}
        def upload(req,fn):
            self.assertTrue(req.forbid_overwrite)
            stored[req.key]=Path(fn).read_bytes()
        def download(req,fn):Path(fn).write_bytes(stored[req.key])
        with patch.object(r,'client') as mock:
            mock.uploader.return_value.upload_file.side_effect=upload
            mock.downloader.return_value.download_file.side_effect=download
            mock.head_object.return_value.content_length=file.stat().st_size
            r.upload(file)
            obj=types.SimpleNamespace(key='backups/'+file.name,size=file.stat().st_size)
            mock.list_objects_v2_paginator.return_value.iter_page.return_value=[types.SimpleNamespace(contents=[obj])]
            self.assertEqual(r.listing()[0]['name'],file.name)
            r.download(file.name,dest)
            self.assertEqual(s.sha(dest),s.sha(file))
            with self.assertRaises(s.BackupError):r.download('../x',dest)
