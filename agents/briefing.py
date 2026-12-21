"""Brifinq agent: a 4-5 line briefing for the INCOMING shift from all open items + Analitik findings."""
import datetime
import json
import re

import llm

SYSTEM_PROMPT = """You are the Brifinq agent of a factory shift handover system in Azerbaijan. Write a briefing for the INCOMING shift supervisor, in Azerbaijani, 4-5 lines, each line starting with "• ".
Order: (1) the most dangerous items first: safe_to_run "no" or "unknown" on critical items BEFORE "limited" ones (give the limit), (2) the longest open items (use "days_open"), (3) what to check first at the start of the shift.
Cite the item ids in parentheses on every line, e.g. "(ITM-0003)". Use ONLY the given data; never invent facts, numbers or names. Refer to equipment by the given name. Plain text, no headings. If an item has "overdue": true, say "⏰ müddəti keçib" with its deadline.
Never write field names or raw values (safe_to_run, days_open, "limited", "unknown"); say it in plain Azerbaijani: "məhdud rejimdə işləyir", "işlətmək təhlükəsiz olub-olmadığı məlum deyil", "dayandırılıb", "N gündür açıqdır" (if days_open is 0 or missing, say "bu növbədə yaranıb" instead)."""


def overdue(item: dict, now: datetime.datetime | None = None) -> bool:
    """Deadline passed? Computed in CODE from the shift date and the deadline as said
    ("bu gün", "sabah", "sabah səhər", "dd.mm.yyyy"); anything else = not judged."""
    now = now or datetime.datetime.now()
    dl = str(item.get("deadline", "")).lower()
    try:
        base = datetime.datetime.strptime(item.get("shift_date", ""), "%d.%m.%Y")
    except (TypeError, ValueError):
        return False
    m = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", dl)
    if m:
        try:
            due = datetime.datetime(int(m[3]), int(m[2]), int(m[1]), 23, 59)
        except ValueError:
            return False
    elif "sabah" in dl:
        due = base + datetime.timedelta(days=1, hours=9 if "səhər" in dl else 23, minutes=0 if "səhər" in dl else 59)
    elif "bu gün" in dl or "bugün" in dl or "növbə sonu" in dl:
        due = base + datetime.timedelta(hours=23, minutes=59)
    else:
        return False
    return now > due


def brief(open_items: list, findings: list, equipment: list) -> dict:
    """Return {"text", "ok"}. Never raises."""
    if not open_items:
        return {"text": "• Açıq məsələ yoxdur.", "ok": True}
    names = {e["id"]: e["name"] for e in equipment}
    payload = {
        "open_items": [{"id": it["id"], "equipment": names.get(it.get("equipment_id"), it.get("equipment_mention", "")),
                        "problem": it.get("problem"), "status": it.get("status"), "priority": it.get("priority"),
                        "safe_to_run": it.get("safe_to_run", "unknown"), "safety_note": it.get("safety_note"),
                        "required_action": it.get("required_action"), "responsible": it.get("responsible"),
                        "deadline": it.get("deadline"), "days_open": it.get("days_open"), "area": it.get("area"), "overdue": overdue(it)}
                       for it in open_items],
        "analyst_findings": findings,
    }
    try:
        text = llm.chat(SYSTEM_PROMPT, json.dumps(payload, ensure_ascii=False), temperature=0.2, agent="briefing").strip()
    except llm.LLMError:
        return {"text": "", "ok": False}
    lines = [l.strip() for l in text.splitlines() if l.strip()][:6]
    valid = {it["id"] for it in open_items} | {i for f in findings for i in f.get("items", [])}
    cited = set(re.findall(r"ITM-\d{4,}", text))
    # Guardrail: every cited id must exist in the data.
    if cited - valid:
        lines.append(f"(⚠️ Yoxlanmamış istinad: {', '.join(sorted(cited - valid))})")
    late = [f"{it['id']} ({it['deadline']})" for it in open_items if overdue(it)]
    if late:  # deterministic flag from code, whatever the model wrote
        lines.append(f"• ⏰ Müddəti keçib: {', '.join(late)}")
    return {"text": "\n".join(lines), "ok": True, "overdue": late}
