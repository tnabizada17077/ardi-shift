"""CSV (UTF-8 BOM, opens correctly in Excel) and JSON export of a handover."""
import csv
import io
import json

from labels import PRIORITY_LABELS, SAFE_LABELS, STATUS_LABELS


def _az(v: str) -> str:
    return {"unknown": "Məlum deyil", "none": "Yoxdur"}.get(v, v)


def _eq_name(eq_id: str, equipment: list) -> str:
    return next((e["name"] for e in equipment if e["id"] == eq_id), "Məlum deyil")


def to_csv(meta: dict, extraction: dict, equipment: list) -> bytes:
    cols = ["Tarix", "Növbə", "Təhvil verən", "Təhvil alan", "ID", "Avadanlıq ID", "Avadanlıq", "Deyilən ad",
            "Problem", "Görülən iş", "Status", "Prioritet", "İşləmə icazəsi", "Təhlükəsizlik qeydi", "Lazım olan iş",
            "Hissə", "Məsul", "Müddət", "Əvvəlki bənd", "Mənbə (sitat)", "Etibar"]
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")  # ";" = Excel default for az/ru/tr locales
    w.writerow(cols)
    for it in extraction["items"]:
        row = [
            meta.get("date", ""), meta.get("shift", ""), meta.get("handed_over_by", ""), meta.get("received_by", ""),
            it["id"], _az(it["equipment_id"]), _eq_name(it["equipment_id"], equipment), it.get("equipment_mention", ""),
            _az(it["problem"]), _az(it["action_taken"]), STATUS_LABELS.get(it["status"], it["status"]),
            PRIORITY_LABELS.get(it["priority"], it["priority"]), SAFE_LABELS.get(it.get("safe_to_run", "unknown"), ""),
            _az(it["safety_note"]), _az(it["required_action"]), _az(it["part_needed"]), _az(it["responsible"]),
            _az(it["deadline"]), _az(it["related_open_item_id"]), it.get("source_quote", ""),
            {"high": "Yüksək", "medium": "Orta", "low": "Aşağı"}.get(it["confidence"], it["confidence"]),
        ]
        w.writerow(["'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")) else v for v in row])
    return buf.getvalue().encode("utf-8-sig")


def to_json(handover_id: str, meta: dict, extraction: dict, carried: list, receipt: dict | None, summary: str) -> bytes:
    """Machine-readable: raw schema values (enums stay in English) for integration with other systems."""
    data = {
        "handover_id": handover_id,
        "shift": meta,
        "summary": summary,
        "items": extraction["items"],
        "general_notes": extraction.get("general_notes", []),
        "carried_over_open_items": [{k: c.get(k) for k in ("id", "equipment_id", "problem", "status", "priority",
                                                          "safe_to_run", "shift_date", "shift", "updates")} for c in carried],
        "receipt": receipt,
    }
    return json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
