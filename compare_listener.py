"""Listener model comparison on identical recordings.

Usage:  python compare_listener.py --live [model1 model2 ...]
Input:  data/test_audio/*.wav (supply approved test recordings manually).
        Optional reference: a .txt file with the same name holding what was actually said.
        With a reference, the script scores equipment names / technical words and word error rate.
"""
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from agents import listener  # noqa: E402

AUDIO_DIR = Path(__file__).parent / "data" / "test_audio"
DEFAULT_MODELS = ["gemini-3.5-flash-lite", "gemini-3.5-transcribe", "gemini-3.5-flash"]
MIME = {"wav": "audio/wav", "webm": "audio/webm", "mp3": "audio/mpeg", "m4a": "audio/mp4", "ogg": "audio/ogg"}


def words(t: str) -> list:
    return re.findall(r"[\wəğıöüşçƏĞİÖÜŞÇ№-]+", t.lower())


def wer(ref: str, hyp: str) -> float:
    r, h = words(ref), words(hyp)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(h)] / max(len(r), 1)


def key_terms() -> list:
    eq = json.load(open(Path(__file__).parent / "data" / "equipment.json", encoding="utf-8"))
    terms = set(listener.GLOSSARY)
    for e in eq:
        terms |= {a.lower() for a in e.get("aliases", []) if re.match(r"^[a-zəğıöüşç0-9 -]+$", a.lower())}
    return sorted(terms, key=len, reverse=True)


def term_hits(ref: str, hyp: str, terms: list) -> tuple:
    """Key terms (glossary + equipment aliases, incl. numbers) said in the reference, and how many the transcript has."""
    r, h = " ".join(words(ref)), " ".join(words(hyp))
    said = [t for t in terms if re.search(rf"\b{re.escape(t)}", r)]
    nums = re.findall(r"\b(?:pres|nasos|konveyer|lent)\w*\s+(\w+)", r)  # equipment numbers as spoken
    said += [f"#{n}" for n in nums if n.isdigit() or any(n.startswith(w) for w in NUM_WORDS)]
    got = [t for t in said if (_num_in(t[1:], h) if t.startswith("#") else re.search(rf"\b{re.escape(t)}", h))]
    return said, got


NUM_WORDS = {"bir": "1", "iki": "2", "üç": "3", "dörd": "4", "beş": "5", "one": "1", "two": "2", "three": "3"}


def _num_in(spoken: str, hyp: str) -> bool:
    """An equipment number counts as correct as a word ("üçdə") or as a digit ("3")."""
    digit = next((d for w, d in NUM_WORDS.items() if spoken.startswith(w)), spoken if spoken.isdigit() else None)
    # exact spoken form ("üçdə"), or the digit ("3", "3-də"); "üçün" does NOT count (that was a real error)
    return bool(re.search(rf"\b{re.escape(spoken)}\b", hyp) or (digit and re.search(rf"\b{digit}\b", hyp)))


def main():
    if "--live" not in sys.argv:
        raise SystemExit("Pass --live to send test recordings to Gemini. Charges may apply.")
    models = [a for a in sys.argv[1:] if a!="--live"] or DEFAULT_MODELS
    files = sorted(p for p in AUDIO_DIR.glob("*") if p.suffix.lstrip(".") in MIME)
    if not files:
        print(f"No recordings in {AUDIO_DIR}. Supply approved recordings manually.")
        return
    terms = key_terms()
    totals = {m: {"t": 0.0, "n": 0, "said": 0, "got": 0, "wer": [], "err": 0} for m in models}
    for f in files:
        ref_path = f.with_suffix(".txt")
        ref = ref_path.read_text(encoding="utf-8").strip() if ref_path.exists() else None
        print(f"\n=== {f.name}" + (f"\n  REFERENCE: {ref}" if ref else "  (no reference .txt)"))
        audio = f.read_bytes()
        for m in models:
            t = time.time()
            try:
                text = listener.transcribe(audio, MIME[f.suffix.lstrip('.')], model=m)
            except Exception as e:  # noqa: BLE001
                totals[m]["err"] += 1
                print(f"  [{m}] ERROR {str(e)[:120]}")
                continue
            dt = time.time() - t
            totals[m]["t"] += dt; totals[m]["n"] += 1
            line = f"  [{m}] {dt:.1f}s: {text}"
            if ref:
                said, got = term_hits(ref, text, terms)
                missed = [x for x in said if x not in got]
                w = wer(ref, text)
                totals[m]["said"] += len(said); totals[m]["got"] += len(got); totals[m]["wer"].append(w)
                line += f"\n      terms {len(got)}/{len(said)}" + (f" (missed: {', '.join(missed)})" if missed else "") + f" | WER {w:.0%}"
            print(line)
    print("\n=== SUMMARY")
    for m, s in totals.items():
        avg = s["t"] / s["n"] if s["n"] else 0
        acc = f"terms {s['got']}/{s['said']}" if s["said"] else "terms n/a (no references)"
        w = f"avg WER {sum(s['wer']) / len(s['wer']):.0%}" if s["wer"] else ""
        print(f"  {m}: avg {avg:.1f}s/transcription | {acc} {w} | errors {s['err']}")


if __name__ == "__main__":
    main()
