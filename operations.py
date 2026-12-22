"""Local operations store. Changes to the catalogue never rewrite old handovers."""
import csv
import datetime as dt
import hashlib
import hmac
import io
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

import streamlit as st
import history
import ardi_brand as brand
from labels import SHIFTS

ROOT = Path(__file__).parent
DB = ROOT / "data" / "operations.db"
ROLES = ["Usta", "Mühəndis", "Nəzarətçi", "Admin"]


@contextmanager
def db():
    con = sqlite3.connect(DB, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


def init():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS records(kind TEXT, code TEXT, payload TEXT, active INTEGER,
            PRIMARY KEY(kind,code));
        CREATE TABLE IF NOT EXISTS audit(at TEXT, actor TEXT, action TEXT, target TEXT);
        CREATE TABLE IF NOT EXISTS accounts(code TEXT PRIMARY KEY, salt BLOB, digest BLOB, version TEXT);
        CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS evaluations(id INTEGER PRIMARY KEY, at TEXT, model TEXT, version TEXT, payload TEXT);
        """)
        c.execute("BEGIN IMMEDIATE")
        if not c.execute("SELECT 1 FROM config WHERE key='seed'").fetchone():
            for name in history.AREAS[1:]:
                put(c, "area", name, {"name": name}, True)
            for item in json.loads((ROOT/"data/equipment.json").read_text(encoding="utf8")):
                put(c, "equipment", item["id"], item, True)
            c.execute("INSERT INTO config VALUES('seed','1')")


def put(c, kind, code, data, active):
    c.execute("INSERT OR REPLACE INTO records VALUES(?,?,?,?)",
              (kind, code, json.dumps(data, ensure_ascii=False), int(active)))


def records(kind, all_rows=False):
    with db() as c:
        return [dict(json.loads(r["payload"]), code=r["code"], active=bool(r["active"]))
                for r in c.execute("SELECT * FROM records WHERE kind=? ORDER BY code", (kind,))
                if all_rows or r["active"]]


def equipment():
    return [{k:r[k] for k in ("id","name","area","aliases")} for r in records("equipment")]


def areas():
    return ["Hamısı"] + [r["name"] for r in records("area")]


def log(c, action, target):
    c.execute("INSERT INTO audit VALUES(?,?,?,?)", (dt.datetime.now().isoformat(timespec="seconds"),
              st.session_state.get("auth_code","admin"), action, target))


def credential(c, code, password):
    salt = secrets.token_bytes(16)
    val = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600000)
    c.execute("INSERT OR REPLACE INTO accounts VALUES(?,?,?,?)", (code,salt,val,secrets.token_hex(16)))


def login(code, password, create=False):
    with db() as c:
        if create:
            c.execute("BEGIN IMMEDIATE")
            if code != "admin" or len(password)<12 or c.execute("SELECT 1 FROM accounts").fetchone():
                return False
            credential(c, code, password)
            log(c,"İlk admin hesabı",code)
        row = c.execute("SELECT * FROM accounts WHERE code=?", (code,)).fetchone()
        if not row or not hmac.compare_digest(row["digest"], hashlib.pbkdf2_hmac("sha256",password.encode(),row["salt"],600000)):
            return False
        st.session_state.clear()
        st.session_state.update(auth_code=code, auth_version=row["version"], expires=time.time()+3600)
    return role() is not None


def role():
    ss = st.session_state
    if ss.get("expires",0) <= time.time():
        return None
    code = ss.get("auth_code")
    with db() as c:
        if not c.execute("SELECT 1 FROM accounts WHERE code=? AND version=?", (code,ss.get("auth_version"))).fetchone():
            return None
    if code == "admin":
        return "Admin"
    return next((r["role"] for r in records("person") if r["code"]==code),None)


def access():
    with db() as c:
        first = not c.execute("SELECT 1 FROM accounts").fetchone()
    if first and st.context.ip_address not in (None,"127.0.0.1","::1","::ffff:127.0.0.1"):
        st.info("İlk admin hesabını bu kompüterdə 127.0.0.1 ünvanından yaradın.")
        return
    st.html(f'<div class="signin"><div class="ardi-word">{brand.LIGHT}</div><h1>Növbə dəyişir, məlumat itmir.</h1></div>')
    a,b = st.columns([1,1],gap="large")
    with a, st.form("login", clear_on_submit=True):
        st.subheader("Admin hesabı yaradın" if first else "İşçi girişi")
        code = "admin" if first else st.text_input("İstifadəçi kodu", placeholder="İşçi kodunuz").strip()
        if first:
            st.write("İstifadəçi kodu **admin** · Ən azı 12 simvol seçin.")
        password = st.text_input("Şifrə",type="password")
        confirm = st.text_input("Şifrəni təkrarlayın", type="password") if first else password
        if st.form_submit_button("Hesab yarat" if first else "Daxil ol",type="primary"):
            if first and (len(password)<12 or confirm!=password):
                st.error("Şifrələr eyni olmalı və ən azı 12 simvoldan ibarət olmalıdır.")
            elif login(code,password,first):
                st.rerun()
            else:
                st.error("Hesab aktiv deyil və ya giriş məlumatı yanlışdır.")
    with b:
        if first:
            st.subheader("İlk quraşdırma")
            st.write("Admin hesabını yaradın, sonra Admin bölməsində hər işçi üçün kod, şifrə, vəzifə və növbə təyin edin.")
        else:
            st.subheader("Növbəniz avtomatik seçilir")
            st.write("İşçi kodu və şifrənizlə daxil olun. Adınız, sahəniz və bugünkü növbəniz cədvəldən götürüləcək.")
            st.caption("Şifrənizi unutmusunuzsa, administratora müraciət edin. Ortaq kompüterdə işinizi bitirəndə hesabdan çıxın.")


def sign_out():
    st.session_state.clear()


def profile():
    current = role()
    if current not in ROLES:
        return None
    code = st.session_state.auth_code
    if code=="admin":
        return dict(code=code,name="Admin",role=current,area="Hamısı",shift="Dəyişən")
    return next((r for r in records("person") if r["code"]==code and r["role"]==current),None)


def save(kind, code, payload, active, new, password=""):
    if role()!="Admin":
        raise ValueError("Admin girişi tələb olunur.")
    if kind=="person" and code==st.session_state.get("auth_code") and (not active or payload["role"]!="Admin"):
        raise ValueError("Öz girişinizi burada bağlaya bilməzsiniz.")
    if not code or not payload.get("name") or code.casefold() in ("admin","hamısı","unknown","none"):
        raise ValueError("Ad və unikal kod daxil edin.")
    if password and len(password)<12:
        raise ValueError("Ən azı 12 simvol tələb olunur.")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        existing = [r for r in records(kind,True) if r["code"].casefold()==code.casefold()]
        if new and existing:
            raise ValueError("Bu kod artıq mövcuddur.")
        if kind=="area" and not active and len(areas())<=2:
            raise ValueError("Ən azı bir aktiv sahə qalmalıdır.")
        if kind=="area" and not active and any(r["area"]==code for k in ("equipment","person") for r in records(k)):
            raise ValueError("Əvvəlcə bu sahədəki işçiləri və avadanlığı başqa sahəyə köçürün.")
        if kind=="person" and active and payload["area"] not in areas()[1:]:
            raise ValueError("Aktiv sahə seçin.")
        if kind=="equipment" and not active and any(i["equipment_id"]==code for i in history.open_items(None)):
            raise ValueError("Açıq məsələ olan avadanlığı arxivləşdirmək olmaz.")
        if kind=="person" and active and not password and not c.execute("SELECT 1 FROM accounts WHERE code=?",(code,)).fetchone():
            raise ValueError("Aktiv işçi üçün giriş şifrəsi yaradın (ən azı 12 simvol).")
        put(c,kind,code,payload,active)
        if kind=="person":
            if not active:
                c.execute("DELETE FROM accounts WHERE code=?",(code,))
            elif password:
                credential(c,code,password)
            elif existing and any(payload[k]!=existing[0][k] for k in ("role","area","name","shift")):
                c.execute("UPDATE accounts SET version=? WHERE code=?",(secrets.token_hex(16),code))
        log(c,"Əlavə" if new else "Dəyişiklik" if active else "Arxiv",kind+" / "+code)


def export_table(rows, key):
    if not rows:
        st.info("Bu seçimə uyğun məlumat yoxdur.")
        return
    st.dataframe(rows,hide_index=True,width="stretch")
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(rows[0].keys())
    for r in rows:
        writer.writerow(["'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")) else v for v in r.values()])
    st.download_button("CSV yüklə",out.getvalue().encode("utf-8-sig"),key+".csv","text/csv",key="download_"+key)


def editor(kind):
    rows = records(kind,True)
    people = kind=="person"
    title = {"person":"işçi","area":"sahə","equipment":"avadanlıq"}[kind]
    q = st.text_input("Axtarış",key="search_"+kind,placeholder="Ad və ya kod")
    matches = [r for r in rows if q.casefold() in str(r).casefold()]
    table = []
    for r in matches:
        data = {"Kod":r["code"],"Ad":r["name"]}
        if people:
            data.update({"Vəzifə":r["role"],"Növbə":r["shift"],"Sahə":r["area"]})
        if kind=="equipment":
            data.update({"Sahə":r["area"],"Digər adlar":", ".join(r["aliases"])})
        table.append({**data,"Vəziyyət":"Aktiv" if r["active"] else "Arxiv"})
    export_table(table,kind)
    options = {r["code"]:r for r in matches}
    selected = st.selectbox("Əlavə et və ya dəyiş",[""]+list(options),key="edit_"+kind,
                            format_func=lambda k: k+" · "+options[k]["name"] if k else "Yeni "+title)
    old = options.get(selected,{})
    with st.form("record_"+kind+selected,clear_on_submit=True):
        code = st.text_input("Kod",value=selected,disabled=bool(selected)).strip() if kind!="area" else selected
        name = st.text_input("Ad və soyad" if people else "Ad",value=old.get("name",""),disabled=kind=="area" and bool(selected)).strip()
        payload = {"name":name}
        pw = ""
        if people:
            for key,label,choices in (("role","Vəzifə",ROLES),("area","Sahə",areas()[1:]),("shift","Daimi növbə",SHIFTS+["Dəyişən"])):
                payload[key] = st.selectbox(label,choices,index=choices.index(old[key]) if old.get(key) in choices else 0)
            pw = st.text_input("Yeni giriş şifrəsi",type="password", help="Yeni hesab üçün ən azı 12 simvol tələb olunur. Boş saxlasanız, mövcud şifrə dəyişmir. Arxivləşdirmə girişi bağlayır.")
        elif kind=="equipment":
            code = code if selected else code.upper()
            payload["id"] = code
            payload["area"] = st.selectbox("Sahə",list(dict.fromkeys(areas()[1:]+[r["area"] for r in rows])),
                                           index=None,placeholder=old.get("area","Sahə seçin")) or old.get("area","")
            aliases = st.text_input("Yerli adlar və jarqon · vergüllə ayırın",value=", ".join(old.get("aliases",[])))
            payload["aliases"] = list(dict.fromkeys(x.strip() for x in aliases.split(",") if x.strip()))
        else:
            code = name
        active = st.checkbox("Aktiv",value=old.get("active",True))
        if st.form_submit_button("Yadda saxla",type="primary"):
            try:
                if kind=="equipment" and not payload["area"]:
                    raise ValueError("Sahə seçin.")
                save(kind,code,payload,active,not selected,pw if active else "")
                st.session_state["notice"]="Yadda saxlanıldı · "+code
                st.rerun()
            except ValueError as e:
                st.error(str(e))


def assignment(person, day):
    return next((r["shift"] for r in records("roster") if r["code"]==day.isoformat()+"/"+person["code"]),person["shift"])


def roster(admin):
    day = st.date_input("İş günü",key="workday",format="DD.MM.YYYY") or dt.date.today()
    people = records("person")
    if not people:
        st.info("İşçilər bölməsində ilk işçini əlavə edin.")
        return
    if admin:
        with st.form("plan"):
            by_code = {r["code"]:r["name"] for r in people}
            chosen = st.multiselect("İşçilər",list(by_code),format_func=lambda k:by_code[k]+" · "+k)
            shift = st.radio("Təyinat",SHIFTS+["İstirahət","Daimi cədvəl"],horizontal=True)
            if st.form_submit_button("Cədvəli yenilə") and chosen and role()=="Admin":
                with db() as c:
                    for code in chosen:
                        key = day.isoformat()+"/"+code
                        put(c,"roster",key,{"shift":shift},shift!="Daimi cədvəl")
                        log(c,shift,key)
                st.success("Növbə cədvəli yeniləndi.")
    entries = [s for s in history.load() if s["date"]==day.strftime("%d.%m.%Y")]
    result = []
    for p in people:
        sh = assignment(p,day)
        given = [s for s in entries if s.get("employee_id")==p["code"] or
                 (not s.get("employee_id") and s.get("handed_over_by")==p["name"] and sum(x["name"]==p["name"] for x in people)==1)]
        result.append({"İşçi":p["name"],"Kod":p["code"],"Sahə":p["area"],"Növbə":sh,
                       "Təhvil sayı":len(given),"Təsdiq":sum(bool(s.get("receipt")) for s in given)})
    for col,sh in zip(st.columns(3),SHIFTS+["İstirahət"]):
        col.metric(sh,sum(r["Növbə"]==sh for r in result))
    export_table(result,"roster")


def reports():
    shifts = history.load()
    a,b,c = st.columns(3)
    start = a.date_input("Başlanğıc",dt.date.today()-dt.timedelta(days=30),key="report_start")
    end = b.date_input("Son tarix",key="report_end")
    area = c.selectbox("Sahə",areas(),key="report_area")
    rows = []
    for s in reversed(shifts):
        day = dt.datetime.strptime(s["date"],"%d.%m.%Y").date()
        if not start or not end or not start<=day<=end or area!="Hamısı" and s.get("area")!=area:
            continue
        rows.append({"Tarix":s["date"],"Növbə":s["shift"],"Sahə":s.get("area","Hamısı"),"Təhvil verən":s.get("handed_over_by",""),
                     "Təhvil alan":s.get("received_by",""),"Təsdiq":(s.get("receipt") or {}).get("time","Gözləyir"),
                     "Bənd":len(s["items"]),"Kritik":sum(i["priority"]=="critical" for i in s["items"])})
    export_table(rows,"report")


def panel():
    current = role()
    if not current:
        access()
        return
    if st.session_state.get("notice"):
        st.success(st.session_state.pop("notice"))
    choices = ["Növbə cədvəli","Hesabatlar"] if current=="Nəzarətçi" else []
    if current=="Admin":
        choices = ["İşçilər","Növbə cədvəli","Sahələr","Avadanlıq","Hesabatlar","Əməliyyat jurnalı"]
    choices.append("Hesabım")
    mode = st.radio("Bölmə",choices,horizontal=True,label_visibility="collapsed") if len(choices)>1 else "Hesabım"
    if mode=="Növbə cədvəli":
        roster(current=="Admin")
    elif mode=="Hesabatlar":
        reports()
    elif mode=="Əməliyyat jurnalı":
        with db() as c:
            export_table([dict(r) for r in c.execute("SELECT at AS Tarix,actor AS İstifadəçi,action AS Əməliyyat,target AS Obyekt FROM audit ORDER BY rowid DESC LIMIT 500")],"audit")
    elif mode=="Hesabım":
        code = st.session_state.auth_code
        for p in records("person"):
            if p["code"]==code:
                st.write(p["name"],p["area"],"· Bu gün:",assignment(p,dt.date.today()))
        with st.form("password",clear_on_submit=True):
            new = st.text_input("Yeni şifrə",type="password")
            repeat = st.text_input("Təkrar",type="password")
            if st.form_submit_button("Şifrəni dəyiş"):
                if new!=repeat or len(new)<12:
                    st.error("Eyni şifrəni iki dəfə yazın. Ən azı 12 simvol tələb olunur.")
                else:
                    with db() as c:
                        credential(c,code,new)
                        log(c,"Şifrə dəyişdi",code)
                    st.rerun()
    elif current=="Admin":
        editor({"İşçilər":"person","Sahələr":"area","Avadanlıq":"equipment"}[mode])



def work_shift(person,now=None):
    """Night shifts belong to their start date until 08:00 local time."""
    now=now or dt.datetime.now()
    day=now.date()
    yesterday=day-dt.timedelta(days=1)
    if now.hour<8 and assignment(person,yesterday)=="Gecə":
        return yesterday,"Gecə"
    return day,assignment(person,day)
