"""Analitik agent: links the current shift's items with open and recent items from history.

Finds links (same equipment, possibly related problems), recurring issues (same equipment in 2+ shifts)
and issues open for long. Must cite item ids; no facts beyond the data. Code (not the LLM) applies
raise_priority, at most one level up, only on current, not-fixed items.
"""
import json

import llm

SYSTEM_PROMPT = """You are the Analitik agent of a factory shift handover system in Azerbaijan. You receive CURRENT ITEMS (this shift) and HISTORY ITEMS (open items and items of recent previous shifts; "days_open" = days since that shift).
Find, using ONLY this data:
1) links: a current item and a history item on the same equipment whose problems may be related (e.g. a pump that stopped twice yesterday and a bearing noise today);
2) recurring issues: the same equipment with problems in 2 or more shifts;
3) long-open issues: history items still open for 2 or more days, or open critical items.
Rules: cite the item ids for every finding; never invent causes, numbers or facts that are not in the data (say "ola bilər əlaqəli" for possible links); short, clear Azerbaijani.
"raise_priority": true only if the history makes a CURRENT item more risky than its current priority suggests (e.g. a recurring fault on the same equipment).
At most 4 findings. If there is nothing, return an empty list.
Output ONLY JSON: {"findings":[{"items":["ITM-...","ITM-..."],"finding":"<short Azerbaijani>","recommendation":"<short Azerbaijani>","raise_priority":true|false}]}"""

KEEP = ("id", "equipment_id", "problem", "action_taken", "status", "priority", "safe_to_run", "related_open_item_id")
UP = {"normal": "high", "high": "critical"}


def analyze(items: list, history_items: list) -> dict:
    """Return {"findings": [...], "raised": {item_id: old_priority}, "ok": bool}. Mutates priorities of
    current items (one level up) when a valid finding asks for it. Never raises."""
    if not items or not history_items:
        return {"findings": [], "raised": {}, "ok": True}
    current_ids = {it["id"] for it in items}
    known = current_ids | {h["id"] for h in history_items}
    payload = {
        "CURRENT ITEMS": [{k: it.get(k) for k in KEEP} for it in items],
        "HISTORY ITEMS": [{**{k: h.get(k) for k in KEEP}, "shift": f"{h.get('shift_date', '')} {h.get('shift', '')}",
                           "days_open": h.get("days_open")} for h in history_items],
    }
    try:
        data = llm.parse_json(llm.chat(SYSTEM_PROMPT, json.dumps(payload, ensure_ascii=False), temperature=0.0,
                                       json_mode=True, agent="analyst"))
        raw = data.get("findings", []) if isinstance(data, dict) else []
    except (llm.LLMError, ValueError, AttributeError, json.JSONDecodeError):
        return {"findings": [], "raised": {}, "ok": False}

    findings, raised = [], {}
    by_id = {it["id"]: it for it in items}
    for f in raw[:4]:
        if not isinstance(f, dict):
            continue
        ids = [i for i in f.get("items", []) if i in known]  # cited ids must exist in the data
        text = str(f.get("finding", "")).strip()
        if not ids or not text:
            continue
        rec = str(f.get("recommendation", "")).strip()
        up = []
        if f.get("raise_priority") is True:
            for i in ids:
                it = by_id.get(i)
                if it and it["status"] != "fixed" and it["priority"] in UP and i not in raised:
                    raised[i] = it["priority"]
                    it["priority"] = UP[it["priority"]]
                    it["priority_raised_from"] = raised[i]
                    up.append(i)
        findings.append({"items": ids, "finding": text, "recommendation": rec, "raised": up})
    return {"findings": findings, "raised": raised, "ok": True}
