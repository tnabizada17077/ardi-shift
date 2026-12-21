"""Auditor agent (read-only): checks each stated fact of the final items against the worker's own words.

Separate doing from checking: it sees ONLY the note (+ Checker answers) and the final items JSON,
never the Extractor's prompt or reasoning. It never edits anything; it only returns verdicts.
"""
import json

import llm

SYSTEM_PROMPT = """You are the Auditor agent of a factory shift handover system in Azerbaijan. You are read-only: you never change anything.
You receive (1) the worker's ORIGINAL NOTE, including any "Əlavə məlumat" answers to follow-up questions, and (2) the FINAL ITEMS that another agent extracted from it.
For every field listed in "check" of every item, decide whether the note supports the value:
- "VERIFIED": the note clearly states it (a translation, paraphrase or normalised wording of what was said counts as stated; an equipment name counts if the worker's words clearly refer to that equipment).
- "UNCLEAR": the note hints at it but does not clearly state it.
- "UNSUPPORTED": the note does not say it, or says something different (an invented or guessed value).
Rules for specific fields: "status" fixed = the worker said it was fixed/works normally; temporary_fix = a temporary measure was taken; open = still needs work. "safe_to_run" yes/limited/no must come from what the worker said about running/safety.
"evidence": a short exact quote from the note (max 12 words), or "" if there is none.
Output ONLY JSON: {"audits":[{"item_id":"...","field":"...","verdict":"VERIFIED"|"UNCLEAR"|"UNSUPPORTED","evidence":"..."}]}"""

FACT_FIELDS = ["equipment_id", "problem", "action_taken", "status", "safe_to_run", "responsible", "deadline"]
VERDICTS = {"VERIFIED", "UNCLEAR", "UNSUPPORTED"}


def audit(note: str, items: list, equipment: list) -> dict:
    """Return {"audits": [...], "counts": {...}, "ok": bool}. Never raises; on failure ok=False."""
    names = {e["id"]: e["name"] for e in equipment}
    payload, expected = [], set()
    for it in items:
        values = {}
        for f in FACT_FIELDS:
            v = it.get(f, "unknown")
            if v in ("unknown", "", None):
                continue  # nothing claimed, nothing to verify
            values[f] = f"{v} ({names[v]})" if f == "equipment_id" and v in names else v
            expected.add((it["id"], f))
        if values:
            payload.append({"item_id": it["id"], "check": values})
    if not payload:
        return {"audits": [], "counts": {v: 0 for v in VERDICTS}, "ok": True}

    user = "ORIGINAL NOTE:\n" + note.strip() + "\n\nFINAL ITEMS:\n" + json.dumps(payload, ensure_ascii=False)
    try:
        data = llm.parse_json(llm.chat(SYSTEM_PROMPT, user, temperature=0.0, json_mode=True, agent="auditor"))
        audits = []
        for a in data.get("audits", []):
            if not isinstance(a, dict):
                continue
            key, verdict = (a.get("item_id"), a.get("field")), str(a.get("verdict", "")).upper()
            if key in expected and verdict in VERDICTS:
                audits.append({"item_id": key[0], "field": key[1], "verdict": verdict, "evidence": str(a.get("evidence", ""))[:200]})
                expected.discard(key)
    except (llm.LLMError, ValueError, AttributeError, json.JSONDecodeError):
        return {"audits": [], "counts": {v: 0 for v in VERDICTS}, "ok": False}
    # Fields the Auditor skipped count as UNCLEAR (never silently "verified").
    audits += [{"item_id": i, "field": f, "verdict": "UNCLEAR", "evidence": ""} for i, f in sorted(expected)]
    counts = {v: sum(a["verdict"] == v for a in audits) for v in VERDICTS}
    return {"audits": audits, "counts": counts, "ok": True}
