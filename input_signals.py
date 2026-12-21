"""Input characteristics are measured before extraction. Never persist note text here."""
import re
from statistics import mean, median

def features(note, equipment):
    text = note.casefold()
    aliases = [str(a).strip().casefold() for e in equipment
               for a in [e["id"],e["name"],*e.get("aliases",[])] if str(a).strip()]
    found = any(re.search(r"(?<!\w)"+re.escape(a)+r"(?!\w)",text) for a in aliases)
    return {"words":len(text.split()),"cyrillic":bool(re.search("[а-яё]",text)),"no_alias":not found}


def input_report(rows, window, threshold):
    valid = [r for r in rows if r.get("input")]
    if len(valid)<window*2:
        return [],[],len(valid)
    earlier, recent = valid[-2*window:-window],valid[-window:]
    table,alerts=[],[]
    for key,name in [("cyrillic","Kiril hərfli qeydlər"),("no_alias","Lüğətə uyğun ad tapılmadı")]:
        a,b = [100*mean(r["input"][key] for r in group) for group in (earlier,recent)]
        delta=round(b-a,2)
        table.append({"Giriş siqnalı":name,"Əvvəlki %":round(a,2),"Son %":round(b,2),"Fərq":delta})
        if abs(delta)>=threshold:
            alerts.append(f"{name} {delta:+g} faiz bəndi")
    return table,alerts,len(valid)


def render(st, rows, table, total, size, threshold):
    st.subheader("Giriş məlumatlarında dəyişiklik")
    st.caption("İlk qeyddə kiril hərfləri və avadanlıq lüğətinə dəqiq uyğunluq ölçülür. Dil, termin və ya lüğət dəyişikliyi modelin səhv etdiyini göstərmir.")
    if table:
        st.dataframe(table,hide_index=True,width="stretch")
        recent=[r for r in rows if r.get("input")][-size:]
        a,b=st.columns(2)
        a.metric("Son dövr · median söz sayı",median(r["input"]["words"] for r in recent))
        times=[r["extract_s"] for r in recent if r.get("extract_s") is not None]
        if times:
            b.metric("Son çıxarış · median vaxt",f"{median(times):.2f} s")
    else:
        st.progress(min(1,total/(2*size)),text=f"Giriş məlumatı olan təhvil · {total} / {2*size}")
    with st.expander("İnteraktiv nümunə · Sintetik qeydlər"):
        st.caption("10 qeyddən 2-si kiril hərflidir. Cari dövrü dəyişin. Bu sınaq bazaya yazılmır və API çağırmır.")
        count=st.slider("Yeni 10 qeyddə kiril hərfli qeyd sayı",0,10,6,key="script_mix")
        equipment=[dict(id="P-3",name="Nasos")]
        def group(n):
            return [{"input":features("P-3 шум" if i<n else "P-3 səs",equipment)} for i in range(10)]
        sample, notices,_=input_report(group(2)+group(count),10,threshold)
        st.dataframe(sample,hide_index=True,width="stretch")
        if notices:
            st.warning("Nümunə · "+" · ".join(notices))
        else:
            st.success("Nümunə · Dəyişiklik həddən aşağıdır.")
    with st.expander("Agentlər hansı məlumatları görür?"):
        st.write("Koordinator əvvəlcə sorğunun növünü müəyyən edir. Yalnız seçilmiş marşrut işləyir.")
        st.dataframe([
            {"Agent":"Extractor","Kontekst":"Qeyd, avadanlıq lüğəti, açıq bəndlərin seçilmiş sahələri"},
            {"Agent":"Auditor","Kontekst":"İşçinin qeydi və yoxlanılacaq faktlar. Digər agentlərin əsaslandırması daxil edilmir."},
            {"Agent":"Q&A","Kontekst":"İcazəli tarixçədən ən çox 24 bənd. Mənbə kodları cavabdan əvvəl yoxlanılır."},
            {"Agent":"Brifinq","Kontekst":"Seçilmiş sahə üzrə açıq bəndlər və son təhlil"}],hide_index=True,width="stretch")

