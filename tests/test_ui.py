"""Exercise the Streamlit UI against temporary local stores with no provider calls."""
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import history
import operations as ops
import llm


class Interface(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for change in (patch.object(history,"DB_PATH",Path(tmp.name)/"history.db"),
                       patch.object(ops,"DB",Path(tmp.name)/"operations.db"),
                       patch.dict(os.environ,{},clear=False),
                       patch("llm.chat",side_effect=llm.LLMError("offline"))):
            change.start()
            self.addCleanup(change.stop)
        ops.init()
        self.people = ["Usta","Mühəndis","Nəzarətçi","Admin","İstirahət"]
        with ops.db() as c:
            for role in self.people:
                off = role=="İstirahət"
                ops.put(c,"person",role,dict(name=role+" demo",role="Usta" if off else role,
                        area="Elektrik",shift="İstirahət" if off else "Gündüz"),True)
                ops.credential(c,role,"local-only-test")

    def login(self, role):
        app = AppTest.from_file(str(ROOT/"app.py"),default_timeout=30)
        app.query_params["view"]="monitor"
        app.run()
        self.assertFalse(app.tabs)
        app.text_input[0].set_value(role)
        app.text_input[1].set_value("local-only-test")
        app.button[0].click().run()
        self.assertFalse(app.exception)
        return app

    def button(self,app,label):
        next(b for b in app.button if label in b.label).click().run()
        self.assertFalse(app.exception)

    def test_role_navigation(self):
        for role in self.people:
            with self.subTest(role=role):
                app = self.login(role)
                tabs = [tab.label for tab in app.tabs]
                self.assertIn("Növbə brifinqi",tabs)
                self.assertEqual("Sİ monitorinqi" in tabs,role=="Admin")
                self.assertEqual("Admin" in tabs,role=="Admin")
                self.assertEqual("Nəzarətçi paneli" in tabs,role in ("Nəzarətçi","Admin"))
                self.assertEqual("Tarixçə" in tabs,role in ("Mühəndis","Nəzarətçi","Admin"))
                self.assertEqual("Növbə təhvili" in tabs,role in ("Usta","Mühəndis","Admin"))
                self.button(app,"Çıxış")
                self.assertFalse(app.tabs)

    def test_recover_and_publish(self):
        app = self.login("Mühəndis")
        fixture = json.loads((ROOT/"tests/eval_results.json").read_text(encoding="utf8"))["results"][5]
        app.text_area(key="user_input").set_value(fixture["note"])
        self.button(app,"Göndər")
        self.assertFalse(history.load())
        app = self.login("Mühəndis")
        self.button(app,"Mətni bərpa et")
        self.assertEqual(app.text_area(key="user_input").value,fixture["note"])
        def respond(*args,agent=None,**kwargs):
            if agent=="extractor":
                return json.dumps(dict(items=fixture["predicted"]))
            raise llm.LLMError("offline")
        with patch("llm.chat",side_effect=respond):
            self.button(app,"Göndər")
            for _ in range(2):
                if any("Keç" in b.label for b in app.button):
                    self.button(app,"Keç")
        self.assertEqual(len(history.load()),1)
        row = history.load()[0]
        self.assertEqual(row["handed_over_by"],"Mühəndis demo")
        self.assertEqual(row["area"],"Elektrik")
        self.assertEqual(row["shift"],"Gündüz")
        self.assertIn("processing_s",row["quality"])

    def test_closure_requires_confirmation(self):
        fixture = json.loads((ROOT/"tests/eval_results.json").read_text(encoding="utf8"))["results"][7]
        fixed = fixture["predicted"][0]
        original = dict(fixed,id="ITM-0100",status="open",problem="Podşipnik səs salır",
                        action_taken="unknown",related_open_item_id="none")
        history.upsert_shift("earlier",dict(date="01.01.2020",shift="Gecə",area="Elektrik",
            handed_over_by="Demo",received_by="Demo"),[original],[])
        def respond(*args,agent=None,**kwargs):
            if agent=="extractor":
                return json.dumps(dict(items=[fixed]))
            raise llm.LLMError("offline")
        for approved in (False,True):
            app = self.login("Mühəndis")
            app.text_area(key="user_input").set_value(fixture["note"])
            with patch("llm.chat",side_effect=respond):
                self.button(app,"Göndər")
                for _ in range(2):
                    if any("Keç" in b.label for b in app.button):
                        self.button(app,"Keç")
                check = next(c for c in app.checkbox if "ITM-0100" in c.label)
                self.assertFalse(check.value)
                if approved:
                    check.check()
                self.button(app,"Təhvili tamamla")
            self.assertEqual(len(history.load()),2+int(approved))
            self.assertEqual(len(history.open_items(None)),int(not approved))

