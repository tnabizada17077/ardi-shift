"""LLM client. Provider and key come from .env, never hardcoded.

.env keys:
  LLM_PROVIDER = openai | anthropic | gemini
  LLM_MODEL    = optional, overrides the default model
  OPENAI_API_KEY / ANTHROPIC_API_KEY / GEMINI_API_KEY
"""
from contextvars import ContextVar
import json
import os
import re

from dotenv import load_dotenv

load_dotenv()

PROVIDER = os.getenv("LLM_PROVIDER", "openai").strip().lower()

DEFAULT_MODELS = {
    "openai": "gpt-4.1",
    "anthropic": "claude-sonnet-5-5",
    "gemini": "gemini-3.1-flash-lite",
}
MODEL = (os.getenv("LLM_MODEL") or DEFAULT_MODELS.get(PROVIDER, "")).strip()

KEY_NAMES = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
}


# Per-agent models (Gemini only) -- the ONE place to change them.
# Light/fast model for simple agents, stronger model for extraction and the summary.
# Other providers use MODEL for every agent.
AGENT_MODELS = { 
    "koordinator": "gemini-3.1-flash-lite",
    "checker": "gemini-3.1-flash-lite",
    "extractor": "gemini-3.1-flash-lite",
    "writer": "gemini-3.1-flash-lite",
    "qa": "gemini-3.1-flash-lite",
    "auditor": "gemini-3.1-flash-lite-preview",
    "analyst": "gemini-3.1-flash-lite-preview",   # separate quota from the agents above
    "briefing": "gemini-3.1-flash-lite-preview",
    "listener": "gemini-3.1-flash-lite",  # speech-to-text; always Gemini, whatever LLM_PROVIDER is
}
# On 429 (quota) / 503 (overloaded) / 404 (retired): try the next model in this list.
FALLBACK_MODELS = ["gemini-3.1-flash-lite", "gemini-3.1-flash-lite-preview", "gemini-3-flash-preview",
                   "gemini-3.5-flash", "gemini-flash-latest"]

REQUEST_TIMEOUT_S = 45
RETRIES_ON_TIMEOUT = 1  # one automatic retry on timeout / temporary server error, then the caller's fallback


def model_for(agent: str | None) -> str:
    if PROVIDER == "gemini" and agent in AGENT_MODELS and not (os.getenv("LLM_MODEL_FORCE") or os.getenv("LLM_MODEL","").strip()):
        return AGENT_MODELS[agent]
    return MODEL


def _is_transient(e: Exception) -> bool:
    msg = f"{type(e).__name__} {e}".lower()
    return any(w in msg for w in ("timeout", "timed out", "deadline", "503", "unavailable", "429", "resource_exhausted", "500 internal"))


class LLMError(Exception):
    pass


def _api_key() -> str:
    if PROVIDER not in KEY_NAMES:
        raise LLMError(f"LLM_PROVIDER yanlışdır: '{PROVIDER}'. openai, anthropic və ya gemini yazın.")
    key = os.getenv(KEY_NAMES[PROVIDER], "").strip()
    if not key:
        raise LLMError(f".env faylında {KEY_NAMES[PROVIDER]} tapılmadı.")
    return key


def _is_quota(e: Exception) -> bool:
    msg = f"{e}".lower()
    return any(w in msg for w in ("429", "resource_exhausted", "503", "unavailable", "404", "not_found"))


def _next_models(model: str) -> list:
    """Fallback order after `model` (Gemini only)."""
    return [m for m in FALLBACK_MODELS if m != model] if PROVIDER == "gemini" else []


# Isolate the route actually used by each concurrent extractor request.
extractor_route = ContextVar("extractor_route", default=None)


def _routed_chat(system, user, temperature, json_mode, model, agent):
    reply = _chat_once(system, user, temperature, json_mode, model)
    if agent == "extractor":
        extractor_route.set(PROVIDER+" / "+model)
    return reply


def chat(system: str, user: str, temperature: float = 0.0, json_mode: bool = False, agent: str | None = None) -> str:
    """Send one system + user message, return the model's text.
    On quota/overload, try the next fallback model; one retry on timeout."""
    model = model_for(agent)
    tries = [model] + _next_models(model)
    last = None
    for k, m in enumerate(tries):
        try:
            return _routed_chat(system, user, temperature, json_mode, m, agent)
        except LLMError as e:
            last = e
            if _is_quota(e.__cause__ or e) and k < len(tries) - 1:
                continue  # next model in the fallback list
            if RETRIES_ON_TIMEOUT and k == 0 and _is_transient(e.__cause__ or e):  # plain timeout: one retry, same model
                try:
                    return _routed_chat(system, user, temperature, json_mode, m, agent)
                except LLMError as e2:
                    last = e2
            raise last
    raise last


def _chat_once(system: str, user: str, temperature: float, json_mode: bool, MODEL: str) -> str:
    key = _api_key()
    try:
        if PROVIDER == "openai":
            from openai import OpenAI

            client = OpenAI(api_key=key, timeout=REQUEST_TIMEOUT_S, max_retries=0)
            kwargs = {}
            if json_mode:
                kwargs["response_format"] = {"type": "json_object"}
            resp = client.chat.completions.create(
                model=MODEL,
                temperature=temperature,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                **kwargs,
            )
            return resp.choices[0].message.content or ""

        if PROVIDER == "anthropic":
            import anthropic

            client = anthropic.Anthropic(api_key=key, timeout=REQUEST_TIMEOUT_S, max_retries=0)
            resp = client.messages.create(
                model=MODEL,
                max_tokens=4096,
                temperature=temperature,
                system=system,
                messages=[{"role": "user", "content": user}],
            )
            return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")

        if PROVIDER == "gemini":
            from google import genai
            from google.genai import types

            client = genai.Client(
                api_key=key,
                # 45s per request, no hidden SDK retries (we retry once ourselves in chat()).
                http_options=types.HttpOptions(
                    timeout=REQUEST_TIMEOUT_S * 1000,
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )
            config = types.GenerateContentConfig(
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                system_instruction=system,
                temperature=temperature,
                response_mime_type="application/json" if json_mode else "text/plain",
            )
            resp = client.models.generate_content(model=MODEL, contents=user, config=config)
            return resp.text or ""
    except LLMError:
        raise
    except Exception as e:  # network, auth, model name, etc.
        raise LLMError(f"{PROVIDER} / {MODEL} xətası ({type(e).__name__})") from e

    raise LLMError(f"Naməlum provayder: {PROVIDER}")


def transcribe(audio: bytes, mime_type: str, prompt: str, model: str | None = None) -> str:
    """Speech-to-text, always via Gemini (needs GEMINI_API_KEY), whatever LLM_PROVIDER is."""
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise LLMError(".env faylında GEMINI_API_KEY tapılmadı (səs üçün lazımdır).")
    model = model or AGENT_MODELS.get("listener") or DEFAULT_MODELS["gemini"]
    try:
        return _transcribe_once(audio, mime_type, prompt, model, key)
    except LLMError as e:
        for m in [x for x in FALLBACK_MODELS if x != model]:
            if not _is_quota(e.__cause__ or e):
                raise
            try:
                return _transcribe_once(audio, mime_type, prompt, m, key)
            except LLMError as e2:
                e = e2
        raise e


def _transcribe_once(audio: bytes, mime_type: str, prompt: str, model: str, key: str) -> str:
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(
            api_key=key,
            http_options=types.HttpOptions(timeout=60_000, retry_options=types.HttpRetryOptions(attempts=1)),
        )
        resp = client.models.generate_content(
            model=model,
            contents=[types.Part.from_bytes(data=audio, mime_type=mime_type), prompt],
            config=types.GenerateContentConfig(
                temperature=0.0,
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            ),
        )
        return (resp.text or "").strip()
    except Exception as e:
        raise LLMError(f"Səsin mətnə çevrilməsi alınmadı ({model}, {type(e).__name__})") from e


def parse_json(text: str) -> dict:
    """Parse JSON from model output; tolerates ```json fences and text around it."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            return json.loads(text[start : end + 1])
        raise
