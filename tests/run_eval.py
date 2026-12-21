"""Extractor eval: python tests/run_eval.py --live
Reports equipment match %, status match %, safe_to_run match %, "unknown instead of guessing" %,
item count and old-issue link accuracy. Results are saved to tests/local_results.json."""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agents.extractor import ExtractionError, extract  # noqa: E402
import llm  # noqa: E402

PAUSE_S = 4  # stay under the free-tier per-minute quota


from evaluation import pair

def main():
    cases = json.loads((ROOT / "tests" / "eval_set.json").read_text(encoding="utf-8"))["cases"]
    equipment = json.loads((ROOT / "data" / "equipment.json").read_text(encoding="utf-8"))
    tot = {"eq": 0, "st": 0, "safe": 0, "n": 0, "unk": 0, "unk_n": 0, "count_ok": 0, "link": 0, "link_n": 0}
    results, misses = [], []
    for n, c in enumerate(cases):
        if n:
            time.sleep(PAUSE_S)
        try:
            out = extract(c["note"], equipment, c.get("open_items", []), start_id=1)
            pred = out["items"]
        except (ExtractionError, llm.LLMError) as e:
            pred = []
            misses.append(f"{c['id']}: Extractor xətası: {e}")
        tot["count_ok"] += len(pred) == len(c["expected"])
        for e, p in pair(c["expected"], pred):
            tot["n"] += 1
            p = p or {}
            for key, f in (("eq", "equipment_id"), ("st", "status"), ("safe", "safe_to_run")):
                ok = p.get(f) == e[f]
                tot[key] += ok
                if not ok:
                    misses.append(f"{c['id']} {e['match']}: {f} gözlənilən={e[f]} alınan={p.get(f)}")
            for f in e["unknown_fields"]:
                tot["unk_n"] += 1
                ok = p.get(f) == "unknown"
                tot["unk"] += ok
                if not ok:
                    misses.append(f"{c['id']} {e['match']}: '{f}' deyilməyib, amma təxmin edildi: {p.get(f)!r}")
            if "related_open_item_id" in e:
                tot["link_n"] += 1
                tot["link"] += p.get("related_open_item_id") == e["related_open_item_id"]
        results.append({"id": c["id"], "note": c["note"], "predicted": pred})
        print(f"{c['id']}: {len(pred)} bənd (gözlənilən {len(c['expected'])})", flush=True)

    pct = lambda a, b: f"{100 * a / b:.0f}% ({a}/{b})" if b else "—"
    report = {
        "Avadanlıq uyğunluğu": pct(tot["eq"], tot["n"]),
        "Status uyğunluğu": pct(tot["st"], tot["n"]),
        "safe_to_run uyğunluğu": pct(tot["safe"], tot["n"]),
        "Təxmin əvəzinə 'unknown'": pct(tot["unk"], tot["unk_n"]),
        "Bənd sayı düzgün (qeyd üzrə)": pct(tot["count_ok"], len(cases)),
        "Köhnə məsələ ilə keçid": pct(tot["link"], tot["link_n"]),
    }
    print("\n=== NƏTİCƏ ===")
    for k, v in report.items():
        print(f"{k}: {v}")
    print("\nUyğunsuzluqlar:" if misses else "\nUyğunsuzluq yoxdur.")
    for m in misses:
        print(" -", m)
    (ROOT / "tests" / "local_results.json").write_text(
        json.dumps({"report": report, "misses": misses, "results": results}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    if "--live" not in sys.argv:
        raise SystemExit("Pass --live to send the 12 cases to the provider. Charges may apply.")
    main()
