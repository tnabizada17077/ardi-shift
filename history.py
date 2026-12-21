"""Shift history in SQLite (data/history.db): every item with id and status, grouped by shift (handover).

SQLite (WAL mode) instead of a JSON file so several users/areas can save at the same time safely.
Each shift is one row; its content is stored as JSON.
"""
import datetime
from collections import Counter
import re
import json
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "data" / "history.db"
OPEN_STATUSES = ("temporary_fix", "open", "unknown")
AREAS = ["Hamısı", "Mexanika", "Elektrik", "İstehsal"]


def _db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE IF NOT EXISTS shifts (handover_id TEXT PRIMARY KEY, seq INTEGER NOT NULL, data TEXT NOT NULL)")
    con.execute("CREATE TABLE IF NOT EXISTS sequence (id INTEGER PRIMARY KEY CHECK(id=1), last INTEGER NOT NULL)")
    con.execute("CREATE TABLE IF NOT EXISTS drafts (owner TEXT, day TEXT, shift TEXT, area TEXT, hid TEXT, data TEXT, PRIMARY KEY(owner,day,shift,area,hid))")
    return con


def exists() -> bool:
    return bool(load())


def _rows(con):
    return [json.loads(r[0]) for r in con.execute("SELECT data FROM shifts ORDER BY seq")]


def load():
    # A read failure must never masquerade as an empty history.
    with _db() as con:
        return normalize(_rows(con))


def reserve_numbers(count):
    """Allocate a committed range. Interrupted drafts may leave harmless gaps."""
    if count < 1:
        raise ValueError("Positive count required")
    with _db() as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT last FROM sequence WHERE id=1").fetchone()
        last = row[0] if row else 0
        highest = max((int(m[1]) for s in _rows(con) for it in s["items"]
                       if (m := re.fullmatch(r"ITM-(\d+)",it["id"]))), default=0)
        start = max(last, highest) + 1
        con.execute("INSERT OR REPLACE INTO sequence VALUES(1,?)",(start+count-1,))
        return start


def next_item_number(handover_id=None):
    return reserve_numbers(1)


def allocate(items):
    if items:
        start = reserve_numbers(len(items))
        for n,item in enumerate(items,start):
            item["id"] = f"ITM-{n:04d}"


def save_draft(owner, day, shift, area, hid, state):
    with _db() as con:
        con.execute("BEGIN IMMEDIATE")
        if not con.execute("SELECT 1 FROM shifts WHERE handover_id=?",(hid,)).fetchone():
            con.execute("INSERT OR REPLACE INTO drafts VALUES(?,?,?,?,?,?)",
                        (owner,day,shift,area,hid,json.dumps(state,ensure_ascii=False)))


def drafts(owner, day, shift, area):
    with _db() as con:
        return [(r[0],json.loads(r[1])) for r in con.execute(
            "SELECT hid,data FROM drafts WHERE owner=? AND day=? AND shift=? AND area=? ORDER BY rowid DESC",
            (owner,day,shift,area))]


def discard_draft(owner,hid):
    with _db() as con:
        con.execute("DELETE FROM drafts WHERE owner=? AND hid=?",(owner,hid))


def same_asset(old, new):
    asset=old.get("equipment_id")
    return asset not in (None,"","none","unknown") and asset==new.get("equipment_id")


def _order(s):
    try:
        return datetime.datetime.strptime(s["date"],"%d.%m.%Y").date(), int(s["shift"]=="Gecə")
    except (KeyError,TypeError,ValueError):
        return None


def normalize(rows):
    """Resolve references only to a single earlier open issue in the same area."""
    counts=Counter(it["id"] for row in rows for it in row["items"])
    opened={}
    for row in rows:
        area=row.get("area","Hamısı")
        for it in row["items"]:
            if counts[it["id"]]>1:
                it["ambiguous_id"]=True
            if it.get("status")=="fixed" and it.get("safe_to_run")=="no":
                it.update(status="open", conflicting_status=True)
                if it.get("related_open_item_id","none")!="none":
                    it["rejected_link"]=it["related_open_item_id"]
                    it["related_open_item_id"]="none"
            target=it.get("related_open_item_id","none")
            if target=="none":
                continue
            old=opened.get(target)
            if (not old or area!=old[0] or not same_asset(old[1],it)
                    or not _order(row) or not old[2] or _order(row)<old[2]):
                it["related_open_item_id"]="none"
                it["rejected_link"]=target
            elif it.get("status")=="fixed":
                del opened[target]
        for it in row["items"]:
            if counts[it["id"]]==1 and it.get("status") in OPEN_STATUSES:
                opened[it["id"]]=(area,it,_order(row))
    return rows


def clean_links(meta, items, previous):
    normalize([*previous,{**meta,"items":items}])


def _put(con: sqlite3.Connection, shift: dict):
    row = con.execute("SELECT seq FROM shifts WHERE handover_id = ?", (shift["handover_id"],)).fetchone()
    seq = row[0] if row else (con.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM shifts").fetchone()[0])
    con.execute("INSERT OR REPLACE INTO shifts (handover_id, seq, data) VALUES (?, ?, ?)",
                (shift["handover_id"], seq, json.dumps(shift, ensure_ascii=False)))


def upsert_shift(handover_id: str, meta: dict, items: list, general_notes: list, findings: list | None = None):
    """Keep published handovers immutable and check all IDs under the write lock."""
    with _db() as con:
        con.execute("BEGIN IMMEDIATE")
        previous=_rows(con)
        ids=[i["id"] for i in items]
        if any(r["handover_id"]==handover_id for r in previous):
            raise ValueError("Bu təhvil artıq saxlanılıb.")
        if len(ids)!=len(set(ids)) or set(ids).intersection(i["id"] for s in previous for i in s["items"]):
            raise ValueError("Bənd kodu təkrarlanır. Qeydi yenidən göndərin.")
        checked=[i.copy() for i in items]
        clean_links(meta,checked,previous)
        if checked!=items:
            raise ValueError("Əvvəlki bənd dəyişib. Qeydi yenidən yoxlayın.")
        _put(con,{**meta,"handover_id":handover_id,"items":items,"general_notes":general_notes,"findings":findings or []})
        con.execute("DELETE FROM drafts WHERE owner=? AND hid=?",(meta.get("employee_id"),handover_id))


def _in_area(shift: dict, area: str | None) -> bool:
    return not area or area == "Hamısı" or shift.get("area", "Hamısı") in (area, "Hamısı")


def other_shifts(handover_id: str | None, area: str | None = None) -> list:
    return [s for s in load() if s.get("handover_id") != handover_id and _in_area(s, area)]


def _days_ago(date_str: str) -> int | None:
    try:
        return (datetime.date.today() - datetime.datetime.strptime(date_str, "%d.%m.%Y").date()).days
    except (TypeError, ValueError):
        return None


def open_items(handover_id: str | None, area: str | None = None) -> list:
    """Open items from previous shifts. An item is closed ONLY when a later item links to it
    (related_open_item_id) with status "fixed". Linked-but-not-fixed items stay open and carry
    an "updates" list, so a wrong link can never hide an open problem."""
    all_shifts = other_shifts(handover_id,area)
    links = {}
    for s in all_shifts:
        for it in s.get("items", []):
            rel = it.get("related_open_item_id", "none")
            if rel != "none":
                links.setdefault(rel, []).append(it)
    result = []
    for s in all_shifts:
        if not _in_area(s, area):
            continue
        for it in s.get("items", []):
            if it.get("status") not in OPEN_STATUSES:
                continue
            later = links.get(it.get("id"), [])
            if any(l.get("status") == "fixed" for l in later):
                continue
            updates = [{"id": l["id"], "problem": l.get("problem", "")} for l in later]
            result.append({**it, "shift_date": s.get("date", ""), "shift": s.get("shift", ""), "area": s.get("area", "Hamısı"),
                           "days_open": _days_ago(s.get("date", "")), "updates": updates})
    return result


def recent_and_open_items(handover_id: str | None, last_shifts: int = 3, area=None) -> list:
    """For the Analitik: all open items + every item of the last N previous shifts (with shift info)."""
    shifts = other_shifts(handover_id,area)
    seen, out = set(), []
    for it in open_items(handover_id,area):
        seen.add(it["id"]); out.append(it)
    for s in shifts[-last_shifts:]:
        for it in s.get("items", []):
            if it["id"] not in seen:
                seen.add(it["id"])
                out.append({**it, "shift_date": s.get("date", ""), "shift": s.get("shift", ""), "days_open": _days_ago(s.get("date", ""))})
    return out


def recent_findings(handover_id: str | None = None, last_shifts: int = 2, area=None) -> list:
    return [f for s in other_shifts(handover_id,area)[-last_shifts:] for f in s.get("findings", [])]


def reset():
    with _db() as con:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM shifts")
        con.execute("DELETE FROM drafts")


def load_demo(*paths: Path, replace=False):
    """Load demo history; shift dates are set relative to today so the demo always looks fresh."""
    shifts = [s for path in paths for s in json.loads(path.read_text(encoding="utf8"))["shifts"]]
    today = datetime.date.today()
    with _db() as con:
        con.execute("BEGIN IMMEDIATE")
        if replace:
            con.execute("DELETE FROM shifts")
            con.execute("DELETE FROM drafts")
        for s in shifts:
            d = today - datetime.timedelta(days=int(s.pop("days_ago", 1)))
            s["date"] = d.strftime("%d.%m.%Y")
            if "receipt" in s:
                s["receipt"]["time"] = d.strftime("%d.%m.%Y") + " " + s["receipt"].get("time", "")
            _put(con, s)


def for_qa(area=None) -> list:
    """Compact history for the Q&A agent, with closure info computed in code."""
    shifts = other_shifts(None,area)
    later_links = {}
    for s in shifts:
        for it in s.get("items", []):
            rel = it.get("related_open_item_id", "none")
            if rel != "none":
                later_links[rel] = {"by_item": it["id"], "status": it["status"], "shift": f"{s.get('date')} {s.get('shift')}"}
    keep = ("id", "equipment_id", "equipment_mention", "problem", "action_taken", "status", "required_action",
            "part_needed", "priority", "safety_note", "responsible", "deadline", "related_open_item_id")
    out = []
    for s in shifts:
        out.append({
            "shift": f"{s.get('date')} {s.get('shift')}", "area": s.get("area", "Hamısı"),
            "handed_over_by": s.get("handed_over_by", ""), "received_by": s.get("received_by", ""),
            "receipt": s.get("receipt"),
            "items": [{**{k: it.get(k) for k in keep}, "followed_up_later": later_links.get(it["id"])} for it in s.get("items", []) if not it.get("ambiguous_id")],
            "general_notes": s.get("general_notes", []),
        })
    return out


def all_items(area: str | None = None) -> list:
    """Every item of every shift (for the Tarixçə tab), with its shift, area, shifts_open and closure (computed in code)."""
    shifts = other_shifts(None, area)
    open_ids = {it["id"] for it in open_items(None,area)}
    closed_by = {}
    for s in shifts:
        for it in s.get("items", []):
            rel = it.get("related_open_item_id", "none")
            if rel != "none" and it.get("status") == "fixed":
                closed_by[rel] = it["id"]
    out = []
    for n, s in enumerate(shifts):
        if not _in_area(s, area):
            continue
        for it in s.get("items", []):
            out.append({**it, "shift_date": s.get("date", ""), "shift": s.get("shift", ""), "area": s.get("area", "Hamısı"),
                        "handover_id": s.get("handover_id"), "handed_over_by": s.get("handed_over_by", ""), "is_open": it["status"] in OPEN_STATUSES and it["id"] in open_ids,
                        "closed_by": closed_by.get(it["id"]), "shifts_open": len(shifts) - n})
    return out


def kpis(area: str | None = None) -> dict:
    """KPI row: open items, critical open, longest open (in shifts, incl. its own shift), notes today."""
    items = all_items(area)
    open_ = [it for it in items if it["is_open"]]
    longest = max(open_, key=lambda it: it["shifts_open"], default=None)
    today = datetime.date.today().strftime("%d.%m.%Y")
    return {"open": len(open_), "critical": sum(it.get("priority") == "critical" for it in open_),
            "longest": longest["shifts_open"] if longest else 0, "longest_id": longest["id"] if longest else None,
            "today": sum(1 for s in load() if s.get("date") == today and _in_area(s, area))}

def accept_assigned(hid, person, ticks):
    """Recheck ownership and mandatory safety items inside the write transaction."""
    with _db() as con:
        con.execute("BEGIN IMMEDIATE")
        row=con.execute("SELECT data FROM shifts WHERE handover_id=?", (hid,)).fetchone()
        if not row:
            return False
        shift=json.loads(row[0])
        if shift.get("receipt") or shift.get("recipient_id")!=person["code"] or shift.get("employee_id")==person["code"]:
            return False
        if person.get("role") in ("Usta","Mühəndis") and not _in_area(shift,person.get("area")):
            return False
        checklist=shift.get("checklist",[])
        if any(i.get("mandatory") and i["id"] not in ticks for i in checklist):
            return False
        shift["receipt"]={"name":person["name"],"employee_id":person["code"],
            "time":datetime.datetime.now().strftime("%d.%m.%Y %H:%M"),
            "confirmed":[i["id"] for i in checklist if i["id"] in ticks],
            "unconfirmed":[i["id"] for i in checklist if i["id"] not in ticks]}
        _put(con,shift)
        return True


def assign_recipient(hid, sender, code, name):
    with _db() as con:
        con.execute("BEGIN IMMEDIATE")
        row=con.execute("SELECT data FROM shifts WHERE handover_id=?",(hid,)).fetchone()
        if row:
            shift=json.loads(row[0])
            if shift.get("employee_id")==sender and sender!=code and not shift.get("recipient_id") and not shift.get("receipt"):
                shift.update(recipient_id=code,received_by=name)
                _put(con,shift)
