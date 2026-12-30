import base64
import json
import sqlite3
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch, Mock
from pfinder import account, history, pairing, snapshots as s, console


class Unified(unittest.TestCase):
    def setUp(self):
        self.body=dict(endpoint='oss-cn-beijing.aliyuncs.com',bucket='suite-fixture',
                       key='demo-id',secret='demo-secret',minutes=30,auto='auto',
                       confirm='apply',encryption='plain')
        with patch.object(account,'hub_defaults',return_value=('sample-token',8790)):
            self.doc=account.compose({},self.body)

    def test_single_credential_and_pairing(self):
        self.assertEqual(json.dumps(self.doc).count('demo-secret'),1)
        all_profiles=account.expand(self.doc)
        self.assertEqual({v['prefix'] for v in all_profiles.values()},set(account.PREFIXES.values()))
        self.assertEqual({v['secret'] for v in all_profiles.values()},{'demo-secret'})
        with patch.object(console,'raw',return_value=self.doc):
            for app in console.CLOUD:
                code=pairing.encode(app,'')
                data=json.loads(zlib.decompress(base64.urlsafe_b64decode(code[4:]+'===')))
                self.assertEqual(data['o']['p'],app+'/')
                self.assertEqual(data['a']['target'],app)
                self.assertEqual(data['a']['minutes'],30)
                self.assertTrue(data['a']['managed'])
                self.assertNotIn('x',data)
        self.assertEqual(account.restore({},self.doc),self.doc)
        updated=account.compose(self.doc,dict(confirm='apply',encryption='password',password='new-password',minutes=90))
        self.assertEqual(account.expand(updated)['researchnote']['password'],'new-password')
        with self.assertRaises(ValueError):account.compose(self.doc,dict(self.body,minutes=0))
        with self.assertRaises(ValueError):account.compose(self.doc,dict(confirm='apply',bucket='other-bucket',encryption='plain'))

    def test_cloud_delete_requires_snapshot_and_unchanged_key(self):
        remote=Mock()
        remote.bucket='suite-fixture'
        prefix='linkhub-backup/'
        name='LinkHub-20261230-010203-abcdef12.lhb.idx'
        obj=Obj(key=prefix+name,etag='a',size=6,last_modified='time')
        pack=Obj(key=prefix+'packs-v1/aa',etag='b',size=2,last_modified='time')
        remote.client.list_objects_v2.return_value=Obj(contents=[obj,pack],is_truncated=False)
        target=('host',remote.bucket,'backup')
        rows=history._list(remote,'backup',{},target)['items']
        self.assertEqual(rows[1]['id'],'')
        body=dict(ids=[rows[0]['id']],confirm=prefix,bucket=remote.bucket)
        with self.assertRaises(ValueError):history._delete(remote,'backup',dict(body,confirm='reviewme/'),target)
        head=Obj(etag='old',content_length=6,last_modified='time')
        remote.client.head_object.return_value=head
        self.assertEqual(history._delete(remote,'backup',body,target)['deleted'],0)
        remote.client.delete_object.assert_not_called()
        head.etag='a'
        remote.client.delete_object.return_value=Obj(status_code=204)
        self.assertEqual(history._delete(remote,'backup',body,target)['deleted'],1)
        with self.assertRaises(ValueError):history._delete(remote,'backup',body,target)

    def test_plain_no_account_credentials_and_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve()
            dirs={app:root/app for app in [*s.REQUIRED,'LinkHub']}
            needle='sensitive-marker'
            for app,rel in s.REQUIRED.items():
                p=dirs[app]/rel
                p.parent.mkdir(parents=True)
                if rel.endswith('.db'):
                    db=sqlite3.connect(p)
                    db.execute('CREATE TABLE meta (k TEXT PRIMARY KEY,v TEXT)')
                    db.execute('INSERT INTO meta VALUES (?,?)',('local_settings',json.dumps(dict(hub_token=needle,theme='light'))))
                    db.execute('INSERT INTO meta VALUES (?,?)',('api_key',needle))
                    db.execute('CREATE TABLE settings_synced (id TEXT PRIMARY KEY,value TEXT,fv TEXT)')
                    db.execute('INSERT INTO settings_synced VALUES (?,?,?)',('app',json.dumps(dict(secret=needle)), '{}'))
                    db.commit()
                    db.close()
                else:
                    p.write_text(json.dumps(dict(lan=dict(token=needle,port=18796),llm=dict(key=needle))))
                (p.parent/'secrets.dat').write_text(needle)
                (p.parent/'old.zip').write_text(needle)
            file=s.archive(dirs,root/'save',None,{'account':needle},plain=True)
            self.assertTrue(s.valid_name(file.name))
            self.assertFalse(s.valid_name(file.name+'.idx',True))
            with zipfile.ZipFile(file) as z:
                self.assertNotIn('sync.json',z.namelist())
                for item in z.namelist():
                    self.assertNotIn(needle.encode(),z.read(item))
            result,profiles=s.unpack(file,None,root/'target',dirs,plain=True)
            s.check_required(result)
            self.assertIsNone(profiles)
            self.assertEqual(json.loads((root/'target/InterviewMate/userdata/settings.json').read_text())['lan'],{'port':18796})

