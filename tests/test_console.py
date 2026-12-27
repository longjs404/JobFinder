"""The console tests use a disposable vault and never touch the clipboard or cloud."""
import base64
import json
import os
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from test_work import app, TestClient, db, work
from pfinder import console


class TestConsole(unittest.TestCase):
    def setUp(self):
        db.init()
        self.client=TestClient(app,base_url='http://127.0.0.1:8766',headers={'X-PF':'1'})
        self.addCleanup(self.client.close)
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher=patch.object(console,'VAULT',Path(tmp.name)/'fake.bin')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.oss=dict(mode='oss',bucket='sample-2026',endpoint='https://oss-cn-hangzhou.aliyuncs.com',
                      prefix='reviewme/',key='demo-id',secret='demo-credential',password='demo-pass')

    def post(self,action,**obj):
        return self.client.post('/api/linkhub/'+action,json=obj)

    def test_access_and_page(self):
        self.assertIn('我的规划',self.client.get('/linkhub').text)
        for k in console.NAMES:
            self.assertIn('<svg',self.client.get('/api/linkhub/icon/'+k).text)
        self.assertEqual(self.client.get('/api/linkhub/icon/bad').status_code,404)
        for k,v in [('Origin','https://example.org'),('Host','example.org'),('X-PF',''),('Origin','chrome-extension://a'),('Sec-Fetch-Site','cross-site')]:
            self.assertEqual(self.client.post('/api/linkhub/status',headers={k:v}).status_code,403)
        self.assertEqual(self.post('launch',app='../jobfinder').status_code,400)
        self.assertEqual(self.post('save',app='litdesk',**self.oss).status_code,400)
        with patch.object(console,'processes',return_value={'reviewme.exe':99}),patch.object(console,'restore',return_value=True),patch.object(console.subprocess,'Popen') as p:
            self.assertTrue(self.post('launch',app='reviewme').json()['ok'])
            p.assert_not_called()

    def test_codecs(self):
        for k in console.CLOUD:
            fields=dict(self.oss,prefix=k+'/')
            if k!='reviewme':
                fields.update(mode='both',urls='http://localhost:8790 https://example.org',token='demo-token')
            if k=='hydrospeak':fields.pop('password')
            profile=console.validate(k,fields,{})
            code=console.connection(k,profile)
            self.assertTrue(code.startswith('HS1.' if k=='hydrospeak' else 'RN1.'))
            decoded=json.loads(zlib.decompress(base64.urlsafe_b64decode(code[4:]+'===')))
            self.assertEqual(decoded['o']['s'],fields['secret'])
            self.assertEqual(decoded['o']['r'],'cn-hangzhou')
            self.assertEqual(console.validate(k,{'code':code},{}),profile)

    def test_reuse(self):
        rm=console.validate('reviewme',self.oss,{})
        rn=console.validate('researchnote',dict(reuse='reviewme',mode='oss',prefix='researchnote/'),{'reviewme':rm})
        self.assertEqual(rn['secret'],rm['secret'])
        self.assertNotEqual(rn['prefix'],rm['prefix'])
        self.assertFalse(rn['password'])
        self.assertFalse(rn['token'])

    def test_validation(self):
        for overrides in [dict(prefix='researchnote/'),dict(prefix='../x'),dict(code='RN1.123'),dict(mode='hub'),dict(bucket='a!'),dict(secret=''),dict(endpoint='bad.example')]:
            self.assertEqual(self.post('save',app='reviewme',**(self.oss|overrides)).status_code,400)
        for url in ['http://abc:0','https://id:test@abc','http://host?a=123','file:///abc']:
            self.assertEqual(self.post('save',app='researchnote',mode='hub',token='demo',urls=url).status_code,400)
        with self.assertRaises(ValueError):
            console.validate('researchnote',dict(self.oss,prefix='a/b/'),{'reviewme':dict(self.oss,prefix='a/')})

    @unittest.skipUnless(os.name=='nt','Windows DPAPI')
    def test_encrypted_profiles(self):
        r=self.post('save',app='reviewme',**self.oss)
        self.assertEqual(r.status_code,200,r.text)
        self.assertNotIn('demo-',r.text)
        self.assertNotIn(b'demo-',console.VAULT.read_bytes())
        fields=dict(self.oss,key='',secret='',password='')
        self.assertEqual(self.post('save',app='reviewme',**fields).status_code,200)
        self.assertEqual(console.load()['reviewme']['password'],'demo-pass')
        self.assertEqual(self.post('save',app='reviewme',**dict(fields,bucket='another-bucket')).status_code,400)
        with patch.object(console,'processes',return_value={}):
            status=self.post('status')
        self.assertNotIn('demo-',status.text)
        self.assertEqual(len(status.json()['apps']),6)
        with patch.object(console.subprocess,'run') as clip:
            self.assertTrue(self.post('copy',app='reviewme').json()['ok'])
            self.assertTrue(clip.call_args.kwargs['input'].startswith(b'RN1.'))
        self.assertTrue(self.post('forget',app='reviewme').json()['ok'])
        self.assertEqual(console.load(),{})
        console.VAULT.write_bytes(b'broken')
        self.assertEqual(self.post('save',app='reviewme',**self.oss).status_code,400)
        self.assertEqual(console.VAULT.read_bytes(),b'broken')
