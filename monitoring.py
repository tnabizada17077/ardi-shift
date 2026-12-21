"""Observe operational proxies separately from labelled extractor accuracy."""
import datetime as dt
import hashlib
import json
import re
from evaluation import pair
import time

import streamlit as st
import history
import input_signals
import llm
import operations as ops

ROOT = ops.ROOT
TESTS = ROOT / "tests"
SCORES = {"Avadanlıq uyğunluğu":"equipment_id","Status uyğunluğu":"status","safe_to_run uyğunluğu":"safe_to_run",
          "Təxmin əvəzinə 'unknown'":"unknown","Bənd sayı düzgün (qeyd üzrə)":"count","Köhnə məsələ ilə keçid":"link"}


def cases(extended=False):
    files = ["eval_set.json"] + (["eval_extended.json"] if extended else [])
    return [c for file in files for c in json.loads((TESTS/file).read_text(encoding="utf8"))["cases"]]


def fingerprint(equipment):
    raw = (ROOT/"agents/extractor.py").read_bytes() + (ROOT/"evaluation.py").read_bytes() + (ROOT/"monitoring.py").read_bytes()
    return hashlib.sha256(raw+json.dumps(equipment,sort_keys=True).encode()).hexdigest()[:16]


def suite_id(batch):
    return hashlib.sha256(json.dumps(batch,sort_keys=True).encode()).hexdigest()[:16]


def model():
    return llm.PROVIDER+" / "+llm.model_for("extractor")


def snapshot(items,audit,rounds):
    return {"model":model(),"n":len(items),"unknown":sum(i.get("equipment_id")=="unknown" for i in items),
            "uncertain":sum(i.get("confidence")=="low" for i in items),
            "unsupported":audit.get("counts",{}).get("UNSUPPORTED",0) if audit["ok"] else 0,
            "failed":int(not audit["ok"]),"rounds":rounds}


def rates(rows):
    n = sum(r["n"] for r in rows)
    return {"Naməlum avadanlıq":100*sum(r["unknown"] for r in rows)/n if n else None,
            "Aşağı etibar":100*sum(r["uncertain"] for r in rows)/n if n else None,
            "Dəstəklənməyən fakt olan təhvil":100*sum(r["unsupported"]>0 for r in rows)/(len(rows)-sum(r["failed"] for r in rows)) if any(not r["failed"] for r in rows) else None,
            "Auditor xətası":100*sum(r["failed"] for r in rows)/len(rows) if rows else None}


def evaluate(cases, equipment, progress, *, predict=None, pause=4):
    from agents.extractor import extract
    predict = predict or extract
    counts = {key:[] for key in SCORES.values()}
    misses = []
    routes = set()
    for j,case in enumerate(cases):
        if j:
            time.sleep(pause)
        llm.extractor_route.set(None)
        predicted = predict(case["note"],equipment,case.get("open_items",[]),start_id=1)["items"]
        routes.add(llm.extractor_route.get() or "unrecorded")
        correct = len(predicted)==len(case["expected"])
        counts["count"].append(correct)
        if not correct:
            misses.append(case["id"]+" · bənd sayı")
        for expected,item in pair(case["expected"],predicted):
            item = item or {}
            fields = ["equipment_id","status","safe_to_run"]
            if "related_open_item_id" in expected:
                fields.append("related_open_item_id")
            for field,unknown in [(k,False) for k in fields]+[(k,True) for k in expected["unknown_fields"]]:
                ok = item.get(field)==("unknown" if unknown else expected[field])
                counts["unknown" if unknown else "link" if field=="related_open_item_id" else field].append(ok)
                if not ok:
                    misses.append(case["id"]+" · "+field)
        progress((j+1)/len(cases))
    scores = {label:round(100*sum(counts[k])/len(counts[k]),2) for label,k in SCORES.items() if counts[k]}
    return {"scores":scores,"misses":misses,"routes":sorted(routes),"suite":suite_id(cases),"n":len(cases)}


def panel():
    admin = ops.role()=="Admin"
    rows = [s["quality"] for s in history.load() if s.get("quality")]
    with ops.db() as c:
        runs = [dict(r) for r in c.execute("SELECT * FROM evaluations ORDER BY id DESC")]
        cfg = dict(c.execute("SELECT key,value FROM config"))
    size = int(cfg.get("window",10))
    threshold = int(cfg.get("threshold",5))
    equipment = ops.equipment()
    version = fingerprint(equipment)
    historical = json.loads((TESTS/"eval_results.json").read_text(encoding="utf8"))["report"]
    base = {k:float(re.match(r"[\d.]+",v).group()) for k,v in historical.items() if "%" in v}
    ref = next((r for r in runs if str(r["id"])==cfg.get("reference")),None)
    if ref:
        base = json.loads(ref["payload"])["scores"]
    latest = runs[0] if runs else None
    payload = json.loads(latest["payload"]) if latest else {}
    current = latest and latest["version"]==version and latest["model"]==model() and payload.get("routes")==[model()] and payload.get("suite") in (suite_id(cases()),suite_id(cases(True)))
    reference_suite = json.loads(ref["payload"]).get("suite") if ref else None
    comparable = bool(ref and latest and reference_suite and reference_suite==payload.get("suite"))
    if latest and payload.get("n"):
        st.caption(f"Son qiymətləndirmə · {payload['n']} qeyd")
    if latest and payload.get("routes"):
        st.caption("Sınaqda cavab verən model marşrutları · "+", ".join(payload["routes"]))
    if latest and payload.get("routes")!=[latest["model"]]:
        st.warning("Sınaqda ehtiyat və ya naməlum model işləyib. Dəyişikliyi tək bir modelə aid etməyin.")
    if latest and not comparable:
        st.caption("Baza və son sınağın eyni test dəstindən olduğu təsdiqlənməyib. Ballar məlumat üçündür. Müqayisə üçün versiyalı baza seçin.")
    inputs, alerts, total = input_signals.input_report(rows,size,threshold)
    compare = []
    if len(rows)>=size*2:
        before, after = rates(rows[-2*size:-size]), rates(rows[-size:])
        for key,old in before.items():
            new = after[key]
            if old is None or new is None:
                continue
            change = new-old
            if change>=threshold:
                alerts.append(f"{key} +{change:.1f} faiz bəndi")
            compare.append({"Siqnal":key,"Əvvəlki %":round(old,1),"Son %":round(new,1),"Fərq":round(change,1)})
    fallback_count=sum(bool(r.get("route")) and r["route"]!=r.get("model") for r in rows[-size:])
    if fallback_count:
        alerts.append(f"Son dövrdə ehtiyat modelə keçid olan təhvil sayı · {fallback_count}")
    tests = []
    for key,value in base.items():
        score = payload.get("scores",{}).get(key)
        if comparable and score is not None and value-score>=threshold:
            alerts.append(f"{key} −{value-score:.1f} faiz bəndi")
        tests.append({"Meyar":key,"Baza %":value,"Son test %":score if score is not None else "—","Fərq":round(score-value,2) if comparable and score is not None else "—"})
    for col,label,val in zip(st.columns(3),["İzlənən təhvil","Test sayı","Xəbərdarlıq"],[len(rows),len(runs),len(alerts)]):
        col.metric(label,val)
    st.caption(f"Seçilmiş Extractor modeli · {model()} · Konfiqurasiya {version} · Hədd {threshold} faiz bəndi")
    timings = sorted(r["processing_s"] for r in rows[-size:] if "processing_s" in r)
    if timings:
        import statistics
        st.caption(f"Emal müddəti · median {statistics.median(timings):.1f} s · {len(timings)} təhvil · cavab gözləmə vaxtı çıxılıb")
    if alerts:
        st.warning("Yoxlama tələb olunur\n\n"+"\n\n".join(alerts))
    if latest and not ref:
        st.info("İlk yoxlanılmış nəticəni Monitorinq parametrlərində baza kimi seçin.")
    if not current:
        st.info("Cari model, test dəsti və avadanlıq siyahısı üçün yenilənmiş test lazımdır." if latest else "Cari model hələ sınaqdan keçirilməyib. Baza əvvəlki test faylından götürülüb.")
    input_signals.render(st,rows,inputs,total,size,threshold)
    st.subheader("Modelin çıxış siqnalları")
    st.caption("Son iki dövr müqayisə edilir. Bu siqnallar məlumatın dəyişməsindən də yarana bilər və təkbaşına model xətasını sübut etmir.")
    if compare:
        st.dataframe(compare,width="stretch",hide_index=True)
    else:
        st.progress(min(1.,len(rows)/(2*size)),text=f"Müqayisə üçün {len(rows)} / {2*size} təhvil")
    if len(rows)>=size:
        with st.expander("Göstəricilərin dinamikası"):
            trend = [rates(rows[k-size:k]) for k in range(size,len(rows)+1)]
            st.line_chart(trend,y_label="Faiz",x_label="Dövr",height=240)
    st.subheader("Etiketlənmiş qeydlərlə sınaq")
    st.caption("Baza: "+(ref["at"] if ref else "tests/eval_results.json · tarixi nəticə")+
               (" · Son test: "+latest["at"]+" · "+latest["model"] if latest else ""))
    st.dataframe(tests,width="stretch",hide_index=True)
    if payload.get("misses"):
        with st.expander("Uyğunsuzluqlar"):
            st.text("\n".join(payload["misses"]))
    if runs:
        ops.export_table([{"Tarix":r["at"],"Model":r["model"],"Versiya":r["version"],**json.loads(r["payload"])["scores"]} for r in runs],"quality")
    if not admin:
        st.caption("Testi başlatmaq və həddi dəyişmək üçün Admin bölməsində daxil olun.")
        return
    with st.expander("Monitorinq parametrləri"):
        with st.form("threshold"):
            window = st.number_input("Bir dövrdə təhvil sayı",2,500,size)
            limit = st.number_input("Xəbərdarlıq həddi · faiz bəndi",1,100,threshold)
            options = {"":"İlkin test faylı",**{str(r["id"]):r["at"]+" · "+r["model"]+" · "+str(json.loads(r["payload"]).get("n","?")) for r in runs}}
            reference = st.selectbox("Baza",list(options),index=list(options).index(cfg.get("reference","")),format_func=options.get)
            if st.form_submit_button("Parametrləri saxla"):
                with ops.db() as c:
                    c.executemany("INSERT OR REPLACE INTO config VALUES(?,?)",[("threshold",str(limit)),("window",str(window)),("reference",reference)])
                    ops.log(c,"Monitorinq",f"{window} / {limit} / {reference}")
                st.rerun()
    batch = cases(st.checkbox("Geniş sınaq dəsti · 52 qeyd"))
    with st.form("evaluate_"+str(len(batch)),clear_on_submit=True):
        ok = st.checkbox(f"{len(batch)} test qeydi və avadanlıq siyahısı provayderə göndəriləcək. API xərci yarana bilər.")
        if st.form_submit_button("Testi başlat",type="primary"):
            if not ok:
                st.warning("Başlamaq üçün şərti təsdiqləyin.")
            else:
                progress = st.progress(0)
                try:
                    result = evaluate(batch,equipment,progress.progress)
                except Exception as exc:
                    st.error(f"Test tamamlanmadı ({type(exc).__name__}). Natamam nəticə müqayisəyə daxil edilmədi.")
                else:
                    with ops.db() as c:
                        c.execute("INSERT INTO evaluations(at,model,version,payload) VALUES(?,?,?,?)",
                                  (dt.datetime.now().isoformat(timespec="seconds"),model(),version,json.dumps(result)))
                        ops.log(c,"Test",version)
                    st.rerun()

