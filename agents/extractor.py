"""Extractor agent: shift note -> validated structured items (strict JSON)."""
import json

import llm

SYSTEM_PROMPT = """You are the Extractor agent in a factory shift handover system in Azerbaijan. Input: a worker's shift note (informal Azerbaijani, often mixed with Russian, may have typos), the equipment list (id, name, aliases), and open items from previous shifts. Split the note into separate items (one per equipment issue or task) and fill the JSON schema exactly. Rules: 1) Use ONLY information stated in the note; if not stated write "unknown"; never guess. 2) Match equipment by name or alias (Russian, slang, partial); if no confident match, equipment_id="unknown" and keep equipment_mention. 3) If the note refers to a previous open item (same equipment and problem), set related_open_item_id. Link ONLY if it is the same problem (e.g. the same leak again); a different problem on the same equipment (e.g. bearing noise vs. pump stopping) is a new item with related_open_item_id="none". 4) Write values in short, clear Azerbaijani even if the worker used Russian. 5) source_quote copied exactly from the note. 6) Apply the priority rules above. 7) Output ONLY valid JSON.

Priority rules: critical = safety risk, production stopped, or running on a temporary fix with risk of failure; high = temporary_fix or open fault, no immediate danger; normal = routine info, completed work.
Equipment that is RUNNING on a temporary fix for a leak, pressure, overheating, electrical or structural problem = critical. Example: 'Pres 2-də hidravlik axıntı var, müvəqqəti xomut qoyduq, işləyir' -> critical.
"unknown" = not stated; NEVER guess. "none" = explicitly not needed.
problem="none" only for routine info or completed planned work with no fault (e.g. "plan 100% oldu").
Status: equipment that was restarted/reset and is now running normally = "fixed", unless the worker says it may happen again or needs checking (then "open").
action_taken and all other values MUST be in Azerbaijani; translate Russian words (e.g. "перезапуск etdik" -> "yenidən işə salındı"). Only source_quote and equipment_mention keep the original words.
problem, action_taken and required_action must be short, clean record-style Azerbaijani with correct technical terms (e.g. "Hidravlik yağ sızması", "Müvəqqəti xomut qoyulub", "Şlanq dəyişdirilməlidir"), NOT the worker's raw phrasing or typos. Only source_quote keeps the exact words.
Vague actions with no concrete content (e.g. "nəsə etdik", "bir şey etdik", "düzəltdik" with no detail) -> action_taken="unknown"; do not invent what was done.
safety_note="none" only if the worker explicitly said it is safe; otherwise "unknown".
safe_to_run (structured, for code): "yes" = worker explicitly said it is safe to run with no limits; "limited" = it may run only with restrictions (e.g. "yalnız yarım təzyiqdə", "100 dərəcəni keçsə söndürün"); "no" = it must not run / was stopped for safety; "unknown" = not stated. Never guess. Put the details in safety_note.
A machine that "işləyir", "normal işləyir", was fixed or is running on a temporary fix is NOT "yes" and NOT "limited": use "yes" only if the worker says it is safe to run, "limited" only if a concrete restriction is stated; otherwise "unknown".

JSON schema:
{"items":[{
 "equipment_id": "<id from list>"|"unknown",
 "equipment_mention": "<exact words used>",
 "problem": "<short Azerbaijani>"|"none"|"unknown",
 "action_taken": "<short>"|"unknown",
 "status": "fixed"|"temporary_fix"|"open"|"unknown",
 "required_action": "<short>"|"none"|"unknown",
 "part_needed": "<part>"|"none"|"unknown",
 "priority": "critical"|"high"|"normal"|"unknown",
 "safety_note": "<short>"|"none"|"unknown",
 "safe_to_run": "yes"|"limited"|"no"|"unknown",
 "responsible": "<name or role>"|"unknown",
 "deadline": "<as said>"|"unknown",
 "related_open_item_id": "<carried-over item id>"|"none",
 "source_quote": "<exact text from note>",
 "confidence": "high"|"medium"|"low"}],
 "general_notes": ["..."]}"""

FIELDS = [
    "equipment_id", "equipment_mention", "problem", "action_taken", "status",
    "required_action", "part_needed", "priority", "safety_note", "safe_to_run", "responsible",
    "deadline", "related_open_item_id", "source_quote", "confidence",
]
ENUMS = {
    "status": {"fixed", "temporary_fix", "open", "unknown"},
    "priority": {"critical", "high", "normal", "unknown"},
    "confidence": {"high", "medium", "low"},
    "safe_to_run": {"yes", "limited", "no", "unknown"},
}
# Fields where "none" is not allowed (only a value or "unknown").
DEFAULTS = {"related_open_item_id": "none", "confidence": "low", "source_quote": "", "equipment_mention": ""}


class ExtractionError(Exception):
    pass


def build_user_message(note: str, equipment: list, open_items: list) -> str:
    eq = [{"id": e["id"], "name": e["name"], "aliases": e.get("aliases", [])} for e in equipment]
    prev = [
        {k: it.get(k) for k in ("id", "equipment_id", "problem", "status", "required_action")}
        for it in open_items
    ]
    return (
        "EQUIPMENT LIST:\n" + json.dumps(eq, ensure_ascii=False) + "\n\n"
        "OPEN ITEMS FROM PREVIOUS SHIFTS:\n" + json.dumps(prev, ensure_ascii=False) + "\n\n"
        "SHIFT NOTE:\n" + note.strip()
    )


def validate(data, equipment_ids: set, open_ids: set) -> dict:
    """Check structure and normalise values. Raises ValueError on a broken structure."""
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ValueError('Top level must be an object with an "items" array.')
    items = []
    for i, raw in enumerate(data["items"]):
        if not isinstance(raw, dict):
            raise ValueError(f"items[{i}] is not an object.")
        item = {}
        for f in FIELDS:
            v = raw.get(f)
            v = DEFAULTS.get(f, "unknown") if v is None or str(v).strip() == "" else str(v).strip()
            item[f] = v
        for f, allowed in ENUMS.items():
            if item[f].lower() not in allowed:
                item[f] = DEFAULTS.get(f, "unknown")
            else:
                item[f] = item[f].lower()
        if item["equipment_id"] not in equipment_ids:
            item["equipment_id"] = "unknown"
        if item["related_open_item_id"] not in open_ids:
            item["related_open_item_id"] = "none"
        # A fault (open / temporary_fix) must have a problem; "none" only for fixed/routine items.
        if item["status"] in ("open", "temporary_fix") and item["problem"] == "none":
            item["problem"] = "unknown"
        # Code rule: temporary_fix => priority at least high.
        # Open fault (real problem + equipment involved) => at least high; open routine task may stay normal.
        is_open_fault = (
            item["status"] == "open"
            and item["problem"] not in ("none", "unknown")
            and (item["equipment_id"] != "unknown" or item["equipment_mention"] not in ("", "unknown", "none"))
        )
        if (item["status"] == "temporary_fix" or is_open_fault) and item["priority"] not in ("critical", "high"):
            item["priority"] = "high"
        items.append(item)
    notes = data.get("general_notes") or []
    if not isinstance(notes, list):
        notes = [str(notes)]
    return {"items": items, "general_notes": [str(n) for n in notes if str(n).strip()]}


def extract(note: str, equipment: list, open_items: list | None = None, start_id: int = 1, *, retry_invalid=True) -> dict:
    """Run the Extractor. Returns {"items": [...with "id"...], "general_notes": [...]}."""
    open_items = open_items or []
    equipment_ids = {e["id"] for e in equipment}
    open_items = [it for it in open_items if not it.get("ambiguous_id")]
    open_ids = {it["id"] for it in open_items if "id" in it}
    user_msg = build_user_message(note, equipment, open_items)

    raw = llm.chat(SYSTEM_PROMPT, user_msg, temperature=0.0, json_mode=True, agent="extractor")
    try:
        result = validate(llm.parse_json(raw), equipment_ids, open_ids)
    except (ValueError, json.JSONDecodeError) as e:
        if not retry_invalid:
            raise ExtractionError("Invalid response") from e
        # Retry once, telling the model what was wrong.
        retry_msg = (
            user_msg + "\n\nYour previous answer was invalid: " + str(e)
            + "\nPrevious answer:\n" + raw[:3000] + "\n\nReturn ONLY valid JSON matching the schema."
        )
        raw = llm.chat(SYSTEM_PROMPT, retry_msg, temperature=0.0, json_mode=True, agent="extractor")
        try:
            result = validate(llm.parse_json(raw), equipment_ids, open_ids)
        except (ValueError, json.JSONDecodeError) as e2:
            raise ExtractionError(f"Extractor etibarlı JSON qaytarmadı: {e2}") from e2

    from history import same_asset
    by_id = {it["id"]:it for it in open_items}
    for n, item in enumerate(result["items"], start=start_id):
        target=by_id.get(item.get("related_open_item_id"))
        if target and not same_asset(target,item):
            item["related_open_item_id"]="none"
        item["id"] = f"ITM-{n:04d}"
    # Put id first for readability.
    result["items"] = [{"id": it["id"], **{k: v for k, v in it.items() if k != "id"}} for it in result["items"]]
    return result
