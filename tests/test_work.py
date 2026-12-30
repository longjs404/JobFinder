import os
import tempfile
import unittest
from pathlib import Path
from datetime import datetime

tmp = tempfile.TemporaryDirectory()
os.environ.update(PF_DATA_DIR=tmp.name, LINKHUB_DIR=str(Path(tmp.name) / "Hub"), PF_NO_SEED="1")

from fastapi.testclient import TestClient
from pfinder import db, pipeline, scheduler, work
from pfinder.server import app
from linkhub import Hub, read, write

# Keep the disposable server's thread-local handles until all requests finish.
_connections=[]
_open=db._connect
def _track():
    connection=_open()
    _connections.append(connection)
    return connection
db._connect=_track



class TestFinder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()
        cls.client = TestClient(app, base_url="http://127.0.0.1:8766", headers={"X-PF": "1"})

    @classmethod
    def tearDownClass(cls):
        import gc, logging
        cls.client.close()
        db.conn().close()
        db._connect=_open
        for handle in _connections:handle.close()
        _connections.clear()
        logging.shutdown()
        gc.collect()
        tmp.cleanup()

    def test_search(self):
        c = self.client
        self.assertEqual(c.post("/api/mode/other").status_code, 200)
        self.assertFalse(scheduler._due(datetime.now()))
        r = c.post("/api/work/search", json={"keywords":"GIS", "work_type":"part", "remote":True})
        self.assertGreater(r.json()["seeded"]["work"], 0)
        task = db.one("SELECT id FROM tasks WHERE purpose='work_serp'")
        from pfinder.bridge import bridge
        t = bridge().get(task["id"])
        self.assertIn("part-time", t["meta"]["query"])
        self.assertIn("remote", t["meta"]["query"])
        c.post("/api/mode/postdoc")
        page = {"url":t["url"], "html":'<div id="search"><div class="g" data-hveid="1"><a href="https://example.org/gis"><h3>GIS remote part-time</h3></a><div>GIS project</div></div></div>'}
        pipeline._handle(t, page)
        pipeline._handle(t, page)
        self.assertEqual(db.val("SELECT COUNT(*) FROM opportunities WHERE title LIKE 'GIS%'"), 1)
        self.assertEqual(db.val("SELECT COUNT(*) FROM jobs"), 0)
        self.assertEqual(c.get("/api/finder").json()["mode"], "postdoc")
        self.assertEqual(c.post("/api/mode/invalid").status_code, 422)

    def test_inbox(self):
        c = self.client
        item = dict(title="Python consultant", status="interested", url="https://example.org/j",
                    work_type="consult", notes="local only")
        row = c.post("/api/work",json=item).json()
        self.assertEqual(c.post("/api/work",json=dict(item,url=item["url"]+"?utm_source=q")).status_code,409)
        self.assertEqual(c.post("/api/work",json=dict(item,url="file:///test")).status_code,400)
        self.assertEqual(c.post("/api/work",json=dict(item,id=row["id"],status="applied")).status_code,200)
        api = "/api/share/other/" + str(row["id"])
        task = dict(kind="task", target="reviewme", goal="申请", due="2027-04-02", text="prepare")
        hub = Hub("reviewme")
        hub.register("ReviewMe", "2.0.0", ["review_note"])
        self.assertEqual(c.post(api,json=task).status_code,409)
        hub.register("ReviewMe", "2.1.0", ["task"])
        self.assertFalse(c.post(api,json=task).json()["duplicate"])
        self.assertTrue(c.post(api,json=task).json()["duplicate"])
        files = list((hub.root / "inbox/reviewme").glob("*.json"))
        self.assertEqual(len(files),1)
        msg = read(files[0],"linkhub-item")
        self.assertEqual(msg["extra"]["goal"], "申请")
        self.assertNotIn("local only",str(msg))
        self.assertEqual(msg["from"], "jobfinder")
        self.assertEqual(c.post(api,json=dict(task,target="../hack")).status_code,409)
        for dest,kind,text in [("researchnote","action","follow"),("interviewmate","note","brief"),
                               ("hydrospeak","sentence","Read this."),("litdesk","paper","10.1000/example")]:
            Hub(dest).register(dest,"1",[kind])
            self.assertEqual(c.post(api,json=dict(target=dest,kind=kind,text=text)).status_code,200)
            self.assertEqual(len(list((hub.root/"inbox"/dest).glob("*.json"))),1)

    def test_revised_delivery(self):
        c = self.client
        row = c.post("/api/work", json=dict(title="Two dates", url="https://example.org/two", work_type="part", status="new")).json()
        url = "/api/share/other/" + str(row["id"])
        Hub("reviewme").register("ReviewMe", "2.1.1", ["task"])
        task = dict(kind="task", target="reviewme", goal="apply", due="2027-04-01", text="follow")
        for value in [task,dict(task, due="2027-04-02"),dict(task, goal="interview"),dict(task, text="prepare")]:
            self.assertFalse(c.post(url,json=value).json()["duplicate"])
            self.assertTrue(c.post(url,json=value).json()["duplicate"])
        self.assertEqual(c.post("/api/work/search",json=dict(keywords="GIS",work_type=[])).status_code,400)

    def test_goals(self):
        goals = [dict(id=k,title=k,progress=0.3,horizon=k) for k in ["week","year","3y"]]
        dest = work.hub.root/"reviewme/plan.json"
        write(dest,dict(format="reviewme-plan",version=1,goals=goals))
        self.assertEqual(self.client.get("/api/finder").json()["plan"]["goals"],goals)
        write(dest,dict(format="reviewme-plan",version=9,goals=goals))
        self.assertEqual(work.hub.plan()["goals"],[])

    def test_draft_priority(self):
        from unittest.mock import patch
        from pfinder import paths
        with tempfile.TemporaryDirectory() as local, patch.object(paths,"ROOT",Path(local)), patch.object(work,"hub",Hub("jobfinder",Path(local)/"hub")):
            write(Path(local)/"data/plan-draft.json",dict(format="jobfinder-draft",version=1,goals=[{"title":"X","horizon":"year"}]))
            self.assertTrue(work.info()["plan"]["draft"])
            write(work.hub.root/"reviewme/plan.json",dict(format="reviewme-plan",version=1,goals=[]))
            self.assertFalse(work.info()["plan"].get("draft"))
            self.assertEqual(work.info()["plan"]["goals"],[])

    def test_capture(self):
        obj = dict(url="https://example.org/freelance", title="Design", description="Design support")
        self.assertEqual(work.capture(obj)["job_id"],work.capture(obj)["job_id"])
        self.assertEqual(work.import_results([dict(title="Postdoc in GIS",url="https://example.org/p")],"all"),0)
