"""ARDI — Koordinator + subagents (Listener, Extractor, Checker, Writer, Q&A)."""
import datetime
import sqlite3
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
import uuid
from pathlib import Path

import streamlit as st

import ardi_brand as brand
from html import escape as html_escape
import dashboard
import operations as ops
import monitoring
import input_signals
import history
import llm
from agents.checker import MAX_ROUNDS, check
from agents.coordinator import classify
from agents.listener import transcribe
from agents.analyst import analyze
from agents.auditor import audit
from agents.briefing import brief
from agents.extractor import ExtractionError, extract
from agents.qa import answer as qa_answer
from agents.writer import apply_receipt, filter_carried, readiness, safe_summary, write
from export import to_csv, to_json
from pdf_export import PDFError, to_pdf
from labels import PRIORITY_LABELS, SAFE_LABELS, SHIFTS, STATUS_LABELS

DATA_DIR = Path(__file__).parent / "data"
TEST_AUDIO_DIR = DATA_DIR / "test_audio"
SAVE_TEST_AUDIO = False  # True = save every voice note to data/test_audio/ (only for compare_listener.py)
AGENT_ICONS = {"Koordinator": "🧭", "Listener": "🎙️", "Extractor": "🔍", "Checker": "❓", "Writer": "📝", "Q&A": "💬",
               "Auditor": "🛡️", "Analitik": "🔗", "Brifinq": "📋"}


def load_equipment():
    return ops.equipment()


@st.cache_data(show_spinner=False)
def cached_pdf(markdown: str) -> bytes:
    return to_pdf(markdown)


@st.cache_data
def load_sample_notes() -> list:
    path = DATA_DIR / "notes.json"
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# --- Session state ---
ss = st.session_state
ss.setdefault("log", [])                # agent activity log
ss.setdefault("note", "")               # accumulated note of the current handover
ss.setdefault("extraction", None)       # latest Extractor output
ss.setdefault("pending_questions", [])  # Checker questions (Step 3)
ss.setdefault("checker_rounds", 0)
ss.setdefault("asked_keys", set())     # gaps already asked (answered or skipped)
ss.setdefault("message", None)          # info message for the user
ss.setdefault("handover_id", uuid.uuid4().hex)
ss.setdefault("document", None)         # Writer output
ss.setdefault("qa", None)               # last Q&A answer
ss.setdefault("receipt", None)          # "Təhvil aldım" confirmation of the current handover


_LIVE = None   # st.status box in the main area while agents run
_PANEL = None  # placeholder for the "Agent fəaliyyəti" panel (re-rendered live)
_T0 = {}       # agent -> start time of its current step


@st.cache_resource
def executor() -> ThreadPoolExecutor:
    return ThreadPoolExecutor(max_workers=4)


def timed_call(fn, *args):
    """Run fn (in a worker thread) and return (result, seconds). No Streamlit calls inside."""
    t = time.time()
    return fn(*args), time.time() - t


def render_panel():
    if _PANEL is None:
        return
    with _PANEL.container():
        for agent, what in ss.get("_running", {}).items():
            st.info(f"⏳ {AGENT_ICONS.get(agent, '⚙️')} **{agent}** {what}...")
        if not ss["log"]:
            st.caption("Hələ fəaliyyət yoxdur.")
        for entry in reversed(ss["log"]):
            icon = AGENT_ICONS.get(entry["agent"], "⚙️")
            secs = f" · {entry['secs']:.1f} s" if entry.get("secs") is not None else ""
            st.markdown(f"`{entry['time']}` {icon} **{entry['agent']}:** {entry['action']}{secs}")
            if entry["data"] is not None:
                with st.expander("JSON"):
                    st.json(entry["data"])


def log(agent: str, action: str, data=None, secs: float | None = None):
    t0 = _T0.pop(agent, None)
    if secs is None and t0 is not None:
        secs = time.time() - t0
    ss.setdefault("_running", {}).pop(agent, None)
    ss["log"].append({"time": datetime.datetime.now().strftime("%H:%M:%S"), "agent": agent, "action": action,
                      "data": data, "secs": secs})
    if _LIVE is not None:
        sx = f" · {secs:.1f} s" if secs is not None else ""
        _LIVE.write(f"✔️ {AGENT_ICONS.get(agent, '⚙️')} **{agent}:** {action}{sx}")
    render_panel()


def working(agent: str, what: str):
    """Mark an agent as running: spinner line in the panel + label of the main status box."""
    _T0[agent] = time.time()
    ss.setdefault("_running", {})[agent] = what
    if _LIVE is not None:
        _LIVE.update(label=f"{AGENT_ICONS.get(agent, '⚙️')} {agent} {what}...")
    render_panel()


def not_needed(agent: str):
    """A speculative parallel step whose result the Koordinator did not need."""
    _T0.pop(agent, None)
    ss.setdefault("_running", {}).pop(agent, None)
    render_panel()


def run_live(fn, *args):
    """Run agents inside a big, expanded status box with live steps (so waiting is never invisible)."""
    global _LIVE
    ss["_start"]=time.perf_counter()
    with st.status("🧭 Koordinator işə başlayır...", expanded=True) as status:
        _LIVE = status
        try:
            fn(*args)
        except Exception:
            status.update(label="❌ Xəta baş verdi", state="error", expanded=True)
            raise
        finally:
            if fn in (handle_input,submit_answers,run_writer) and not ss.get("document"):
                ss["processing_s"]=ss.get("processing_s",0)+time.perf_counter()-ss["_start"]
            _LIVE = None
            ss["_running"] = {}
            render_panel()
        if ss["pending_questions"]:
            status.update(label=f"❓ Checker {len(ss['pending_questions'])} sual verir — aşağıda cavablandırın", state="complete", expanded=False)
        elif ss["log"] and ss["log"][-1]["agent"] == "Q&A":
            status.update(label="💬 Q&A cavab verdi", state="complete", expanded=False)
        elif ss["log"] and ss["log"][-1]["agent"] == "Brifinq":
            status.update(label="📋 Növbə brifinqi hazırdır", state="complete", expanded=False)
        elif ss.get("review_links"):
            status.update(label="Əvvəlki bəndləri yoxlayın", state="complete", expanded=False)
        else:
            status.update(label="✅ Hazırdır — təhvil sənədi aşağıdadır", state="complete", expanded=False)


def handover_in_progress() -> bool:
    return ss["extraction"] is not None and not ss.get("document")


def run_extractor():
    hid = ss["handover_id"]
    working("Extractor", "qeyddən bəndləri çıxarır")
    llm.extractor_route.set(None)
    started = time.perf_counter()
    result = extract(ss["note"], load_equipment(), open_items=carried_open(hid))
    if not result["items"] and not result["general_notes"]:
        raise ExtractionError("Qeyddən məlumat çıxarılmadı. Mətni yoxlayıb yenidən göndərin.")
    history.allocate(result["items"])
    history.clean_links(shift_meta(),result["items"],history.other_shifts(hid))
    ss["extract_model"] = llm.extractor_route.get()
    ss["extract_s"] = round(time.perf_counter()-started,3)
    ss["extraction"] = result
    log("Extractor", f"{len(result['items'])} bənd tapıldı", result)


def run_pipeline(re_extract: bool = True):
    """Extractor -> Checker (max 2 rounds) -> Writer."""
    checkpoint()
    if re_extract:
        run_extractor()
    run_analyst()
    items = ss["extraction"]["items"]
    # Writer summary runs in parallel with the Checker; used now (no questions) or later on "Keç".
    carried = filter_carried(items, carried_open(ss["handover_id"]))
    key = json.dumps([items, [c["id"] for c in carried]], ensure_ascii=False, sort_keys=True)
    if ss.get("_summary", (None,))[0] != key:
        ss["_summary"] = (key, executor().submit(timed_call, safe_summary, items, carried, load_equipment()))
    # Auditor (read-only) runs in parallel too: sees only the note (+ answers) and the final items.
    akey = json.dumps([ss["note"], items], ensure_ascii=False, sort_keys=True)
    if ss.get("_audit", (None,))[0] != akey:
        ss["_audit"] = (akey, executor().submit(timed_call, audit, ss["note"], items, load_equipment()))
    if ss["checker_rounds"] < MAX_ROUNDS:
        working("Checker", "çatışmayan məlumatları yoxlayır")
        res = check(items, load_equipment(), ss["asked_keys"])
        if res["questions"]:
            ss["checker_rounds"] += 1
            ss["pending_questions"] = res["questions"]
            ss["asked_keys"] |= {q["key"] for q in res["questions"]}
            log("Checker", f"{len(res['questions'])} sual (raund {ss['checker_rounds']}/{MAX_ROUNDS})", res)
            return
        log("Checker", "yeni boşluq yoxdur" if not res["gaps"] else f"{len(res['gaps'])} boşluq artıq soruşulub, dəqiqləşdirilməmiş qalır", res)
    else:
        remaining = len(check(items, load_equipment(), ss["asked_keys"])["gaps"])
        log("Checker", f"raund limiti ({MAX_ROUNDS}) bitdi; {remaining} boşluq dəqiqləşdirilməmiş qalır")
    ss["pending_questions"] = []
    links = [i for i in items if i["status"]=="fixed" and i.get("related_open_item_id","none")!="none"]
    if links:
        ss["review_links"]=True
        return
    run_writer()


def carried_open(hid: str) -> list:
    return history.open_items(hid, ss.get("meta_area", "Hamısı"))


def run_analyst():
    """Analitik: compare current items with open + recent history (once per extraction)."""
    ext = ss["extraction"]
    if "analysis" in ext:
        return
    working("Analitik", "növbələr arası əlaqələri axtarır")
    res, secs = timed_call(analyze, ext["items"], history.recent_and_open_items(ss["handover_id"],area=SCOPE))
    ext["analysis"] = res
    if not res["ok"]:
        log("Analitik", "analiz alınmadı (model cavab vermədi); davam edirik", res, secs=secs)
        return
    up = f"; prioritet qaldırıldı: {', '.join(res['raised'])}" if res["raised"] else ""
    log("Analitik", f"{len(res['findings'])} əlaqə tapıldı{up}", res, secs=secs)


def run_briefing():
    working("Brifinq", "gələn növbə üçün brifinq yazır")
    area = ss.get("brief_area", "Hamısı")
    res, secs = timed_call(brief, history.open_items(None, area), history.recent_findings(None,area=area), load_equipment())
    ss["briefing"] = {**res, "area": area}
    log("Brifinq", f"brifinq hazırdır ({area})" if res["ok"] else "brifinq alınmadı (model cavab vermədi)", res, secs=secs)


def shift_meta() -> dict:
    d = ss.get("meta_date")
    return {"date": d.strftime("%d.%m.%Y") if d else "", "shift": ss.get("meta_shift", ""), "area": ss.get("meta_area", "Hamısı"),
            "handed_over_by": ss.get("meta_by", "").strip(), "received_by": (ss.get("meta_to") or "").strip()}


def run_writer():
    working("Writer", "təhvil sənədini yazır")
    hid, meta, ext = ss["handover_id"], shift_meta(), ss["extraction"]
    carried = carried_open(hid)
    key = json.dumps([ext["items"], [c["id"] for c in filter_carried(ext["items"], carried)]], ensure_ascii=False, sort_keys=True)
    summary, par = None, ""
    if ss.get("_summary", (None,))[0] == key:
        summary, secs = ss["_summary"][1].result()
        par = f" (xülasə paralel hazırlanmışdı, {secs:.1f} s)"
    akey = json.dumps([ss["note"], ext["items"]], ensure_ascii=False, sort_keys=True)
    if ss.get("_audit", (None,))[0] != akey:
        ss["_audit"] = (akey, executor().submit(timed_call, audit, ss["note"], ext["items"], load_equipment()))
    working("Auditor", "faktları işçinin sözləri ilə yoxlayır (paralel)")
    aud, asecs = ss["_audit"][1].result()
    if aud["ok"]:
        c = aud["counts"]
        log("Auditor", f"{c['VERIFIED']} təsdiqləndi, {c['UNCLEAR']} aydın deyil, {c['UNSUPPORTED']} dəstəklənmir", aud, secs=asecs)
    else:
        log("Auditor", "yoxlama alınmadı (model cavab vermədi); sənəd dəyişmədən çıxır", aud, secs=asecs)
    working("Writer", "təhvil sənədini yazır")
    findings = ext.get("analysis", {}).get("findings", [])
    doc = write(meta, ext, carried, load_equipment(), summary=summary, audit=aud, note=ss["note"], findings=findings)
    meta.update(summary=doc["summary"], quality=monitoring.snapshot(ext["items"],aud,ss["checker_rounds"]),
                employee_id=ss.get("employee_id"), saved_at=datetime.datetime.now().isoformat(timespec="seconds"))
    if receiver and not any(p["code"]==receiver and p["name"]==meta["received_by"]
                            and (meta["area"]=="Hamısı" or p["area"]==meta["area"]) for p in ops.records("person")):
        raise ValueError("Təhvil alan dəyişib. İşçini yenidən seçin.")
    if ops.profile()!=person or (not ROOT_ADMIN and ops.work_shift(person)!=(today,planned)):
        st.error("Giriş və ya növbə dəyişdi. Yenidən daxil olun.")
        st.stop()
    meta["quality"].update(route=ss.get("extract_model"),input=ss.get("input_features"),extract_s=ss.get("extract_s"))
    meta.update(recipient_id=receiver,checklist=doc["checklist"])
    meta["quality"]["processing_s"]=round(ss.get("processing_s",0)+time.perf_counter()-ss["_start"],3)
    meta["carried_snapshot"]=[{k:i.get(k) for k in ("id","equipment_id","problem","status","priority","safe_to_run","shift_date","shift","updates")} for i in filter_carried(ext["items"],carried)]
    history.upsert_shift(hid, meta, ext["items"], ext["general_notes"], findings)
    ss["document"]=doc
    ss.pop("review_links",None)
    src = "" if doc["summary_source"] == "llm" else " (xülasə ehtiyat şablonla)"
    log("Writer", f"təhvil sənədi hazırdır{src}{par}; tarixçəyə yazıldı", {"summary": doc["summary"]})


def submit_answers(answers: list):
    """answers: list of strings aligned with pending_questions; empty = skipped ("Keç")."""
    qs = ss["pending_questions"]
    lines = [f"Sual: {q['question']}\nCavab: {a.strip()}" for q, a in zip(qs, answers) if a.strip()]
    skipped = len(qs) - len(lines)
    ss["pending_questions"] = []
    log("Koordinator", f"cavablar: {len(lines)} cavab, {skipped} keçildi")
    if lines:
        ss["note"] += "\n\nƏlavə məlumat:\n" + "\n".join(lines)
    run_pipeline(re_extract=bool(lines))


def handle_input(text: str):
    """Classify before exposing any shift history to an agent."""
    ss["message"] = None
    text = text.strip()
    pending = ss["pending_questions"]
    working("Koordinator", "sorğunu təsnif edir")
    decision = classify(text, handover_in_progress(), pending)
    labels = {"new_note": "yeni növbə qeydi", "answer": "suala cavab", "question_about_history": "keçmiş növbələr haqqında sual"}
    suffix = " (ehtiyat qayda)" if decision["fallback"] else ""
    log("Koordinator", f"{labels[decision['intent']]}{suffix} — {decision['reason']}", decision)
    intent = decision["intent"]
    if intent == "new_note" or (intent == "answer" and not handover_in_progress()):
        reset_handover()
        if ss.get("resume_id"):
            ss.handover_id=ss.pop("resume_id")
        ss["note"] = text
        ss["input_features"] = input_signals.features(text, load_equipment())
        run_pipeline()
    elif intent == "answer":
        qs = "".join(f"Sual: {q['question']}\n" for q in pending)
        ss["pending_questions"] = []
        ss["note"] += "\n\nƏlavə məlumat:\n" + qs + "Cavab: " + text
        run_pipeline()
    else:
        working("Q&A", "tarixçədə axtarır")
        res, secs = timed_call(qa_answer, text, load_equipment(), SCOPE)
        ss["qa"] = {"question": text, **res}
        src = ", ".join(s["item_id"] for s in res["sources"])
        log("Q&A", (f"cavab verildi (mənbə: {src})" if res["found"] else "tarixçədə məlumat yoxdur"), res, secs=secs)


def doc_blocks(markdown: str) -> list:
    """Split the Writer's Markdown into (is_card, text) blocks: each item / carried item becomes a card."""
    blocks, cur, card = [], [], False

    def flush():
        if cur and "".join(cur).strip():
            blocks.append((card, "\n".join(cur)))

    for line in markdown.split("\n"):
        starts_item = (line.startswith("**") and "`ITM-" in line) or (line.startswith("- **") and "`ITM-" in line)
        if starts_item or line.startswith("#") or line.strip() == "---":
            flush()
            cur, card = [line], starts_item
        else:
            cur.append(line)
    flush()
    return blocks


def checkpoint():
    if ss.get("note") and not ss.get("document"):
        history.save_draft(person["code"],ss.meta_date.isoformat(),ss.meta_shift,ss.meta_area,
                           ss.handover_id,{"text":ss.note,"receiver":receiver})


def restore_draft(hid, data):
    reset_handover()
    ss["handover_id"]=hid
    ss["user_input"]=data["text"]
    ss["resume_id"]=hid
    ss["receiver"]=data.get("receiver") if data.get("receiver") in recipients else None


def take_input():
    """Göndər callback: take the text and clear the box (more reliable than clear_on_submit with the sample picker)."""
    ss["submitted_text"] = ss.get("user_input", "")
    ss["user_input"] = ""


def fill_sample():
    title = ss.get("sample_choice")
    for n in load_sample_notes():
        if n["title"] == title:
            ss["user_input"] = n["text"]


def reset_handover():
    ss["note"], ss["extraction"], ss["pending_questions"], ss["checker_rounds"] = "", None, [], 0
    ss["asked_keys"], ss["document"], ss["handover_id"] = set(), None, uuid.uuid4().hex
    ss["receipt"], ss["qa"] = None, None
    for key in ("review_links","_summary","_audit","processing_s","input_features","extract_model","extract_s"):
        ss.pop(key,None)
    log("Koordinator", "təhvil sıfırlandı")


def clear_session():
    # Keep "last_audio": the recorder widget still holds the old recording; without this it would be
    # transcribed again after Sıfırla/Demo and silently refill the input box.
    for k in list(ss.keys()):
        if k not in ("last_audio", "view", "auth_code", "auth_version", "expires","navigation"):  # the chosen view (Usta/Mühəndis) survives Demo/Sıfırla
            del ss[k]


def reset_all():
    """Sıfırla: clear history and the whole session (clean stage state)."""
    history.reset()
    clear_session()


def load_demo():
    """Demo: clean session + history with 2 previous shifts (3 open items)."""
    history.load_demo(DATA_DIR / "demo_week.json", DATA_DIR / "demo_history.json", replace=True)
    clear_session()
    ss["log"] = [{"time": datetime.datetime.now().strftime("%H:%M:%S"), "agent": "Sistem",
                  "action": "demo tarixçəsi yükləndi (2 əvvəlki növbə, 3 açıq məsələ)", "data": None}]



# --- Page ---
st.set_page_config(page_title="ARDI", page_icon=str(Path(__file__).parent / "brand" / "icon.png"), layout="wide", initial_sidebar_state="collapsed")
# Refresh modules cached by Streamlit processes already running on Drive.
if not hasattr(ops,"profile") or not hasattr(history,"accept_assigned"):
    import importlib
    import agents.qa
    for module in (ops,history,dashboard,agents.qa):
        importlib.reload(module)
    qa_answer = agents.qa.answer
if not hasattr(monitoring,"input_signals"):
    import importlib
    import agents.qa, agents.writer, agents.listener
    for module in (llm,monitoring,agents.qa,agents.writer,agents.listener):
        importlib.reload(module)
    qa_answer=agents.qa.answer
    write=agents.writer.write
    transcribe=agents.listener.transcribe
if not hasattr(history,"reserve_numbers") or not hasattr(ops,"work_shift") or not hasattr(monitoring,"cases"):
    import importlib
    import agents.extractor, agents.writer, agents.briefing, export
    for module in (history,ops,llm,monitoring,agents.extractor,agents.writer,agents.briefing,export):
        importlib.reload(module)
    extract,write,brief=agents.extractor.extract,agents.writer.write,agents.briefing.brief
    to_csv=export.to_csv
    ExtractionError=agents.extractor.ExtractionError
    filter_carried=agents.writer.filter_carried
ops.init()
dashboard.header()
person = ops.profile()
if not person:
    if ss.get("auth_code") or ss.get("document") or ss.get("note"):
        ops.sign_out()
        st.rerun()
    ops.access()
    dashboard.footer()
    st.stop()

@st.fragment(run_every=30)
def check_session():
    if ops.profile()!=person:
        ops.sign_out()
        st.rerun()
    if ops.work_shift(person)!=(today,planned):
        st.rerun()


ROLE = person["role"]
ADMIN = ROLE=="Admin"
ROOT_ADMIN = person["code"]=="admin"
SCOPE = person["area"] if ROLE in ("Usta","Mühəndis") else None
today, planned = ops.work_shift(person)
check_session()
stamp = (person["code"],today.isoformat(),planned,person["area"])
if ss.get("_assignment",stamp)!=stamp:
    ss.pop("receiver",None)
    reset_handover()
    ss.pop("submitted_text",None)
    ss.pop("user_input",None)
    ss.pop("briefing",None)
    ss.pop("resume_id",None)
ss["_assignment"]=stamp
ss.employee_id=person["code"]
ss.meta_by=person["name"]
ss.meta_area=person["area"]
ss.meta_date=today
ss.meta_shift=planned
with st.container(key="identity"):
    who, out = st.columns([5,1],vertical_alignment="center")
    identity = " · ".join([person["name"], ROLE, person["area"], planned]) if not ROOT_ADMIN else "Admin"
    who.html(f'<div class="ardi-person">{brand.ICON}<span>{html_escape(identity)}</span></div>')
    out.button("Çıxış",on_click=ops.sign_out,width="stretch")
pages = ["Növbə brifinqi","Nəzarətçi paneli","Növbə təhvili","Tarixçə","Admin","Sİ monitorinqi","Haqqında"]
permitted = {"Usta":[0,2,4,6], "Mühəndis":[0,2,3,4,6], "Nəzarətçi":[0,1,3,4,6], "Admin":list(range(7))}
allowed = permitted[ROLE].copy()
if not ROOT_ADMIN and planned not in SHIFTS and 2 in allowed:
    allowed.remove(2)
    st.info("Bu gün istirahət gününüzdür." if planned=="İstirahət" else "Bu gün üçün növbə təyin edilməyib. Nəzarətçiyə müraciət edin.")
if not ADMIN:
    pages[4]="Komanda" if ROLE=="Nəzarətçi" else "Hesabım"
index = {"timeline":1,"handover":2,"history":3,"admin":4,"monitor":5,"about":6}.get(st.query_params.get("view"),0)
def navigate(i):
    if i in allowed:
        ss.navigation = pages[i]

tabs = dict(zip(allowed, st.tabs([pages[i] for i in allowed], default=pages[index if index in allowed else 0],
                                 key="navigation",on_change="rerun")))
tab_brief, tab_sup, tab_main, tab_hist, tab_admin, tab_quality, tab_about = [tabs.get(i) for i in range(7)]
ENG = ROLE in ("Mühəndis","Admin") and 2 in allowed
if 2 in allowed:
    kpi_slot = tab_main.container()
    with tab_main, st.expander("Növbə məlumatları",expanded=True):
        fields = st.columns(3)
        fields[0].text_input("Tarix",value=today.strftime("%d.%m.%Y"),disabled=True,key="fixed_"+today.isoformat())
        if ROOT_ADMIN:
            ss.meta_shift=fields[1].selectbox("Növbə", SHIFTS,key="root_shift")
            ss.meta_area=fields[2].selectbox("Sahə",ops.areas(),key="root_area")
        else:
            fields[1].text_input("Növbə",value=planned,disabled=True,key="fixed_shift_"+planned)
            fields[2].text_input("Sahə",value=person["area"],disabled=True)
        context = (ss.meta_shift,ss.meta_area)
        if ss.get("_context",context)!=context:
            reset_handover()
            for field in ("resume_id","receiver","user_input","submitted_text"):
                ss.pop(field,None)
        ss["_context"]=context
        names = st.columns(2)
        names[0].text_input("Təhvil verən",value=person["name"],disabled=True)
        recipients = {p["code"]:p["name"] for p in ops.records("person") if p["code"]!=person["code"]
                      and (ss.meta_area=="Hamısı" or p["area"]==ss.meta_area)}
        if ss.get("receiver") not in recipients:
            ss.pop("receiver",None)
        receiver=names[1].selectbox("Təhvil alan",list(recipients),index=None,key="receiver",
                        format_func=lambda code:recipients[code]+" · "+code,placeholder="İşçini seçin")
        ss.meta_to=recipients.get(receiver,"")
        def start_blank():
            reset_handover()
            ss.pop("resume_id",None)
            ss["user_input"]=""
        st.button("Yeni təhvil",on_click=start_blank)
        for dhid, draft in history.drafts(person["code"],today.isoformat(),ss.meta_shift,ss.meta_area):
            if dhid==ss.handover_id and (ss.pending_questions or ss.get("review_links")):
                continue
            with st.expander("Saxlanmış qaralama · "+dhid[:8]):
                st.text(draft["text"])
                st.button("Mətni bərpa et",key="restore_"+dhid,on_click=restore_draft,args=(dhid,draft))
                if st.button("Qaralamanı sil",key="forget_"+dhid):
                    history.discard_draft(person["code"],dhid)
                    st.rerun()


if ADMIN:
    with st.sidebar:
        st.subheader("Nümunələr")
        if ops.role()=="Admin":
            confirm_reset = st.checkbox("Tarixçənin və bütün qaralamaların silinməsini təsdiqləyirəm")
            def manage_history(demo):
                if ops.role()=="Admin" and confirm_reset:
                    with ops.db() as c:
                        ops.log(c,"Demo" if demo else "Sıfırlama","Tarixçə")
                    (load_demo if demo else reset_all)()
            st.button("Demo ilə əvəz et",disabled=not confirm_reset,on_click=manage_history,args=(True,))
            st.button("Tarixçəni sil",disabled=not confirm_reset,on_click=manage_history,args=(False,))
        samples = load_sample_notes()
        if samples:
            st.selectbox("Nümunə qeyd", ["—"] + [n["title"] for n in samples], key="sample_choice", on_change=fill_sample)
        st.caption(f"Tarixçədə: {len(history.load())} növbə, {len(history.open_items(None))} açıq məsələ")

        st.divider()
        st.subheader("Sistem yoxlaması")
        st.write(f"Provayder: `{llm.PROVIDER}` · Model: `{llm.MODEL}`")
        if st.button("LLM bağlantısını yoxla"):
            try:
                with st.spinner("Yoxlanılır..."):
                    answer = llm.chat(
                        "You are a helpful assistant. Answer in Azerbaijani, one short sentence.",
                        "Salam! İşləyirsən?",
                    )
                st.info(f"Bağlantı var ✅\n\n{answer}")
            except llm.LLMError as e:
                st.error(str(e))

if 2 in allowed:
    if ENG:
        main, side = tab_main.columns([2, 1])
    else:
        with tab_main.container(horizontal_alignment="center"):
            main, side = st.container(key="usta_main", width=900), None
    if side is not None:
      with side:
          st.subheader("🤖 Agent fəaliyyəti")
          with st.container(key="agentpanel"):
              _PANEL = st.empty()
    render_panel()

    with main:
        if not ENG:
            dashboard.heading("YENİ QEYD", "Növbədə nə baş verdi?")
            st.caption("Avadanlığı, problemi və görülən işi səslə və ya yazılı qeyd edin.")

        if ENG:
            col_text, col_voice = st.columns([3, 1])
        else:  # Usta: recorder first, full width
            col_voice, col_text = st.container(), st.container()
        with col_voice:
            audio = st.audio_input("🎙️ Səsli qeyd")
            if audio is not None:
                audio_bytes = audio.getvalue()
                digest = hashlib.md5(audio_bytes).hexdigest()
                if digest != ss.get("last_audio"):
                    ss["last_audio"] = digest
                    if SAVE_TEST_AUDIO:  # identical input for the Listener model comparison
                        TEST_AUDIO_DIR.mkdir(exist_ok=True)
                        ext = (audio.type or "audio/wav").split("/")[-1].split(";")[0]
                        dest = TEST_AUDIO_DIR / f"rec_{datetime.datetime.now():%H%M%S}_{digest[:6]}.{ext}"
                        if not any(TEST_AUDIO_DIR.glob(f"*_{digest[:6]}.*")):  # never save the same audio twice
                            dest.write_bytes(audio_bytes)
                    try:
                        with st.spinner("Listener səsi mətnə çevirir..."):
                            transcript = transcribe(audio_bytes, audio.type, equipment=load_equipment())
                        ss["user_input"] = transcript
                        ss["voice_msg"] = ("ok", "Səs mətnə çevrildi. Mətni yoxlayın, səhv varsa düzəldin, sonra **Göndər** basın.")
                        log("Listener", f"səs mətnə çevrildi ({len(transcript.split())} söz)", {"transcript": transcript})
                    except llm.LLMError as e:
                        ss["voice_msg"] = ("err", f"Səsi mətnə çevirmək alınmadı. Qeydi mətnlə yaza bilərsiniz. ({e})")
                        log("Listener", "xəta: səs tanınmadı", {"error": str(e)})
            if ss.get("voice_msg"):
                kind, msg = ss["voice_msg"]
                (st.info if kind == "ok" else st.error)(msg)

        with col_text:
            demo_notes = [n for n in load_sample_notes() if n["title"].startswith("DEMO")] if ADMIN else []
            if demo_notes:
                dcols = st.columns(len(demo_notes))
                for dc, n in zip(dcols, demo_notes):
                    dc.button(n["title"].split(":")[0], key=f"demo_btn_{n['title'][:6]}", use_container_width=True,
                              help=n["title"], on_click=lambda t=n["text"]: ss.__setitem__("user_input", t))
        with col_text, st.form("input_form"):
            st.text_area(
                "Qeyd, cavab və ya sual",
                key="user_input",
                height=160,
                placeholder="Məs.: Pres 2-də hidravlika axırdı, müvəqqəti xomut qoyduq, şlanq dəyişilməlidir...",
            )
            submitted = st.form_submit_button("➤ Göndər", type="primary", width="stretch" if not ENG else "content", on_click=take_input)
            save_only = st.form_submit_button("Qaralamanı saxla")
        if save_only and ss.get("user_input","").strip():
            draft_key=ss.get("resume_id") or uuid.uuid4().hex
            history.save_draft(person["code"],today.isoformat(),ss.meta_shift,ss.meta_area,draft_key,
                               {"text":ss.user_input,"receiver":receiver})
            ss["resume_id"]=draft_key
            st.rerun()

        text = ss.pop("submitted_text", None)
        if submitted:
            ss["voice_msg"] = None
            if not (text or "").strip():
                st.warning("Zəhmət olmasa mətn yazın.")
            else:
                try:
                    run_live(handle_input, text)
                except (llm.LLMError, ExtractionError, ValueError, sqlite3.Error) as e:
                    log("Sistem", "xəta", {"error": str(e)})
                    st.error(str(e))
                    st.caption("Qaralamanı Növbə məlumatları bölməsində bərpa etmək üçün səhifəni yeniləyin.")

        if ss.get("review_links"):
            original={i["id"]:i for i in carried_open(ss.handover_id)}
            with st.form("link_review"):
                st.markdown("**Əvvəlki məsələ həll olunub?**")
                st.caption("Yalnız eyni nasazlıq aradan qaldırılıbsa işarələyin. Digər bəndlər açıq qalacaq.")
                rejected=[]
                for item in ss.extraction["items"]:
                    target=item.get("related_open_item_id","none")
                    if item["status"]=="fixed" and target!="none":
                        if target not in original or not st.checkbox(
                                f"{item['equipment_id']} · {target} · {original[target]['problem']} → {item['action_taken']}",
                                key="resolve_"+item["id"]):
                            rejected.append(item)
                if st.form_submit_button("Təhvili tamamla",type="primary"):
                    for item in rejected:
                        item["related_open_item_id"]="none"
                    try:
                        run_live(run_writer)
                        st.rerun()
                    except (llm.LLMError,ValueError,sqlite3.Error) as error:
                        st.error(str(error))
        if ss["message"]:
            st.info(ss["message"])

        if ss["pending_questions"]:
            st.warning(f"### ❓ Checker soruşur ({len(ss['pending_questions'])} sual, raund {ss['checker_rounds']}/{MAX_ROUNDS})\n"
                       "Sənəd hazırlanmadan əvvəl bu məlumatlar lazımdır. Bilmirsinizsə boş saxlayın və ya **Keç** basın. "
                       "Cavabı yuxarıdakı qutuya səslə/mətnlə də yaza bilərsiniz.")
            with st.form(f"questions_{ss['checker_rounds']}", border=True):
                for i, q in enumerate(ss["pending_questions"]):
                    if q["field"] == "safety_note":  # safety question: red-bordered, the signal while pending
                        with st.container(key=f"safetyq_{i}"):
                            st.text_input(f"⛔ **Təhlükəsizlik:** {q['question']}", key=f"ans_{ss['checker_rounds']}_{i}")
                    else:
                        st.text_input(q["question"], key=f"ans_{ss['checker_rounds']}_{i}")
                c1, c2 = st.columns(2)
                send = c1.form_submit_button("✅ Cavabları göndər", type="primary")
                skip = c2.form_submit_button("⏭️ Keç")
            if send or skip:
                answers = ["" if skip else ss.get(f"ans_{ss['checker_rounds']}_{i}", "") for i in range(len(ss["pending_questions"]))]
                try:
                    run_live(submit_answers, answers)
                    st.rerun()
                except (llm.LLMError, ExtractionError, ValueError, sqlite3.Error) as e:
                    log("Sistem", "xəta", {"error": str(e)})
                    st.error(str(e))

        if ss["qa"]:
            qa = ss["qa"]
            with st.container(border=True):
                st.markdown(f"💬 **Q&A:** _{qa['question']}_")
                (st.info if qa["found"] else st.warning)(qa["answer"])
                if qa["sources"]:
                    st.caption("Mənbə: " + "; ".join(f"{s['shift']} növbəsi, {s['item_id']}" for s in qa["sources"]))

        if ss["document"] and not ss["pending_questions"]:
            doc = ss["document"]
            saved = next((r for r in history.other_shifts(None,SCOPE) if r["handover_id"]==ss["handover_id"]),{})
            if saved.get("receipt") and not ss["receipt"]:
                ss["receipt"]=saved["receipt"]
                doc["markdown"]=apply_receipt(doc["markdown"],ss["receipt"],doc["checklist"])
            if ENG:
                rd = readiness(ss["extraction"]["items"], doc["checklist"], ss["receipt"])
                with st.container(border=True):
                    st.markdown(f"**📊 Təhvil hazırlığı: {rd['pct']}%**")
                    st.progress(rd["pct"] / 100)
                    st.caption(f"Vacib məlumat: {rd['known']}/{rd['total']} sahə məlumdur · "
                               f"Kritik bəndlər təsdiqləndi: {rd['confirmed']}/{rd['critical']}"
                               + ("" if ss["receipt"] else " (\"Təhvil aldım\" ilə)"))
            with st.container(border=True):
                for n, (is_card, chunk) in enumerate(doc_blocks(doc["markdown"])):
                    if is_card:
                        with st.container(key=f"card_{n}"):
                            st.markdown(chunk.replace("<small>", "").replace("</small>", ""))
                    else:
                        st.markdown(chunk.replace("<small>", "").replace("</small>", ""))
            if ENG:
                with st.container(border=True):
                    st.markdown("**✅ Keyfiyyət yoxlaması (Definition of Done)**")
                    for ok, text in doc.get("dod", []):
                        st.markdown(f":green[✅ {text}]" if ok else f":orange[⚠️ {text}]")
                d1, d2, d3, d4 = st.columns(4)
                try:
                    d1.download_button("⬇️ PDF yüklə", cached_pdf(doc["markdown"]), file_name=f"novbe_tehvil_{ss['handover_id']}.pdf",
                                       mime="application/pdf", type="primary")
                except PDFError as e:
                    d1.warning(str(e))
                fname = f"novbe_tehvil_{ss['handover_id']}"
                d2.download_button("⬇️ CSV (Excel)", to_csv(saved or shift_meta(), ss["extraction"], load_equipment()),
                                   file_name=f"{fname}.csv", mime="text/csv")
                d3.download_button("⬇️ JSON", to_json(ss["handover_id"], saved or shift_meta(), ss["extraction"],
                                                      saved.get("carried_snapshot", []),
                                                      ss["receipt"], doc["summary"]),
                                   file_name=f"{fname}.json", mime="application/json")
                d4.download_button("⬇️ Markdown", doc["markdown"], file_name=f"{fname}.md", mime="text/markdown")

            if saved.get("receipt"):
                r=saved["receipt"]
                st.success(f"✅ Təhvil alındı: {r['name']}, {r['time']}")
                if r.get("unconfirmed"):
                    st.warning("Təsdiqlənməmiş bəndlər: "+", ".join(r["unconfirmed"]))
            elif saved.get("recipient_id"):
                st.info(f"Təsdiq gözlənilir · {saved['received_by']}")
            else:
                st.info("Təhvil alan seçilməyib. Brifinq bölməsində işçi təyin edin.")

        if ENG:
            result = ss["extraction"]
            if result:
                st.subheader(f"Çıxarılan məsələlər ({len(result['items'])})")
                def az(v):
                    return {"unknown": "Məlum deyil", "none": "Yoxdur"}.get(v, v)

                rows = [
                    {
                        "ID": it["id"],
                        "Avadanlıq": az(it["equipment_id"]),
                        "Problem": az(it["problem"]),
                        "Görülən iş": az(it["action_taken"]),
                        "Status": STATUS_LABELS.get(it["status"], it["status"]),
                        "Prioritet": PRIORITY_LABELS.get(it["priority"], it["priority"]),
                        "Lazım olan": az(it["required_action"]),
                        "Məsul": az(it["responsible"]),
                        "Müddət": az(it["deadline"]),
                        "İşləmə": SAFE_LABELS.get(it.get("safe_to_run", "unknown"), "—"),
                        "Etibar": {"high": "Yüksək", "medium": "Orta", "low": "Aşağı"}.get(it["confidence"], it["confidence"]),
                    }
                    for it in result["items"]
                ]
                st.dataframe(rows, width="stretch", hide_index=True)
                if result["general_notes"]:
                    st.write("**Digər qeydlər:**")
                    for n in result["general_notes"]:
                        st.write(f"- {n}")
                with st.expander("Tam qeyd (cavablarla)"):
                    st.text(ss["note"])

            with st.expander(f"Avadanlıq siyahısı ({len(load_equipment())})"):
                st.dataframe(load_equipment())

EQ_NAMES = {e["id"]: e["name"] for e in load_equipment()}
AREA = ss.get("meta_area", "Hamısı")

with tab_brief:
    banner = st.container()
    a,b,c = st.columns([2,1,1],vertical_alignment="bottom")
    brief_area = a.selectbox("Brifinq üçün sahə",[SCOPE] if SCOPE else ops.areas(),key="brief_area",disabled=bool(SCOPE))
    if 2 in allowed: b.button("Yeni qeyd",type="primary",width="stretch",on_click=navigate,args=(2,))
    if 1 in allowed: c.button("Həftəyə bax",width="stretch",on_click=navigate,args=(1,))
    with banner:
        dashboard.briefing(brief_area, EQ_NAMES)
    if 2 in allowed:
        for unassigned in history.other_shifts(None,SCOPE):
            if unassigned.get("employee_id")!=person["code"] or unassigned.get("recipient_id") or unassigned.get("receipt"):
                continue
            key=unassigned["handover_id"]
            with st.expander(f"Təhvil alan seçin · {unassigned['date']} · {unassigned['shift']} · {key}"):
                dest={p["code"]:p["name"] for p in ops.records("person") if p["code"]!=person["code"] and
                      unassigned.get("area") in ("Hamısı",p["area"])}
                selected=st.selectbox("İşçi",list(dest),index=None,format_func=lambda k:dest[k]+" · "+k,key="dest_"+key)
                if st.button("Təyin et",key="assign_"+key,disabled=not selected) and selected and ops.role():
                    history.assign_recipient(key,person["code"],selected,dest[selected])
                    st.rerun()
    for incoming in history.other_shifts(None,SCOPE):
        if incoming.get("recipient_id")!=person["code"] or incoming.get("receipt"):
            continue
        hid=incoming["handover_id"]
        with st.form("incoming_"+hid):
            st.subheader("Təsdiq gözləyir")
            st.text(f"{incoming['date']} · {incoming['shift']} · {incoming['handed_over_by']} → {person['name']}")
            st.text(incoming.get("summary",""))
            for it in incoming["items"]:
                st.text(" · ".join([it["id"],EQ_NAMES.get(it["equipment_id"],it["equipment_id"]),it["problem"],it.get("action_taken",""),it.get("safety_note","")]))
            ticks=[]
            for entry in incoming.get("checklist",[]):
                prefix = "⛔ İŞƏ SALMAYIN · Oxudum (məcburi) · " if entry.get("mandatory") else "Oxudum · "
                if st.checkbox(prefix+entry["label"], key="read_"+hid+entry["id"]):
                    ticks.append(entry["id"])
            if st.form_submit_button("Təhvil aldım",type="primary"):
                if ops.role() and history.accept_assigned(hid,person,ticks):
                    ss.accepted=True
                    st.rerun()
                st.error("Məcburi bəndləri yoxlayın. Təhvil artıq təsdiqlənmiş ola bilər.")
    if ss.pop("accepted",False):
        st.success("Təhvil təsdiqləndi.")


    if history.other_shifts(None,SCOPE):
        st.caption("Sİ açıq məsələləri və son növbələrin nəticələrini təhlil edir.")
        if st.button("Sİ ilə xülasə hazırla", type="primary", help="Brifinq agenti bütün açıq məsələləri və Sİ analizini oxuyur"):
            try:
                run_live(run_briefing)
            except llm.LLMError as e:
                st.error(str(e))
        if ss.get("briefing") and ss["briefing"]["area"]==brief_area:
            b = ss["briefing"]
            with st.container(border=True):
                st.markdown(f"### 📋 Növbə brifinqi · Sahə: {b['area']}")
                st.markdown(b["text"].replace("\n", "  \n") if b["ok"] else ":orange[Brifinq alınmadı, yenidən cəhd edin.]")
        st.markdown("### 🔗 Sİ analizi: növbələr arası əlaqələr")
        ext = ss.get("extraction") or {}
        findings = ext.get("analysis", {}).get("findings") if brief_area==ss.get("meta_area") else None
        findings = findings or history.recent_findings(None,area=brief_area)
        if not findings:
            st.caption("Hələ əlaqə tapılmayıb. Analitik agenti hər yeni qeyddən sonra işləyir.")
        for n, f in enumerate(findings):
            with st.container(key=f"card_find_{n}"):
                up = f" · ⬆️ prioritet qaldırıldı: {', '.join(f['raised'])}" if f.get("raised") else ""
                st.markdown(f"**{f['finding']}**  \n" + " ".join(f"`{i}`" for i in f["items"]) + up
                            + (f"  \n💡 **Tövsiyə:** {f['recommendation']}" if f.get("recommendation") else ""))

if 3 in allowed:
    with tab_hist:
        dashboard.heading("ARXİV","Təhvil tarixçəsi")
        items = history.all_items(SCOPE)
        if any(i.get("ambiguous_id") for i in items):
            st.warning("Köhnə bənd kodları təkrarlanır. Avtomatik bağlama dayandırılıb. Həmin qeydləri ayrıca yoxlayın.")
        if not items:
            st.info("Tarixçə boşdur. İlk qeydi **Növbə təhvili** bölməsində yaradın.")
        else:
            f1, f2, f3, f4 = st.columns(4)
            f_status = f1.multiselect("Status", list(STATUS_LABELS.values()), placeholder="Hamısı")
            f_prio = f2.multiselect("Prioritet", list(PRIORITY_LABELS.values()), placeholder="Hamısı")
            f_eq = f3.multiselect("Avadanlıq", sorted({EQ_NAMES.get(i["equipment_id"], i.get("equipment_mention") or "Məlum deyil") for i in items}), placeholder="Hamısı")
            f_area = f4.selectbox("Sahə", [SCOPE] if SCOPE else ops.areas(),key="hist_area",disabled=bool(SCOPE))
            q = st.text_input("🔎 Axtarış", placeholder="Məs.: podşipnik, xomut, Rəşad...").strip().lower()

            def eqn(it):
                return EQ_NAMES.get(it["equipment_id"], it.get("equipment_mention") or "Məlum deyil")

            def state(it):
                if it["is_open"]:
                    return "🔴 Açıq"
                return f"✅ Bağlandı ({it['closed_by']})" if it.get("closed_by") else "✅ Bağlı"

            shown = [it for it in reversed(items)
                     if (not f_status or STATUS_LABELS.get(it["status"]) in f_status)
                     and (not f_prio or PRIORITY_LABELS.get(it["priority"]) in f_prio)
                     and (not f_eq or eqn(it) in f_eq)
                     and (f_area == "Hamısı" or it["area"] in (f_area, "Hamısı"))
                     and (not q or q in json.dumps(it, ensure_ascii=False).lower() or q in eqn(it).lower())]
            st.caption(f"{len(shown)} / {len(items)} bənd · ən yenisi yuxarıda")
            st.dataframe([{"ID": it["id"], "Növbə": f"{it['shift_date']} {it['shift']}", "Sahə": it["area"], "Avadanlıq": eqn(it),
                           "Problem": {"unknown": "Məlum deyil", "none": "Yoxdur"}.get(it["problem"], it["problem"]),
                           "Status": STATUS_LABELS.get(it["status"], it["status"]),
                           "Prioritet": PRIORITY_LABELS.get(it["priority"], it["priority"]), "Vəziyyət": state(it)}
                          for it in shown], width="stretch", hide_index=True)
            st.markdown("**Ətraflı** (açın: işçinin öz sözləri və mənbə növbə)")
            for it in shown[:40]:
                with st.expander(f"{it['id']} · {eqn(it)} · {state(it)}"):
                    st.markdown(f"**Növbə:** {it['shift_date']} {it['shift']} · Sahə: {it['area']} · Təhvil verən: {it.get('handed_over_by') or '—'}  \n"
                                f"**Problem:** {it['problem']}  \n**Görülən iş:** {it['action_taken']}  \n"
                                f"**Status:** {STATUS_LABELS.get(it['status'], it['status'])} · **Prioritet:** {PRIORITY_LABELS.get(it['priority'], it['priority'])}"
                                f" · **İşləmə:** {SAFE_LABELS.get(it.get('safe_to_run', 'unknown'), '—')}")
                    if it.get("source_quote"):
                        st.caption(f"💬 “{it['source_quote']}”")

if 1 in allowed:
    with tab_sup:
        all_shifts = history.load()
        example = not all_shifts
        calendar_day = datetime.date.today()
        dashboard.heading("NƏZARƏTÇİ PANELİ","Həftəlik növbələr")
        controls = st.columns(3)
        chosen = controls[0].date_input("Həftəni seçin", calendar_day, format="DD.MM.YYYY", key="week_date") or calendar_day
        selected_area = controls[1].selectbox("Sahə", ops.areas(), key="sup_area")
        selected_eq = controls[2].selectbox("Avadanlıq", ["Hamısı"] + sorted(EQ_NAMES),
                                            format_func=lambda eq: EQ_NAMES.get(eq, eq), key="sup_eq")
        start = chosen - datetime.timedelta(days=chosen.weekday())
        days = [start + datetime.timedelta(days=d) for d in range(7)]
        open_ids = {it["id"] for it in history.open_items(None)}
        WDN = ["Bazar ertəsi", "Çərşənbə axşamı", "Çərşənbə", "Cümə axşamı", "Cümə", "Şənbə", "Bazar"]

        def sh_date(sh):
            try:
                return datetime.datetime.strptime(sh.get("date", ""), "%d.%m.%Y").date()
            except ValueError:
                return None

        def sh_color(sh):
            its = sh.get("items", [])
            if any(i.get("priority") == "critical" or i.get("safe_to_run") == "no" for i in its):
                return "red"
            if not sh.get("receipt") or any(i["id"] in open_ids for i in its):
                return "orange"
            return "green"

        week = [sh for sh in all_shifts if sh_date(sh) in days
                and (selected_area == "Hamısı" or sh.get("area", "Hamısı") in (selected_area, "Hamısı"))
                and (selected_eq == "Hamısı" or any(i.get("equipment_id") == selected_eq for i in sh.get("items", [])))]
        dashboard.timeline(week, days, open_ids, EQ_NAMES)
        left, right = st.columns([65, 35], gap="large")
        with left:
            st.markdown("### 🗓️ Növbələrin təfərrüatları")
            for d in days:
                day_shifts = sorted([sh for sh in week if sh_date(sh) == d], key=lambda sh: sh.get("shift") != "Gündüz")
                if not day_shifts:
                    continue
                clean = all(sh_color(sh) == "green" for sh in day_shifts)
                st.markdown(f"**{WDN[d.weekday()]}, {d:%d.%m.%Y}**" + (" · bu gün" if d == calendar_day else "")
                            + (" &nbsp; :green[✅ Problem yoxdur]" if clean else ""))
                for sh in day_shifts:
                    col = sh_color(sh)
                    its = sh.get("items", [])
                    dot = {"red": "🔴", "orange": "🟠", "green": "🟢"}[col]
                    by, to = sh.get("handed_over_by") or "—", sh.get("received_by") or "—"
                    with st.container(key=f"tl_{col}_{sh['handover_id']}"):
                        with st.expander(f"{dot} {sh.get('shift', '')} · {by} → {to} · {len(its)} bənd"):
                            if sh.get("summary"):
                                st.markdown(f"**Xülasə:** {sh['summary']}")
                            for it in its:
                                eqn = EQ_NAMES.get(it["equipment_id"], it.get("equipment_mention") or "Məlum deyil")
                                prob = {"unknown": "Məlum deyil", "none": "Problem yoxdur"}.get(it["problem"], it["problem"])
                                st.markdown(f"**{eqn}** ({it['id']}): {prob} · {STATUS_LABELS.get(it['status'], it['status'])}"
                                            f" · {PRIORITY_LABELS.get(it['priority'], it['priority'])}")
                                if it.get("source_quote"):
                                    st.caption(f"💬 “{it['source_quote']}”")
                            r = sh.get("receipt")
                            if r:
                                st.markdown(f":green[✅ Təhvil aldı: **{r.get('name', '—')}**, {r.get('time', '')}]")
                            else:
                                st.markdown(":orange[⏳ Təhvil təsdiqlənməyib]")
        with right:
            with st.container(border=True):
                st.markdown("### 📊 Həftənin xülasəsi")
                r1, r2, r3 = st.columns(3, gap="small")
                r1.metric("Növbələr", len(week))
                r2.metric("Kritik", sum(i.get("priority") == "critical" for sh in week for i in sh.get("items", [])))
                r3.metric("Təsdiqsiz", sum(1 for sh in week if not sh.get("receipt")))
                st.markdown("**🔁 Təkrarlanan problemlər**")
                per_eq = {}
                for sh in week:
                    for eq_id in {i["equipment_id"] for i in sh.get("items", [])
                                  if i["equipment_id"] != "unknown" and i.get("problem") not in ("none",)}:
                        per_eq.setdefault(eq_id, set()).add(sh["handover_id"])
                rec = sorted(((e, len(h)) for e, h in per_eq.items() if len(h) >= 2), key=lambda x: -x[1])
                for e, n in rec:
                    st.markdown(f":red[**{EQ_NAMES.get(e, e)}**] — {n} növbədə")
                if not rec:
                    st.caption("Təkrarlanan problem yoxdur.")
                st.markdown("**🔗 Sİ analizi (Analitik)**")
                fnd = [f for sh in week for f in sh.get("findings", [])]
                seen = set()
                for f in fnd:
                    if f["finding"] in seen:
                        continue
                    seen.add(f["finding"])
                    st.markdown(f"- {f['finding']} " + " ".join(f"`{x}`" for x in f["items"]))
                if not fnd:
                    st.caption("Analitik nəticələri yeni qeyddən sonra görünür.")

with tab_about:
    dashboard.trust()
    st.markdown("### Necə işləyir")
    a1, a2, a3 = st.columns(3)
    for col, (n, title, body) in zip((a1, a2, a3), [
        ("1", "🎙️ Danışın", "İşçi növbənin sonunda 30 saniyə danışır və ya yazır. Mətni göndərməzdən əvvəl görür və düzəldir."),
        ("2", "🤖 Sİ agentləri işləyir", "Avadanlıqları və problemləri ayırır, tarixçə ilə müqayisə edir, çatışmayan vacib məlumatı soruşur."),
        ("3", "✅ Növbə təhvil alır", "Növbəti növbə hazır sənədi alır, kritik bəndləri təsdiqləyir və brifinqi oxuyur."),
    ]):
        with col.container(key=f"card_about_{n}"):
            st.markdown(f"#### {n}. {title}\n{body}")
    if ROLE in ("Admin","Mühəndis"):
        arch = Path(__file__).parent / "docs" / "architecture.png"
        if arch.exists():
            st.markdown("### Arxitektura")
            st.image(str(arch), width="stretch")
    st.markdown("### Tez-tez verilən suallar")
    for qq, aa in [
        ("ARDI nədir?", "Növbə sonunda işçinin qısa səsli və ya yazılı qeydini tam növbə təhvil sənədinə çevirən Sİ köməkçisidir. Məqsəd: növbə dəyişəndə heç bir nasazlıq və yarımçıq iş itməsin."),
        ("Necə işləyir?", "1) İşçi 30 saniyə danışır. 2) Sİ agentləri avadanlıqları və problemləri ayırır, çatışmayan vacib məlumatı soruşur. 3) Növbəti növbə hazır sənədi alır və kritik bəndləri təsdiqləyir."),
        ("Sİ səhv eşitsə və ya uydursa?", "İşçi mətni göndərməzdən əvvəl görür və düzəldir. Sİ səhv edə bilər. 'Məlum deyil' sahələrini və təhlükəsizlik qeydlərini yoxlayın. Hər bəndin altında işçinin öz sözləri göstərilir, ayrıca Auditor agenti sənədi qeydlə yoxlayır."),
        ("Təhlükəsizlik sualı niyə məcburidir?", "Müvəqqəti təmir olunmuş və ya kritik avadanlığın işləmə şərti bilinmirsə, sənəddə 'İŞƏ SALMAYIN' xəbərdarlığı çıxır və növbəni qəbul edən onu ayrıca təsdiqləməlidir."),
        ("Məlumat harada saxlanılır?", "Bütün növbələr sistemin tarixçəsində saxlanılır. Növbəti işçi tətbiqə daxil olub açıq məsələləri dərhal görür. Tarixçə yerli SQLite bazasındadır. Sİ funksiyaları üçün seçilmiş məlumatlar xarici provayderə, səs isə Gemini xidmətinə göndərilir."),
        ("Hansı dilləri anlayır?", "Azərbaycan dilini, o cümlədən rus texniki sözləri və zavod slengi ilə qarışıq danışığı."),
        ("Excel və 1C ilə işləyirmi?", "Bəli. Sənəd PDF, Excel/1C üçün CSV və sistemlər üçün JSON formatında ixrac olunur."),
        ("Bir neçə sahə eyni anda istifadə edə bilərmi?", "Hər qeyd sahəyə (mexanika, elektrik, istehsal) bağlanır. Real versiyada ortaq verilənlər bazası ilə çox istifadəçi eyni anda işləyir, rəhbər isə bütün sahələri görür."),
    ]:
        with st.expander(qq):
            st.write(aa)

if ENG:
    with kpi_slot:
        k = history.kpis(AREA)
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Açıq məsələlər", k["open"])
        k2.metric("Kritik", k["critical"])
        k3.metric("Ən uzun açıq qalan (növbə)", k["longest"], help=f"Bənd: {k['longest_id']}" if k["longest_id"] else None)
        k4.metric("Bu gün qeydlər", k["today"])

render_panel()


with tab_admin:
    dashboard.heading(ROLE.upper(), "Komanda və resurslar" if ADMIN else pages[4])
    ops.panel()
if 5 in allowed:
    with tab_quality:
        dashboard.heading("Sİ MONİTORİNQİ", "Modelin keyfiyyəti")
        monitoring.panel()
dashboard.footer()
