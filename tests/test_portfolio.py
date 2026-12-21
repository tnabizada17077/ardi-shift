"""Offline portfolio checks. No credentials, database changes or paid requests."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import input_signals as signals
import llm
import monitoring
from agents import qa, auditor, writer

EQ=[dict(id="P-3",name="Nasos",aliases=["pompa"])]
def shift(n,asset="P-3"):
    return dict(shift="Gecə",area="A",handed_over_by="PRIVATE",items=[
        dict(id=f"ITM-{n:04d}",equipment_id=asset,problem="səs")])

class Checks(unittest.TestCase):
    def test_live_glossary(self):
        from agents.listener import build_prompt
        prompt=build_prompt([dict(id="NEW-2",name="Yeni",aliases=["new alias"])])
        self.assertIn("new alias",prompt)
        self.assertNotIn("QAY-01",prompt)

    def test_input_drift(self):
        rows=[{"input":signals.features(note,EQ)} for note in ["P-3 səs"]*10+["насос шум"]*10]
        table,alerts,n=signals.input_report(rows,10,5)
        self.assertEqual((n,len(alerts)),(20,2))
        self.assertFalse(signals.input_report(rows[:-1],10,5)[1])
        self.assertNotIn("насос",str(rows))

    def test_id_matching_and_limit(self):
        data,limited=qa.select_context("P-3-də nə olub?",[shift(n) for n in range(32)]+[shift(88,"P-30")],EQ)
        self.assertTrue(limited)
        self.assertEqual(len(data),24)
        self.assertNotIn("PRIVATE",str(data))
        self.assertNotIn("P-30",str(data))
        self.assertEqual(qa.select_context("ITM-0001",[shift(1),shift(2)],EQ)[0][0]["items"][0]["id"],"ITM-0001")

    def test_citations(self):
        with patch("history.for_qa",return_value=[shift(1)]) as source, patch("llm.chat") as call:
            def reply(text):
                return json.dumps(dict(found=True,answer=text,sources=[dict(item_id="ITM-0001")]))
            call.return_value=reply("ITM-0001 / ITM-0099")
            self.assertFalse(qa.answer("P-3",EQ,"A")["found"])
            source.assert_called_once_with("A")
            call.return_value=reply("ITM-0001")
            self.assertTrue(qa.answer("P-3",EQ,"A")["found"])

    def test_audit_context(self):
        with patch("llm.chat",return_value='{"audits":[]}') as call:
            result=auditor.audit("P-3 səs",[dict(id="1",problem="səs",reasoning="PRIVATE")],EQ)
            self.assertNotIn("PRIVATE",call.call_args.args[1])
            self.assertEqual(result["counts"]["UNCLEAR"],1)

    def test_explicit_stop(self):
        for priority in ("normal","high","critical"):
            item=dict(safe_to_run="no",priority=priority,status="open")
            self.assertEqual(writer.safety_gates([item],[])[0],[item])
        self.assertTrue(writer.safety_gates([], [dict(priority="critical",status="open",safe_to_run="unknown")])[0])

    def test_fallback_route(self):
        with patch("llm.model_for",return_value="primary"),patch("llm._next_models",return_value=["backup"]),patch("llm._chat_once",side_effect=[llm.LLMError("429"),"ok"]):
            llm.chat("s","q",agent="extractor")
            self.assertEqual(llm.extractor_route.get(),llm.PROVIDER+" / backup")

    def test_replay_and_degradation(self):
        def load(name):
            return json.loads((ROOT/"tests"/name).read_text(encoding="utf8"))
        cases=load("eval_set.json")["cases"]
        archive=load("eval_results.json")
        by_id={r["id"]:r["predicted"] for r in archive["results"]}
        with patch("time.sleep"),patch("agents.extractor.extract",side_effect=[{"items":by_id[c["id"]]} for c in cases]):
            replay=monitoring.evaluate(cases,EQ,lambda n:None)
        for key,value in replay["scores"].items():
            self.assertEqual(round(value),int(archive["report"][key].split("%")[0]))
        with patch("time.sleep"),patch("agents.extractor.extract",return_value={"items":[]}):
            broken=monitoring.evaluate(cases,EQ,lambda n:None)
        self.assertEqual(max(broken["scores"].values()),0)

if __name__=="__main__":
    unittest.main(verbosity=2)

