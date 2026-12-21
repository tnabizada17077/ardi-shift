"""Koordinator (lead agent): classifies user input intent; routing is done in code."""
import json

import llm

INTENTS = {"new_note", "answer", "question_about_history"}

SYSTEM_PROMPT = """You are the Koordinator, the lead agent of a factory shift handover system in Azerbaijan. You receive the user's latest input (Azerbaijani, may be mixed with Russian) and the current state of the system. Classify the intent:
- "new_note": a shift note describing equipment, faults, repairs or tasks for a new handover.
- "answer": the user is answering the follow-up questions the Checker asked about the current handover (adds or corrects details).
- "question_about_history": the user asks about past shifts or earlier problems (e.g. "dünən pres 2-də nə olmuşdu?").
If questions are pending and the input plausibly answers them, prefer "answer".
Output ONLY JSON: {"intent": "new_note" | "answer" | "question_about_history", "reason": "<short Azerbaijani>"}"""


def classify(user_input: str, handover_in_progress: bool, pending_questions: list) -> dict:
    """Return {"intent", "reason", "fallback": bool}. Never raises on bad model output."""
    state = {
        "handover_in_progress": handover_in_progress,
        "pending_checker_questions": [q.get("question", "") for q in pending_questions],
    }
    user_msg = "STATE:\n" + json.dumps(state, ensure_ascii=False) + "\n\nUSER INPUT:\n" + user_input.strip()
    # Fallback: "answer" only while Checker questions are pending; otherwise treat input as a new note.
    fallback_intent = "answer" if pending_questions else "new_note"
    try:
        data = llm.parse_json(llm.chat(SYSTEM_PROMPT, user_msg, temperature=0.0, json_mode=True, agent="koordinator"))
        intent = str(data.get("intent", "")).strip()
        if intent not in INTENTS:
            raise ValueError(f"invalid intent: {intent!r}")
        # Guardrail: "answer" makes no sense without a handover in progress.
        if intent == "answer" and not handover_in_progress:
            return {"intent": "new_note", "reason": "Aktiv təhvil yoxdur, yeni qeyd kimi qəbul edildi", "fallback": True}
        return {"intent": intent, "reason": str(data.get("reason", "")).strip(), "fallback": False}
    except (ValueError, json.JSONDecodeError, AttributeError):
        return {"intent": fallback_intent, "reason": "Model cavabı etibarsız idi; standart qayda tətbiq edildi", "fallback": True}
    except llm.LLMError:
        # Timeout / network: never stop the flow at the Koordinator.
        return {"intent": fallback_intent, "reason": "Model cavab vermədi (vaxt bitdi); standart qayda tətbiq edildi", "fallback": True}
