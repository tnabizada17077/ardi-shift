"""Checker agent: code finds gaps per item; the LLM only phrases the questions."""
import json

import llm

MAX_QUESTIONS_PER_ROUND = 3
MAX_ROUNDS = 2

SYSTEM_PROMPT = """You are the Checker agent. You receive missing fields for specific items from a shift note. Write one short, polite, concrete question in Azerbaijani for each, as a shift supervisor would ask a tired worker. Mention the equipment by name. Never ask the worker for an ID or ID number ("ID nömrəsi"). If the equipment itself is unknown (field "equipment_id"), ask which equipment it is by name and add the given examples, e.g. "Hansı avadanlıqdır? (məsələn: Pres 2, Nasos P-3, Kompressor)". Output ONLY JSON: {"questions":[{"item_id":"...","field":"...","question":"..."}]}"""

# What is missing, in plain words for the LLM, plus a fallback question template (Azerbaijani).
GAP_INFO = {
    "equipment_id": ("which equipment this is about (ask by name, never for an ID)",
                     "«{eq}» — hansı avadanlıqdır? (məsələn: " + "{examples}" + ")"),
    "action_taken": ("what temporary measure was taken", "{eq}: hansı müvəqqəti tədbir görülüb?"),
    "required_action": ("what must be replaced or done to fix it permanently", "{eq}: daimi həll üçün nə dəyişilməli və ya nə edilməlidir?"),
    "responsible": ("who is responsible for finishing it", "{eq}: bu işə kim məsuldur?"),
    "deadline": ("by when it must be done", "{eq}: bu iş nə vaxta qədər görülməlidir?"),
    "safety_note": ("whether it is safe to keep running and any limits", "{eq}: avadanlığı işlətmək təhlükəsizdirmi, hansı məhdudiyyətlər var?"),
    "status": ("whether it was fixed or is still open", "{eq}: problem həll olundu, yoxsa hələ açıqdır?"),
    "confirm": ("confirm this item was understood correctly", "{eq}: bu məlumatı düz başa düşdüyümüzü təsdiq edə bilərsiniz?"),
}
EQUIPMENT_EXAMPLES = "Pres 2, Nasos P-3, Kompressor"
FIELD_GROUP = {"equipment_id": 0, "safety_note": 1}  # asked first, in this order; all others = 2
PRIORITY_ORDER = {"critical": 0, "high": 1, "normal": 2, "unknown": 3}


def gap_key(item: dict, field: str) -> str:
    """Stable key across Extractor re-runs (item ids change, equipment stays)."""
    eq = item["equipment_id"] if item["equipment_id"] != "unknown" else item.get("equipment_mention", "").lower()
    return f"{eq}|{field}"


def find_gaps(items: list) -> list:
    """Rules in code. Order: (1) which equipment, (2) safety for critical/temporary_fix items,
    (3) everything else by item priority. Returns [{"item_id", "field", "key"}]."""
    gaps = []
    for it in items:
        st, fields = it["status"], []
        if it["equipment_id"] == "unknown":
            fields.append("equipment_id")
        if st == "temporary_fix" and it["action_taken"] == "unknown":
            fields.append("action_taken")
        if st == "temporary_fix" and "unknown" in (it["part_needed"], it["required_action"]):
            fields.append("required_action")
        if st in ("temporary_fix", "open") and it["responsible"] == "unknown":
            fields.append("responsible")
        if st in ("temporary_fix", "open") and it["deadline"] == "unknown":
            fields.append("deadline")
        if (it["priority"] == "critical" or st == "temporary_fix") and it.get("safe_to_run", "unknown") == "unknown":
            fields.append("safety_note")
        if st == "unknown":
            fields.append("status")
        if it["confidence"] == "low":
            fields.append("confirm")
        for order, f in enumerate(fields):
            gaps.append({"item_id": it["id"], "field": f, "key": gap_key(it, f),
                         "_sort": (FIELD_GROUP.get(f, 2), PRIORITY_ORDER.get(it["priority"], 3), order)})
    gaps.sort(key=lambda g: g["_sort"])
    for g in gaps:
        del g["_sort"]
    return gaps


def _equipment_name(item: dict, equipment: list) -> str:
    for e in equipment:
        if e["id"] == item["equipment_id"]:
            return e["name"]
    return item.get("equipment_mention") or "Bu bənd"


def phrase_questions(gaps: list, items: list, equipment: list) -> list:
    """LLM phrases one question per gap; any missing/invalid one falls back to a template."""
    by_id = {it["id"]: it for it in items}
    payload = [
        {
            "item_id": g["item_id"],
            "field": g["field"],
            "equipment": _equipment_name(by_id[g["item_id"]], equipment),
            "missing": GAP_INFO[g["field"]][0],
            "item_context": {k: by_id[g["item_id"]][k] for k in ("problem", "action_taken", "status", "source_quote")},
            **({"examples": EQUIPMENT_EXAMPLES} if g["field"] == "equipment_id" else {}),
        }
        for g in gaps
    ]
    phrased = {}
    try:
        data = llm.parse_json(llm.chat(SYSTEM_PROMPT, json.dumps(payload, ensure_ascii=False), temperature=0.0, json_mode=True, agent="checker"))
        for q in data.get("questions", []):
            if isinstance(q, dict) and str(q.get("question", "")).strip():
                phrased[(q.get("item_id"), q.get("field"))] = str(q["question"]).strip()
    except (ValueError, AttributeError, json.JSONDecodeError):
        pass  # fall back to templates below
    except llm.LLMError:
        pass
    questions = []
    for g in gaps:
        text = phrased.get((g["item_id"], g["field"]))
        # Guard: never ask for an ID; an unknown-equipment question must give name examples.
        if text and ("id" in text.lower().replace("ı", "i").split() or " id" in text.lower() or "nömrə" in text.lower()
                     or (g["field"] == "equipment_id" and "məsələn" not in text.lower())):
            text = None
        if not text:
            text = GAP_INFO[g["field"]][1].format(eq=_equipment_name(by_id[g["item_id"]], equipment), examples=EQUIPMENT_EXAMPLES)
        questions.append({**g, "question": text})
    return questions


def check(items: list, equipment: list, asked_keys: set) -> dict:
    """Return {"gaps": all open gaps, "questions": up to 3 new ones (not asked before)}.
    Safety questions are never cut by the limit: they always land in the current round."""
    gaps = find_gaps(items)
    fresh = [g for g in gaps if g["key"] not in asked_keys]
    safety = [g for g in fresh if g["field"] == "safety_note"]
    new = fresh[:MAX_QUESTIONS_PER_ROUND]
    new += [g for g in safety if g not in new]
    return {"gaps": gaps, "questions": phrase_questions(new, items, equipment) if new else []}
