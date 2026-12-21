"""Writer agent: document layout rendered by CODE from JSON; the LLM writes only the summary."""
import json
import re
import unicodedata

import llm
from agents.checker import find_gaps
from labels import PRIORITY_LABELS, SAFE_LABELS, STATUS_LABELS

SYSTEM_PROMPT = """You are the Writer agent. Given the extracted items of a shift, write a 2-3 sentence summary in Azerbaijani for the incoming shift supervisor. Start with the most critical item of THIS shift (from "items"), then mention critical items from "still_open_from_previous_shifts". Use only the given data. Plain text. Keep it to at most 60 words in 2-3 sentences; mention only the most important items. For critical items, always include the safety limit if given. Refer to equipment ONLY by the given official "equipment" name (e.g. "Soyuducu su nasosu P-3"), never by ids or the worker's wording. Use correct technical terms (podşipnik, şlanq, xomut, salnik, klapan, mufta)."""

PRIO_RANK = {"critical": 0, "high": 1, "normal": 2, "unknown": 3}
GAP_TEXT = {
    "equipment_id": "hansı avadanlıq olduğu bəlli deyil",
    "required_action": "nə dəyişilməli/edilməli olduğu bəlli deyil",
    "responsible": "məsul şəxs göstərilməyib",
    "deadline": "müddət göstərilməyib",
    "safety_note": "işlətməyin təhlükəsiz olub-olmadığı bəlli deyil",
    "status": "həll olunub-olunmadığı bəlli deyil",
    "confirm": "məlumat təsdiqlənməyib",
    "action_taken": "hansı müvəqqəti tədbir görüldüyü bəlli deyil",
}
UNKNOWN = "❓ göstərilməyib"


def _v(value: str) -> str:
    return UNKNOWN if value in ("unknown", "", None) else ("yoxdur" if value == "none" else value)


def _eq_name(item: dict, equipment: list) -> str:
    for e in equipment:
        if e["id"] == item.get("equipment_id"):
            return f"{e['name']} ({e['id']})"
    return f"{item.get('equipment_mention') or 'Naməlum avadanlıq'} (avadanlıq dəqiqləşdirilməyib)"


def section_of(item: dict) -> str:
    if item["status"] == "fixed":
        return "done"
    if item["priority"] in ("critical", "high"):
        return "urgent"
    if item["status"] == "unknown" or item["equipment_id"] == "unknown" or item["priority"] == "unknown":
        return "unclear"
    return "other"


AUDIT_FLAG = " :orange[⚠️ Auditor: qeyddə təsdiqlənmir]"


def render_item(item: dict, equipment: list, red: bool = False, old: dict | None = None, flags: set | None = None) -> str:
    """old: id -> open item from previous shifts (to show what a fix closed).
    flags: fields the Auditor marked UNSUPPORTED (shown, never removed)."""
    old = old or {}
    flags = flags or set()

    def fl(*fields):
        return AUDIT_FLAG if any(f in flags for f in fields) else ""

    prev = old.get(item.get("related_open_item_id", "none"))
    closes = item["status"] == "fixed" and prev is not None
    title = f"{_eq_name(item, equipment)} — {PRIORITY_LABELS.get(item['priority'])} · {STATUS_LABELS.get(item['status'])}"
    head = f"**:red[🔴 {title}]**" if red and item["priority"] == "critical" else (
        f"**:orange[🟠 {title}]**" if red else f"**{title}**")
    lines = [f"{head}  `{item['id']}`"]
    if fl("equipment_id"):
        lines.append(f"- **Avadanlıq:** {_eq_name(item, equipment)}{fl('equipment_id')}")
    if fl("status"):
        lines.append(f"- **Status:** {STATUS_LABELS.get(item['status'])}{fl('status')}")
    lines += [f"- **Problem:** {_v(prev['problem'] if closes and item['problem'] in ('none', 'unknown') else item['problem'])}{fl('problem')}",
              f"- **Görülən iş:** {_v(item['action_taken'])}{fl('action_taken')}"]
    if item["status"] != "fixed" or item["required_action"] not in ("none", "unknown"):
        lines.append(f"- **Lazım olan iş:** {_v(item['required_action'])} · **Hissə:** {_v(item['part_needed'])}")
    if item["status"] != "fixed":
        lines.append(f"- **Məsul:** {_v(item['responsible'])}{fl('responsible')} · **Müddət:** {_v(item['deadline'])}{fl('deadline')}")
    safe = item.get("safe_to_run", "unknown")
    if item["status"] != "fixed" and (safe != "unknown" or item["safety_note"] not in ("none", "unknown")
                                      or item["priority"] == "critical" or item["status"] == "temporary_fix"):
        note = f" — {item['safety_note']}" if item["safety_note"] not in ("none", "unknown") else ""
        lines.append(f"- **Təhlükəsizlik:** {SAFE_LABELS.get(safe, safe)}{note}{fl('safe_to_run')}")
    if item.get("priority_raised_from"):
        lines.append(f"- ⬆️ Prioritet Sİ analizi ilə qaldırıldı (əvvəl: {PRIORITY_LABELS.get(item['priority_raised_from'])})")
    if item.get("related_open_item_id", "none") != "none":
        if closes:
            when = " ".join(x for x in (prev.get("shift_date", ""), prev.get("shift", "")) if x)
            lines.append(f"- ✅ Əvvəlki növbənin məsələsi bağlandı: `{prev['id']}`" + (f" ({when})" if when else ""))
        else:
            lines.append(f"- 🔁 Əvvəlki növbədəki `{item['related_open_item_id']}` bəndinin davamıdır")
    if item.get("source_quote"):
        lines.append(f"\n  :gray[<small>_«{item['source_quote']}»_</small>]")
    return "\n".join(lines)


def render_carried(item: dict, equipment: list, updated_now: list | None = None) -> str:
    when = " ".join(x for x in (item.get("shift_date", ""), item.get("shift", "")) if x)
    if updated_now:
        note = "Bu növbədə yeniləndi: " + "; ".join(f"`{u['id']}`, {_v(u['problem'])}" for u in updated_now)
    elif item.get("updates"):
        note = "Sonrakı növbədə yeniləndi: " + "; ".join(f"`{u['id']}`, {_v(u['problem'])}" for u in item["updates"])
    else:
        note = "_(Bu növbədə xatırlanmayıb.)_"
    return (f"- **{_eq_name(item, equipment)}** `{item['id']}` ({when}): {_v(item['problem'])} — "
            f"{STATUS_LABELS.get(item['status'])}, {PRIORITY_LABELS.get(item['priority'])}. "
            f"Lazım olan: {_v(item['required_action'])}. Məsul: {_v(item['responsible'])}. Müddət: {_v(item['deadline'])}. "
            + "\n  - " + note)


def _official(item: dict, equipment: list) -> str:
    for e in equipment:
        if e["id"] == item.get("equipment_id"):
            return e["name"]
    return "naməlum avadanlıq"


def summarize(items: list, carried: list, equipment: list) -> str:
    # Only the official equipment name is sent (no worker wording), so the summary can't echo slang/typos.
    payload = {
        "items": [{"equipment": _official(it, equipment),
                   **{k: it[k] for k in ("problem", "action_taken", "status", "required_action", "part_needed",
                                         "priority", "safety_note", "responsible", "deadline")}}
                  for it in sorted(items, key=lambda x: PRIO_RANK.get(x["priority"], 3))],
        "still_open_from_previous_shifts": [{"equipment": _official(it, equipment), **{k: it.get(k) for k in ("problem", "status", "priority")}}
                                            for it in carried],
    }
    text = llm.chat(SYSTEM_PROMPT, json.dumps(payload, ensure_ascii=False), temperature=0.3, agent="writer").strip()
    return cap_words(text)


def cap_words(text: str, soft: int = 60, hard: int = 80) -> str:
    """Safety net if the model ignores the length limit: keep whole sentences up to ~60 words."""
    if len(text.split()) <= hard:
        return text
    out = []
    for sent in re.split(r"(?<=[.!?])\s+", text):
        if out and len(" ".join(out + [sent]).split()) > soft:
            break
        out.append(sent)
    return " ".join(out)


def fallback_summary(items: list, carried: list) -> str:
    urgent = [it for it in items if section_of(it) == "urgent"]
    done = [it for it in items if it["status"] == "fixed"]
    return (f"Bu növbədə {len(items)} məsələ qeyd olunub: {len(urgent)} təcili, {len(done)} həll olunmuş. "
            f"Əvvəlki növbələrdən {len(carried)} açıq məsələ qalır.")


def filter_carried(items: list, carried: list) -> list:
    """Remove a carried item ONLY if this shift links to it with status "fixed"."""
    from history import same_asset
    from collections import Counter
    counts=Counter(c["id"] for c in carried)
    fixed_now = {c["id"] for c in carried for it in items
                 if counts[c["id"]]==1 and not c.get("ambiguous_id") and same_asset(c,it)
                 and it.get("related_open_item_id")==c["id"] and it.get("safe_to_run")!="no"
                 and it["status"]=="fixed"}
    return [c for c in carried if c["id"] not in fixed_now]


def safe_summary(items: list, carried: list, equipment: list):
    """For parallel runs: returns the summary text, or None if the LLM failed (fallback is used)."""
    try:
        return summarize(items, carried, equipment)
    except llm.LLMError:
        return None


def safety_gates(items: list, carried: list) -> tuple:
    """Banner logic, based ONLY on the structured safe_to_run field (never on safety_note text).
    stop:    explicit no, or unknown on unresolved critical or temporary_fix items -> ⛔ İŞƏ SALMAYIN + mandatory tick
    limited: safe_to_run limited (not fixed) -> ⚠️ Məhdud rejim banner"""
    stop, limited = [], []
    for it in list(items) + list(carried):
        safe = it.get("safe_to_run", "unknown")
        if it.get("status") == "fixed" and safe != "no":
            continue
        if safe == "no" or (safe == "unknown" and (it.get("priority") == "critical" or it.get("status") == "temporary_fix")):
            stop.append(it)
        elif safe == "limited":
            limited.append(it)
    return stop, limited


def _norm(t: str) -> str:
    """Case, whitespace, quotes and punctuation-insensitive form ("İ"/"I" folded too)."""
    t = unicodedata.normalize("NFC", t or "").replace("İ", "i").replace("I", "ı").lower()
    t = unicodedata.normalize("NFC", t)
    return " " + re.sub(r"[^\w]+", " ", t).strip() + " "


def quote_found(quote: str, n_full_text: str) -> bool:
    """A quote counts if EVERY sentence/fragment of it occurs in the full text (original note + all
    "Əlavə məlumat" answers). Fragments may come from different parts of the text."""
    parts = [p for p in re.split(r"[.!?;…\n]+|\s[-–—]\s", quote or "") if _norm(p).strip()]
    return bool(parts) and all(_norm(p) in n_full_text for p in parts)


def readiness(items: list, checklist: list, receipt: dict | None) -> dict:
    """Handover readiness in CODE: required fields known (same rules as the Checker) + critical items confirmed."""
    total = known = 0
    for it in items:
        st = it["status"]
        req = ["equipment_id", "status"]
        if st == "temporary_fix":
            req += ["action_taken", "required_action"]
        if st in ("temporary_fix", "open"):
            req += ["responsible", "deadline"]
        if it["priority"] == "critical" or st == "temporary_fix":
            req.append("safe_to_run")
        for f in req:
            total += 1
            known += it.get(f, "unknown") != "unknown"
    crit = [c["id"] for c in checklist if c["priority"] == "critical" or c.get("mandatory")]
    confirmed = [i for i in crit if receipt and i not in receipt.get("unconfirmed", [])]
    pct = round(100 * (known + len(confirmed)) / (total + len(crit))) if (total + len(crit)) else 100
    return {"pct": pct, "known": known, "total": total, "confirmed": len(confirmed), "critical": len(crit)}


def definition_of_done(items: list, carried: list, summary: str, note: str, audit: dict | None) -> list:
    """Quality checks computed in CODE. Returns [(ok: bool, text)]."""
    checks = []
    crit = [it for it in items if it["priority"] == "critical" and it["status"] != "fixed"]
    missing = [it["id"] for it in crit if it.get("safe_to_run", "unknown") == "unknown"]
    checks.append((not missing, "Hər kritik bəndin təhlükəsizlik statusu var"
                   + (f" (yoxdur: {', '.join(missing)})" if missing else "")))
    n_note = _norm(note)
    no_quote = [it["id"] for it in items if not quote_found(it.get("source_quote", ""), n_note)]
    checks.append((not no_quote, "Hər bəndin işçinin öz sözlərindən sitatı var"
                   + (f" (yoxlanmadı: {', '.join(no_quote)})" if no_quote else "")))
    sources = _norm(note + " " + json.dumps([items, carried], ensure_ascii=False))
    nums = [n for n in re.findall(r"\d+(?:[.,]\d+)?", summary or "") if n not in sources]
    checks.append((not nums, "Xülasədə mənbəsiz rəqəm yoxdur" + (f" (tapıldı: {', '.join(nums)})" if nums else "")))
    if not audit or not audit.get("ok"):
        checks.append((False, "Auditor dəstəklənməyən məlumat tapmayıb (Auditor işləmədi)"))
    else:
        bad = [f"{a['item_id']}·{a['field']}" for a in audit["audits"] if a["verdict"] == "UNSUPPORTED"]
        checks.append((not bad, "Auditor dəstəklənməyən məlumat tapmayıb" + (f" (tapıldı: {', '.join(bad)})" if bad else "")))
    return checks


def write(meta: dict, extraction: dict, carried: list, equipment: list, summary: str | None = None,
          audit: dict | None = None, note: str = "", findings: list | None = None) -> dict:
    """Return {"summary", "markdown", "summary_source"}. carried = open items from previous shifts."""
    items = extraction["items"]
    old = {c["id"]: c for c in carried}  # before filtering: includes items this shift closes
    carried = filter_carried(items, carried)
    updated_now = {}
    for it in items:
        if it["related_open_item_id"] != "none" and it["status"] != "fixed":
            updated_now.setdefault(it["related_open_item_id"], []).append({"id": it["id"], "problem": it["problem"]})
    source = "llm"
    if summary is None:
        summary = safe_summary(items, carried, equipment)
    if summary is None:
        summary, source = fallback_summary(items, carried), "fallback"

    flags = {}
    for a in (audit or {}).get("audits", []):
        if a["verdict"] == "UNSUPPORTED":
            flags.setdefault(a["item_id"], set()).add(a["field"])
    groups = {"urgent": [], "done": [], "unclear": [], "other": []}
    for it in sorted(items, key=lambda x: PRIO_RANK.get(x["priority"], 3)):
        groups[section_of(it)].append(it)

    md = ["# Növbə Təhvil Sənədi", "",
          "| Tarix | Növbə | Sahə | Təhvil verən | Təhvil alan |", "|---|---|---|---|---|",
          f"| {meta.get('date') or '—'} | {meta.get('shift') or '—'} | {meta.get('area') or 'Hamısı'} | {meta.get('handed_over_by') or '—'} | {meta.get('received_by') or '—'} |",
          ""]
    stop, limited = safety_gates(items, carried)
    for it in stop:
        why = (it["safety_note"] if it.get("safe_to_run") == "no" and it.get("safety_note") not in ("none", "unknown")
               else ("işlətmək olmaz" if it.get("safe_to_run") == "no" else "işlətməyin təhlükəsiz olduğu təsdiqlənməyib"))
        md.append(f":red-background[**⛔ İŞƏ SALMAYIN: {_eq_name(it, equipment)}** — {why}]")
        md.append("")
    for it in limited:
        md.append(f":orange-background[**⚠️ Məhdud rejim: {_eq_name(it, equipment)}:** {_v(it.get('safety_note', 'unknown'))}]")
        md.append("")
    md += ["## 📝 Növbənin qısa xülasəsi", summary, ""]

    md.append("## ⚠️ Təcili diqqət tələb edənlər")
    md += [render_item(it, equipment, red=True, old=old, flags=flags.get(it['id'])) + "\n" for it in groups["urgent"]] or ["_Yoxdur._\n"]

    md.append("## 🔗 Sİ analizi: növbələr arası əlaqələr")
    for f in findings or []:
        ids = ", ".join(f"`{i}`" for i in f["items"])
        up = f" · ⬆️ prioritet qaldırıldı: {', '.join(f['raised'])}" if f.get("raised") else ""
        rec = f" — **Tövsiyə:** {f['recommendation']}" if f.get("recommendation") else ""
        md.append(f"- **{f['finding']}** ({ids}){rec}{up}")
    if not findings:
        md.append("_Əvvəlki növbələrlə əlaqə tapılmadı._")
    md.append("")

    md.append("## 🔁 Əvvəlki növbələrdən açıq qalan məsələlər")
    md += [render_carried(c, equipment, updated_now.get(c["id"])) for c in sorted(carried, key=lambda x: PRIO_RANK.get(x.get("priority"), 3))] or ["_Yoxdur._"]
    md.append("")

    md.append("## ✅ Görülmüş işlər")
    md += [render_item(it, equipment, old=old, flags=flags.get(it['id'])) + "\n" for it in groups["done"]] or ["_Yoxdur._\n"]

    md.append("## ❓ Dəqiqləşdirilməmiş məlumatlar")
    md += [render_item(it, equipment, old=old, flags=flags.get(it['id'])) + "\n" for it in groups["unclear"]]
    by_id = {it["id"]: it for it in items}
    gaps = find_gaps(items)
    md += [f"- {_eq_name(by_id[g['item_id']], equipment)}: {GAP_TEXT[g['field']]}" for g in gaps]
    if not groups["unclear"] and not gaps:
        md.append("_Yoxdur._")
    md.append("")

    md.append("## 📌 Digər qeydlər")
    other = [render_item(it, equipment, old=old, flags=flags.get(it['id'])) + "\n" for it in groups["other"]] + [f"- {n}" for n in extraction.get("general_notes", [])]
    md += other or ["_Yoxdur._"]
    md += ["", "---", FOOTER]
    # Items the incoming worker must confirm one by one: urgent current items + critical/high carried ones.
    checklist = [{"id": it["id"], "priority": it["priority"], "label": f"{_eq_name(it, equipment)}: {_v(it['problem'])}"}
                 for it in groups["urgent"]]
    checklist += [{"id": c["id"], "priority": c["priority"], "label": f"🔁 {_eq_name(c, equipment)}: {_v(c['problem'])}"}
                  for c in carried if c.get("priority") in ("critical", "high")]
    # ⛔ items need a mandatory tick; make sure each one is in the checklist.
    stop_ids = {it["id"] for it in stop}
    listed = {c["id"] for c in checklist}
    checklist += [{"id": it["id"], "priority": it.get("priority", "unknown"), "label": f"{_eq_name(it, equipment)}: {_v(it.get('problem', 'unknown'))}"}
                  for it in stop if it["id"] not in listed]
    for c in checklist:
        c["mandatory"] = c["id"] in stop_ids
    dod = definition_of_done(items, carried, summary, note, audit)
    return {"summary": summary, "summary_source": source, "markdown": "\n".join(md), "checklist": checklist, "dod": dod}


FOOTER = "**Təhvil aldım:** ____________  **Tarix/saat:** ____________"


def apply_receipt(markdown: str, receipt: dict, checklist: list) -> str:
    """Replace the blank footer with a green "Təhvil alındı" stamp (+ warning for unconfirmed critical items)."""
    stamp = [f":green-background[**✅ Təhvil alındı: {receipt['name']}, {receipt['time']}**]"]
    if receipt.get("confirmed"):
        stamp.append(f"Təsdiqlənmiş bəndlər: {', '.join(receipt['confirmed'])}")
    by_id = {c["id"]: c for c in checklist}
    crit = [by_id[i] for i in receipt.get("unconfirmed", []) if by_id.get(i, {}).get("priority") == "critical"]
    other = [i for i in receipt.get("unconfirmed", []) if by_id.get(i, {}).get("priority") != "critical"]
    if crit:
        stamp.append(":red[**⚠️ Təsdiqlənməmiş KRİTİK bəndlər:** " + "; ".join(f"{c['label']} ({c['id']})" for c in crit) + "]")
    if other:
        stamp.append(f"Təsdiqlənməmiş bəndlər: {', '.join(other)}")
    return markdown.replace(FOOTER, "\n\n".join(stamp))
