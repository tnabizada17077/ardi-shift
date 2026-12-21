"""Listener agent: worker's voice note -> transcript (Gemini). The worker edits it before sending."""
import json
from pathlib import Path

import llm

EQUIPMENT_PATH = Path(__file__).parent.parent / "data" / "equipment.json"

BASE_PROMPT = ("Transcribe this factory worker's voice note exactly as spoken. It is Azerbaijani, often mixed with "
               "Russian technical words. Write Russian words in Latin script as the worker would type them. "
               "Output only the transcript.")
GLOSSARY = ["podşipnik", "şlanq", "xomut", "salnik", "nasos", "pres", "kompressor", "konveyer", "klapan", "mufta",
            "natyajka", "svarka", "oşibka", "restart", "ara-sıra", "val", "rolik", "lent", "datçik", "rele", "predoxranitel"]


def build_prompt(equipment=None) -> str:
    try:
        if equipment is None:
            with open(EQUIPMENT_PATH, encoding="utf-8") as f:
                equipment = json.load(f)
        eq_lines = "\n".join(f"- {e['name']} ({e['id']}): {', '.join(e.get('aliases', []))}" for e in equipment)
    except (OSError, json.JSONDecodeError, KeyError):
        eq_lines = "(not available)"
    return (BASE_PROMPT
            + "\n\nVocabulary hints. Equipment in this factory (name (id): aliases):\n" + eq_lines
            + "\nCommon factory words: " + ", ".join(GLOSSARY) + "."
            + "\nPrefer these spellings when the audio matches them. Numbers after equipment names are equipment "
              "numbers (e.g. 'nasos üçdə' = pump 3)."
            + "\nNever replace or 'correct' the worker's words with an equipment name they did not say. Vague phrases "
              "like 'o böyük maşın' must stay exactly as spoken. Vocabulary hints are only for spelling words that "
              "were actually said.")


def transcribe(audio: bytes, mime_type: str = "audio/wav", model: str | None = None, equipment=None) -> str:
    text = llm.transcribe(audio, mime_type or "audio/wav", build_prompt(equipment), model=model)
    if not text:
        raise llm.LLMError("Səs tanınmadı (boş nəticə). Yenidən yazın və ya mətnlə daxil edin.")
    return text
