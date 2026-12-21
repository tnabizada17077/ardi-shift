"""Run an offline replay by default. Live runs require explicit flags."""
import argparse
import copy
import json
import os
from pathlib import Path
from statistics import median
import time
from unittest.mock import patch

import compare_listener as speech
from agents import extractor, listener
import llm
import monitoring as mon

ROOT = Path(__file__).resolve().parent


def replay():
    saved = json.loads((ROOT/"tests/eval_results.json").read_text(encoding="utf8"))
    rows = {r["id"]: r["predicted"] for r in saved["results"]}
    batch = mon.cases()
    result = {}
    for stage in ("archive", "injected_error", "restored"):
        data = copy.deepcopy(rows)
        if stage == "injected_error":
            data["E05"][0]["safe_to_run"] = "unknown"
        predictions = iter(data[c["id"]] for c in batch)
        scores = mon.evaluate(batch, [], lambda _: None, pause=0,
                              predict=lambda *a, **kw: {"items":next(predictions)})
        result[stage] = scores["scores"]
    return result


def compare(models, voice=False):
    if llm.PROVIDER != "gemini" or not os.getenv("GEMINI_API_KEY","").strip():
        raise ValueError("Set LLM_PROVIDER=gemini and GEMINI_API_KEY locally.")
    if len(set(models)) != 2 or len(models) != 2:
        raise ValueError("Choose two distinct Gemini model IDs.")
    eq = json.loads((ROOT/"data/equipment.json").read_text(encoding="utf8"))
    files = [p for p in sorted(speech.AUDIO_DIR.glob("*.wav"))
             if p.with_suffix(".txt").is_file()][:2] if voice else []
    terms = speech.key_terms() if files else []
    report = {}
    for model in models:
        times = []
        def predict(*args, **kwargs):
            start = time.perf_counter()
            out = extractor.extract(*args, **kwargs, retry_invalid=False)
            times.append(time.perf_counter()-start)
            return out
        with patch.object(llm,"model_for",return_value=model), patch.object(llm,"FALLBACK_MODELS",[]), patch.object(llm,"RETRIES_ON_TIMEOUT",0):
            row = report[model] = {"speech":[]}
            try:
                row.update(mon.evaluate(mon.cases(),eq,lambda _: None,predict=predict))
            except (llm.LLMError, extractor.ExtractionError) as err:
                row["incomplete"] = type(err).__name__
            row.update(completed=len(times), median_seconds=round(median(times),3) if times else None)
            for path in files:
                ref = path.with_suffix(".txt").read_text(encoding="utf-8-sig").strip()
                if not ref:
                    continue
                start = time.perf_counter()
                try:
                    text = listener.transcribe(path.read_bytes(), model=model, equipment=eq)
                except llm.LLMError:
                    row["speech"].append({"error":"transcription failed"})
                    continue
                elapsed = time.perf_counter()-start
                said, got = speech.term_hits(ref,text,terms)
                row["speech"].append(dict(seconds=round(elapsed,3),wer=speech.wer(ref,text),
                                          hits=len(got),terms=len(said)))
    return report


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true",help="Send 12 synthetic notes per model to Gemini. Charges may apply.")
    parser.add_argument("--voice",action="store_true",help="Also send up to two labelled WAV files per model.")
    parser.add_argument("--models",nargs=2,default=[llm.AGENT_MODELS["extractor"],llm.AGENT_MODELS["auditor"]])
    args = parser.parse_args()
    if args.voice and not args.live:
        parser.error("--voice requires --live")
    try:
        data = compare(args.models,args.voice) if args.live else replay()
    except ValueError as err:
        parser.error(str(err))
    print(json.dumps(data,ensure_ascii=False,indent=2))

