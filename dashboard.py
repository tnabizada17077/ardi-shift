"""Live shift views. Examples are read-only and never enter history or the AI pipeline."""
import base64
import os
import re
from collections import Counter
from html import escape
from pathlib import Path

import streamlit as st

import history
import ardi_brand as brand
from labels import SAFE_LABELS, SHIFTS, STATUS_LABELS, PRIORITY_LABELS

ROOT = Path(__file__).parent
DAYS = ("B.e.", "Ç.a.", "Çər.", "C.a.", "Cümə", "Şən.", "Bazar")


def header():
    fonts = []
    for subset in ("latin", "latin-ext"):
        file = ROOT / "fonts" / f"inter-{subset}-wght-normal.woff2"
        data = base64.b64encode(file.read_bytes()).decode()
        fonts.append(f"@font-face{{font-family:Inter;font-weight:100 900;src:url(data:font/woff2;base64,{data}) format('woff2')}}")
    st.html("<style>" + "".join(fonts) + "</style>")
    st.html(ROOT / "dashboard.css")


def repeats(shifts):
    """Count separate handovers mentioning a fault, once per equipment per shift."""
    counts = Counter()
    for s in shifts:
        counts.update({i["equipment_id"] for i in s.get("items", [])
                       if i.get("equipment_id") not in (None, "unknown", "none", "")
                       and i.get("problem") not in (None, "none", "unknown", "")})
    return counts


def briefing(area, equipment):
    shifts = history.other_shifts(None, area)
    rows = []
    import datetime as dt
    if not history.exists():
        label = "İlk təhvil"
        rows = [(3,"1   ·   Növbəni seçin","Tarixi, sahəni və əməkdaşları göstərin."),
                (3,"2   ·   Qeydi əlavə edin","Mətni yazın və ya mikrofonla danışın."),
                (3,"3   ·   Sənədi yoxlayın","Açıq məsələləri dəqiqləşdirin və təhvili təsdiqləyin.")]
    elif not shifts:
        label = "Növbə brifinqi"
        rows.append((1, "Bu sahədə qeyd yoxdur", area))
    else:
        latest = shifts[-1]
        period = "Səhər" if latest["shift"] == "Gecə" else "Axşam"
        label = f"{period} brifinqi · {latest['shift']} növbəsi"
        owners = {i["id"]: s.get("handed_over_by") for s in shifts for i in s.get("items", [])}
        for item in history.open_items(None, area):
            safe = item.get("safe_to_run", "unknown")
            urgent = safe == "no" or item.get("priority") == "critical"
            name = equipment.get(item["equipment_id"], item.get("equipment_mention") or "Məlum deyil")
            details = [owners.get(item["id"]), item["shift_date"], item.get("shift"), item.get("problem"),
                       item.get("safety_note"), item.get("required_action"), item.get("responsible"), item.get("deadline")]
            rows.append((0 if urgent else 1, ("⛔ " if urgent else "⚠️ ") + name + " · " + SAFE_LABELS.get(safe, "Təsdiqlənməyib"),
                         " · ".join(x for x in details if x and x not in ("none", "unknown"))))
        for finding in latest.get("findings", []):
            rows.append((0 if finding.get("raised") else 1, "🔁 " + finding["finding"], finding.get("recommendation") or ""))
        import datetime as dt
        today = dt.date.today()
        dates = {(today - dt.timedelta(days=d)).strftime("%d.%m.%Y") for d in range(7)}
        for eq, count in repeats([s for s in shifts if s.get("date") in dates]).most_common():
            if count > 1:
                rows.append((0, f"🔁 {eq}: son 7 gündə {count} növbədə", equipment.get(eq, eq)))
        pending = [s for s in shifts if not s.get("receipt")]
        if pending:
            s = pending[-1]
            rows.append((1, f"⚠️ {len(pending)} təhvil təsdiqlənməyib",
                         f"{s['date']}, {s['shift']} · {s.get('handed_over_by') or '—'} → {s.get('received_by') or '—'}"))
        for i in latest.get("items", []):
            if i.get("status") == "fixed":
                ref = i.get("related_open_item_id")
                note = f"Məsələ bağlandı · {ref}" if ref and ref != "none" else i["id"]
                rows.append((2, "✅ " + equipment.get(i["equipment_id"], i["equipment_id"]),
                             f"{i.get('action_taken') or 'Həll olunub'} · {note}"))
        if not rows:
            rows.append((2, "Açıq məsələ yoxdur", latest["date"]))
    cards = []
    for rank, title, body in sorted(rows, key=lambda r: r[0]):
        color = ("danger", "warn", "done","guide")[rank]
        cards.append(f'<div class="entry {color}"><b>{escape(title)}</b>{escape(body)}</div>')
    opened = history.open_items(None,area)
    subtitle = (f"{len(opened)} açıq məsələ · {sum(i['priority']=='critical' for i in opened)} kritik · "
                f"{sum(not s.get('receipt') for s in shifts)} təsdiqsiz təhvil") if shifts else "İlk qeydi yaratmaq üçün “Yeni qeyd” düyməsini seçin."
    st.html(f"""<section class="canvas"><div class="morning">
      <div class="scene"><div class="copy"><span class="kicker"><span class="ardi-word">{brand.LIGHT}</span> &nbsp; / &nbsp; {dt.date.today():%d.%m.%Y}</span>
      <div>Növbə brifinqi</div><p>{escape(subtitle)}</p></div>
      <div class="brief"><div class="briefTitle">{escape(area)} · {escape(label)}</div>
      <div class="alerts">{''.join(cards)}</div></div></div></div></section>""")


def card(people, status, color, detail):
    return (f'<details class="entry {color}"><summary><b>{escape(people)}</b>{escape(status)}</summary>'
            f'<div class="detail">{escape(detail)}</div></details>')


def timeline(week, dates, open_ids, equipment):
    cells = ['<div></div>']
    for day in dates:
        cells.append(f'<div class="day">{DAYS[day.weekday()]}<br>{day:%d.%m}</div>')
    counts = repeats(week)
    for row, shift in enumerate(SHIFTS):
        cells.append(f'<b>{shift}</b>')
        for col, day in enumerate(dates):
            entries = [s for s in week if s["date"] == day.strftime("%d.%m.%Y") and s["shift"] == shift]
            cards = []
            for s in entries:
                items = s.get("items", [])
                count = sum(i["id"] in open_ids for i in items)
                critical = [i for i in items if i.get("priority") == "critical" or i.get("safe_to_run") == "no"]
                flags = ["⛔ " + i["equipment_id"] for i in critical]
                for eq in sorted(repeats([s])):
                    if counts[eq] > 1:
                        flags.append(f"🔁 {eq} · {counts[eq]} dəfə")
                danger = bool(flags)
                if not s.get("receipt"):
                    flags.append("təsdiqsiz ⚠️")
                if count:
                    flags.append(f"{count} açıq ⚠️")
                color = "danger" if danger else "warn" if flags else ""
                names = [(s.get(k) or "").strip() or "—" for k in ("handed_over_by", "received_by")]
                line = " · ".join(flags) or f"{len(items)} bənd ✅"
                detail = [s["date"], " → ".join(names), s.get("summary", ""),
                          f"{len(items)} bənd · {len(critical)} kritik · {count} açıq",
                          "Təsdiqlənib" if s.get("receipt") else "Təsdiqsiz"]
                for i in items:
                    eq = i["equipment_id"]
                    detail.append(f"{equipment.get(eq, eq)} · {i['problem']} · {STATUS_LABELS.get(i['status'], '—')} · {PRIORITY_LABELS.get(i['priority'], '—')}")
                cards.append(card(" → ".join(n.split()[0] for n in names), line, color, "\n".join(filter(None, detail))))
            cells.append('<div class="slot">' + ("".join(cards) or '<div class="empty">—</div>') + '</div>')
    st.html(f"""<section class="canvas"><div class="schedule">
        <div class="scroll"><div class="week">{''.join(cells)}</div></div>
        <div class="caption">{'Ətraflı baxmaq üçün növbəni seçin.' if week else 'Bu həftə üçün uyğun təhvil yoxdur. Tarixi və filtrləri dəyişə bilərsiniz.'}</div>
        </div></section>""")


def footer():
    phone = os.getenv("CONTACT_PHONE", "").strip()
    contact = ""
    if re.fullmatch(r"\+[1-9][0-9]{6,14}", phone):
        contact = f'<a href="tel:{phone}">{phone}</a>'
    st.html(f"""<footer class="nvfooter">
      <div><span class="ardi-word">{brand.LIGHT}</span><small>Azərbaycan</small></div>
      <nav aria-label="Əlaqə">
        {contact}
        <a href="https://github.com/tnabizada17077">Əlaqə ↗</a>
        <a href="https://github.com/tnabizada17077/ardi-shift#readme">Layihə haqqında ↗</a>
      </nav></footer>""")


def heading(label, title):
    st.html(f'<div class="eyebrow">{label}</div><div class="headline">{title}</div>')


def trust():
    heading("ETİBAR", "Sənəd necə yoxlanılır?")
    st.html("""
    <div class="trust">
      <div><strong>?</strong><b>“Məlum deyil”</b>Bilmədiyini təxmin etmir, açıq yazır və soruşur.</div>
      <div><strong>“ ”</strong><b>Ustanın öz sözləri</b>Hər bəndin altında qeydin özü göstərilir.</div>
      <div><strong>🛡️</strong><b>Auditor agent</b>Sənədi ayrıca, müstəqil olaraq qeydlə yoxlayır.</div>
    </div><div class="foot">Arxada Koordinator agent və 7 alt-agent işləyir. Təhlükəsizlik sualı məcburidir.</div>""")
