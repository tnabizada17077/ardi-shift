"""Q&A agent: answers questions about past shifts ONLY from the shift history (SQLite), with citations."""
import json

import history
import llm

SYSTEM_PROMPT = """You are the Q&A agent of a factory shift handover system in Azerbaijan. You receive a worker's question and the shift history (JSON). Answer ONLY from this history; never guess or add outside knowledge. Match equipment by id, name or alias (Azerbaijani, Russian, slang). "followed_up_later" shows whether a later shift item continued or closed the item. Answer in short, clear Azerbaijani (1-4 sentences) and cite the source in the text like "(01.12.2026 Gecə növbəsi, ITM-0004)". If the history does not contain the answer, set found=false.
Output ONLY JSON: {"found": true|false, "answer": "<Azerbaijani>", "sources": [{"item_id": "ITM-....", "shift": "<date shift>"}]}"""

NO_DATA = "Məlumat yoxdur."


def select_context(question, shifts, equipment, limit=24):
    """Rank within the authorized area. Restrict explicit asset and item queries."""
    import re
    q = question.casefold()
    def matches(key):
        return bool(re.search(r"(?<!\w)"+re.escape(key.casefold())+r"(?!\w)",q))
    assets={e["id"] for e in equipment if matches(e["id"])}
    ids=set(re.findall(r"\bitm-\d+\b",q))
    terms=set(re.findall(r"\w{3,}",q))
    ranked=[]
    for idx,s in enumerate(shifts):
        for item in s["items"]:
            if ids and item["id"].casefold() not in ids:
                continue
            if assets and item["equipment_id"] not in assets:
                continue
            text=" ".join(str(x) for x in [s["shift"],*item.values()]).casefold()
            overlap=sum(t in text for t in terms)
            ranked.append((overlap,idx,item))
    ranked.sort(key=lambda x:x[:2],reverse=True)
    groups={}
    for _,idx,item in ranked[:limit]:
        s=shifts[idx]
        target=groups.setdefault(idx,{"shift":s["shift"],"area":s["area"],"items":[]})
        target["items"].append(item)
    return list(groups.values()),len(ranked)>limit



def answer(question: str, equipment: list, area=None) -> dict:
    """Return {"found", "answer", "sources"}. Sources are checked against history in code."""
    data, truncated = select_context(question,history.for_qa(area),equipment)
    if not data:
        return {"found": False, "answer": NO_DATA + " Uyğun bənd tapılmadı.", "sources": []}
    valid = {it["id"]: s["shift"] for s in data for it in s["items"]}
    eq = [{"id": e["id"], "name": e["name"], "aliases": e.get("aliases", [])} for e in equipment if e["id"] in {it["equipment_id"] for row in data for it in row["items"]}]
    user_msg = ("EQUIPMENT LIST:\n" + json.dumps(eq, ensure_ascii=False) + "\n\nSHIFT HISTORY:\n"
                + json.dumps(data, ensure_ascii=False) + "\n\nQUESTION:\n" + question.strip())
    try:
        out = llm.parse_json(llm.chat(SYSTEM_PROMPT, user_msg, temperature=0.0, json_mode=True, agent="qa"))
    except (ValueError, json.JSONDecodeError):
        return {"found": False, "answer": NO_DATA, "sources": []}
    if not isinstance(out, dict) or not isinstance(out.get("sources"),list):
        return {"found":False,"answer":NO_DATA,"sources":[]}
    sources = [{"item_id": s["item_id"], "shift": valid[s["item_id"]]}
               for s in out.get("sources", []) if isinstance(s, dict) and isinstance(s.get("item_id"),str) and s["item_id"] in valid]
    text = str(out.get("answer", "")).strip()
    # Guardrail: an answer must be backed by at least one real history item.
    import re
    cited=set(re.findall(r"\bITM-\d+\b",text.upper()))
    if (out.get("found") is not True or not sources or not text or len(sources)!=len(out["sources"])
            or cited-{s["item_id"] for s in sources}):
        return {"found": False, "answer": NO_DATA, "sources": []}
    if truncated:
        text += " (Yalnız 24 uyğun bənd nəzərdən keçirilib.)"
    return {"found": True, "answer": text, "sources": sources}
