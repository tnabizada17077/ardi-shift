"""Build a standalone, synthetic GitHub Pages preview. Run python build_demo.py OUTPUT_DIR."""
import os
import base64
import ardi_brand as brand
import sys
import datetime as dt
from pathlib import Path
from unittest.mock import patch

import dashboard as ui


def render(fn, *args):
    with patch.object(ui.st, "html") as html:
        fn(*args)
        return html.call_args.args[0]


def build():
    days = [dt.date(2026, 8, 3) + dt.timedelta(days=i) for i in range(7)]
    equipment = {"P-03": "Nasos 3", "K-02": "Konveyer 2", "PR-01": "Pres 1"}
    shifts = []
    for n in range(10):
        date = days[n // 2].strftime("%d.%m.%Y")
        shift = ui.SHIFTS[n % 2]
        shifts.append(dict(date=date, shift=shift, handed_over_by=["Aysel", "Murad"][n % 2],
                           received_by=["Murad", "Aysel"][n % 2], receipt=n != 9,
                           summary="Növbə ərzində nasazlıq qeydə alınmayıb.", items=[]))
    for n, eq, problem, state, priority, safe, action in [
        (3, "K-02", "Lent sürüşürdü", "fixed", "normal", "yes", "Lent tənzimləndi."),
        (8, "PR-01", "Şlanqda sızma", "temporary_fix", "high", "unknown", "Şlanq dəyişdirilməlidir."),
        (9, "P-03", "Güclü vibrasiya", "open", "critical", "no", "Nasos dayandırılıb. Mexanik baxışı gözlənilir."),
        (9, "K-02", "Sensor xətası", "fixed", "normal", "yes", "Sensor dəyişdirildi.")]:
        s = shifts[n]
        item = dict(id=f"D{n}-{eq}", shift_date=s["date"], shift=s["shift"], equipment_id=eq,
                    problem=problem, status=state, priority=priority, safe_to_run=safe,
                    action_taken=action, required_action=action)
        if not s["items"]:
            s["summary"] = ""
        s["summary"] += action + " "
        s["items"].append(item)
    opened = [i for s in shifts for i in s["items"] if i["status"] != "fixed"]
    with patch.object(ui.history, "exists", return_value=True), \
         patch.object(ui.history, "other_shifts", return_value=shifts), \
         patch.object(ui.history, "open_items", return_value=opened):
        brief = render(ui.briefing, "Sex 1", equipment).replace(dt.date.today().strftime("%d.%m.%Y"), "08.08.2026")
    week = render(ui.timeline, shifts, days, {i["id"] for i in opened}, equipment)
    with patch.dict(os.environ, CONTACT_PHONE=""):
        footer = render(ui.footer)
    css = (ui.ROOT / "dashboard.css").read_text(encoding="utf-8-sig")
    template = (ui.ROOT / "demo.html").read_text(encoding="utf-8")
    icon = base64.b64encode((brand.BRAND / "icon.png").read_bytes()).decode("ascii")
    template = template.replace("ARDI_ICON", icon).replace("<!--WORDMARK-->", brand.DARK)
    return template.replace("/*CSS*/", css).replace("<!--BRIEF-->", brief).replace("<!--WEEK-->", week).replace("<!--FOOT-->", footer)


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(build(), encoding="utf-8")
    (out / ".nojekyll").touch()
