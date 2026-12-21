"""Offline release tests. Isolate both SQLite files, including WAL sidecars."""
import datetime as dt
import json
import os
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import compare_listener as voice
import export
import history as h
import llm
import monitoring as mon
import operations as ops
import pdf_export
from agents import extractor, writer

META = dict(date="01.02.2026", shift="Gecə", area="A", employee_id="one")


def issue(n, asset="P-3", status="open", link="none", safe="unknown"):
    return dict(id=f"ITM-{n:04d}", equipment_id=asset, status=status,
                problem="Səs", related_open_item_id=link, safe_to_run=safe)


class Storage(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for obj, attr in [(h, "DB_PATH"), (ops, "DB")]:
            change = patch.object(obj, attr, Path(tmp.name)/getattr(obj, attr).name)
            change.start()
            self.addCleanup(change.stop)
        h.load()
        ops.init()

    def test_parallel_publication(self):
        barrier = Barrier(8)
        def send(n):
            items = [issue(0), issue(0)]
            barrier.wait(timeout=10)
            h.allocate(items)
            h.upsert_shift(str(n), META, items, [])
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(send, range(8)))
        self.assertEqual(len({i["id"] for i in h.all_items()}), 16)
        self.assertEqual(h.reserve_numbers(2), 17)

    def test_published_is_immutable(self):
        h.upsert_shift("a", META, [issue(10000)], [])
        self.assertEqual(h.next_item_number(), 10001)
        for key, items in [("a", []), ("b", [issue(10000)]), ("c", [issue(1)]*2)]:
            with self.assertRaises(ValueError):
                h.upsert_shift(key, META, items, [])
        self.assertEqual(len(h.load()), 1)

    def test_closure(self):
        h.upsert_shift("a", META, [issue(1)], [])
        def close(**kw):
            new = issue(2, status="fixed", link="ITM-0001")
            new.update(kw)
            return new
        for meta, item in [(META, close(equipment_id="P-30")), (META, close(safe_to_run="no")),
                           (dict(META, area="B"), close()), (dict(META, shift="Gündüz"), close()),
                           (dict(META, date="bad"), close()), (META, close(related_open_item_id="ITM-0002"))]:
            with self.assertRaises(ValueError):
                h.upsert_shift("b", meta, [item], [])
            self.assertEqual(len(h.open_items(None)), 1)
        self.assertTrue(writer.filter_carried([close(equipment_id="P-30")], [issue(1)]))
        h.upsert_shift("b", META, [close()], [])
        self.assertEqual(h.all_items()[0]["closed_by"], "ITM-0002")
        self.assertFalse(h.open_items(None))
        with self.assertRaises(ValueError):
            h.upsert_shift("c", META, [close(id="ITM-0003")], [])

    def test_legacy_ambiguity(self):
        rows = h.normalize([dict(META, items=[issue(1)]), dict(META, items=[issue(1)]),
                            dict(META, items=[issue(2, status="fixed", link="ITM-0001")])])
        self.assertTrue(rows[0]["items"][0]["ambiguous_id"])
        self.assertEqual(rows[-1]["items"][0]["related_open_item_id"], "none")

    def test_private_scope(self):
        h.upsert_shift("a", META, [issue(1)], [])
        h.upsert_shift("b", dict(META, area="B"), [issue(2)], [])
        for view in [h.for_qa("A"), h.all_items("A"), h.open_items(None, "A"),
                     h.recent_and_open_items(None, area="A")]:
            self.assertNotIn("ITM-0002", str(view))
            self.assertIn("ITM-0001", str(view))

    def test_receipt_race(self):
        h.upsert_shift("a", dict(META, recipient_id="two", checklist=[dict(id="x", mandatory=True)]), [], [])
        p = dict(code="two", role="Usta", name="N", area="A")
        for bad in [dict(p, code="one"), dict(p, area="B"), dict(p, code="three")]:
            self.assertFalse(h.accept_assigned("a", bad, ["x"]))
        self.assertFalse(h.accept_assigned("a", p, []))
        with ThreadPoolExecutor(6) as pool:
            self.assertEqual(sum(pool.map(lambda _: h.accept_assigned("a", p, ["x"]), range(6))), 1)

    def test_draft_reconnect(self):
        key = ("one","2026-02-01","Gecə","A")
        h.save_draft(*key, "a", {"text":"Səs"})
        for i in range(4):
            other = list(key)
            other[i] = "different"
            self.assertFalse(h.drafts(*other))
        self.assertEqual(h.drafts(*key)[0][1]["text"], "Səs")
        h.upsert_shift("a", META, [], [])
        h.save_draft(*key, "a", {"text":"late"})
        self.assertFalse(h.drafts(*key))

    def test_midnight(self):
        p = dict(code="one", shift="İstirahət")
        with ops.db() as c:
            ops.put(c,"roster","2026-12-31/one",dict(shift="Gecə"),True)
        self.assertEqual(ops.work_shift(p, dt.datetime(2027,1,1,7,59)), (dt.date(2026,12,31),"Gecə"))
        self.assertEqual(ops.work_shift(p, dt.datetime(2027,1,1,8))[1], "İstirahət")

    def test_account_revocation(self):
        with patch.object(ops.st, "session_state", {}):
            self.assertTrue(ops.login("admin","test-only-local",True))
            self.assertFalse(ops.login("admin","second-admin",True))
            with ops.db() as c:
                ops.credential(c,"admin","changed-password")
            self.assertIsNone(ops.role())

    def test_failed_demo_is_atomic(self):
        h.upsert_shift("a", META, [issue(1)], [])
        path = h.DB_PATH.with_suffix(".json")
        path.write_text('{"shifts":[{}]}')
        with self.assertRaises(KeyError):
            h.load_demo(path, replace=True)
        self.assertEqual(h.load()[0]["handover_id"], "a")


class Evaluation(unittest.TestCase):
    def test_extended(self):
        batch = mon.cases(True)
        self.assertEqual(len(batch), 52)
        for key in ("note","id"):
            self.assertEqual(len({r[key] for r in batch}), 52)
        self.assertNotEqual(mon.suite_id(batch), mon.suite_id(mon.cases()))
        eq = {x["id"] for x in json.loads((ROOT/"data/equipment.json").read_text(encoding="utf8"))}
        for row in batch:
            for item in row["expected"]:
                self.assertIn(item["equipment_id"], eq | {"unknown"})
                self.assertIn(item["status"], {"temporary_fix","unknown","open","fixed"})
                self.assertIn(item["safe_to_run"], {"unknown","yes","limited","no"})

    def test_voice_metrics(self):
        self.assertEqual(voice.wer("pres iki", "pres 2"), .5)
        self.assertEqual(voice.wer("A B C", "a b c"), 0)
        said, got = voice.term_hits("nasos üçdə", "nasos 3-də", ["nasos"])
        self.assertEqual(said, got)
        self.assertFalse(voice._num_in("üçdə","üçün"))

    def test_provider_failures(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(llm.LLMError):
            llm._api_key()
        with patch("llm._next_models", return_value=[]), patch("llm._chat_once", side_effect=llm.LLMError("timeout")) as call:
            with self.assertRaises(llm.LLMError):
                llm.chat("system", "text")
            self.assertEqual(call.call_count, 2)
        with patch("llm.chat", return_value="invalid") as call:
            with self.assertRaises(extractor.ExtractionError):
                extractor.extract("note", [])
            self.assertEqual(call.call_count, 2)

    def test_exports(self):
        item = json.loads((ROOT/"tests/eval_results.json").read_text(encoding="utf8"))["results"][0]["predicted"][0]
        ext = dict(items=[dict(item, problem="=2+2")])
        csv = export.to_csv(META, ext, [])
        self.assertTrue(csv.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"'=2+2", csv)
        self.assertEqual(json.loads(export.to_json("a", META, ext, [], None, "Ə"))["summary"], "Ə")
        self.assertTrue(pdf_export.to_pdf("# Növbə\nƏli · Şüşə").startswith(b"%PDF"))

    def test_offline_recovery(self):
        import benchmark
        with patch("llm.chat", side_effect=AssertionError):
            report = benchmark.replay()
        self.assertEqual(report["archive"],report["restored"])
        self.assertEqual(report["injected_error"]["safe_to_run uyğunluğu"],92.86)

    def test_live_limits_with_stubs(self):
        import benchmark
        with patch.dict(os.environ,GEMINI_API_KEY="unused"), patch.object(llm,"PROVIDER","gemini"), \
                patch("llm._chat_once",return_value='{"items":[]}') as call, patch("time.sleep"):
            out = benchmark.compare(["one","two"])
        self.assertEqual(call.call_count,24)
        self.assertEqual(out["two"]["routes"],["gemini / two"])
        with patch.dict(os.environ,GEMINI_API_KEY="unused"), patch.object(llm,"PROVIDER","gemini"), \
                patch("llm._chat_once",return_value='bad') as call:
            result = benchmark.compare(["one","two"])
        self.assertEqual(call.call_count,2)
        self.assertNotIn("scores",result["one"])

    def test_pilot(self):
        import pilot
        a=dict(pair="1",mode="manual",total_s=80,review_s=20,required=4,omitted=1,traceable=0,claims=0,rating=4,cost_usd=0)
        b=dict(a,mode="assisted",total_s=70)
        with self.assertRaises(ValueError):
            pilot.summarize([b])
        result=pilot.summarize([a,b])
        self.assertEqual(result["median_seconds_saved"],10)
        self.assertIsNone(result["manual"]["traceability_pct"])
        self.assertEqual(result["assisted"]["omission_pct"],25)

