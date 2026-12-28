from pathlib import Path
import base64, json, tempfile, unittest, zlib
from unittest.mock import Mock, patch
from pfinder import pairing, research, models, snapshots, work

class TestResearch(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.hub = Mock(root=self.root)
        for p in (patch.object(work, 'hub', self.hub),
                  patch.object(work, 'info', return_value={'plan':{'goals':[{'id':'g','title':'论文'}]}}),
                  patch.object(research, 'ideas', return_value=[{'id':'note','body':'想法'}]),
                  patch.object(research, 'papers', return_value=[dict(uid='p',doi='10.1234/a+b',title='study')])):
            p.start()
            self.addCleanup(p.stop)
        self.row = dict(title='记录',source='note',state='待验证',next='验证',due='2001-02-03',rev=0,
                        papers=[dict(uid='p',locator='Fig. 1')]*2,goal='g')

    def run_action(self, op, **kw):
        return research.action(op, '', kw)

    def test_history(self):
        row = self.run_action('save',**self.row)
        self.assertFalse(row['fresh'])
        card = row['cards'][0]
        self.assertTrue(card['review'])
        self.assertEqual(len(card['papers']),1)
        self.assertIn('a%2Bb',card['papers'][0]['link'])
        self.assertEqual(card['goalTitle'],'论文')
        with self.assertRaises(ValueError):
            self.run_action('save',**self.row)
        self.run_action('phase',phase='博后',goal='课题',rev=1)
        self.row.update(id=card['id'],update='有新证据',state='完成',rev=2)
        with patch.object(research, 'papers', return_value=[]):
            after = self.run_action('save', **self.row)
        self.assertFalse(after['cards'][0]['review'])
        history = self.run_action('history',id=card['id'])['items']
        self.assertEqual([r['phase'] for r in history],['博士','博后'])
        self.assertEqual(history[1]['papers'][0]['locator'],'Fig. 1')
        output = Path(self.run_action('export')['path'])
        self.assertIn('有新证据',output.read_text('utf8'))
        self.assertTrue(snapshots.allowed('LinkHub','research/科研档案.md'))
        self.assertFalse(snapshots.allowed('LinkHub','备份/other.lhb'))
        for _ in range(2):
            self.run_action('task',id=card['id'])
        a,b = self.hub.deliver.call_args_list
        self.assertEqual(a.args[2], b.args[2])
        self.assertEqual(a.args[6]['goal'],'g')

    def test_bad_record(self):
        for change in [dict(source='missing'),dict(due='bad'),dict(next=''),dict(state='??')]:
            with self.assertRaises(ValueError):
                self.run_action('save',**{**self.row,**change})
        self.assertEqual(self.run_action('status')['rev'],0)
        with self.assertRaises(ValueError):
            models.file('../bad')

    def test_pairing(self):
        addr='192.168.1.22'
        with patch.object(pairing,'addresses',return_value=[addr]),patch.object(pairing,'source',return_value=(8764,'sample',{})):
            for app,prefix in [('researchnote','RN1.'),('hydrospeak','HS1.')]:
                with self.assertRaises(ValueError):
                    pairing.action('code',app,dict(address=addr))
                with self.assertRaises(ValueError):
                    pairing.encode(app,'8.8.8.8')
                code=pairing.encode(app,addr)
                self.assertTrue(code.startswith(prefix))
                doc=json.loads(zlib.decompress(base64.urlsafe_b64decode(code[4:]+'===')))
                self.assertEqual(doc['a']['target'],app)
                self.assertEqual(doc['t'],'sample')
                self.assertEqual((doc.get('u') or doc['h'])[0],'http://192.168.1.22:8764')
                r=pairing.action('code',app,dict(address=addr,confirm=app))
                self.assertTrue(base64.b64decode(r['image'].split(',')[-1]).startswith(b'\x89PNG'))
