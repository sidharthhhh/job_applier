"""
engine/ai/providers/openai_api.py
OpenAI / ChatGPT (chat completions REST API): call() and status().
Named openai_api so it can never be mistaken for the `openai` package.
"""

import urllib.parse

from engine.core.config import Config
from engine.ai.providers.transport import SESSION, ProviderRateState, chat_completion_text, post_with_rate_limit

from engine.core.log import get_logger

log = get_logger(__name__)


STATE = ProviderRateState("OpenAI", pacing_sec=1.0)


_REASONING_PREFIXES = ("gpt-5", "o1", "o3", "o4")


def call(prompt: str, max_tokens: int = 600, temperature: float = 0.7, retries: int = 3) -> str | None:
    """Call the OpenAI (ChatGPT) Chat Completions API with OPENAI_API_KEY."""
    api_key = Config.OPENAI_API_KEY
    if not api_key:
        if not STATE.circuit_open:
            log.info("[OpenAI] OPENAI_API_KEY is not configured")
            STATE.circuit_open = True
        return None

    model = Config.OPENAI_MODEL
    payload: dict = {"model": model, "messages": [{"role": "user", "content": prompt}]}
    if model.lower().startswith(_REASONING_PREFIXES):
        # reasoning models: fixed sampling, and hidden reasoning tokens count toward the completion limit
        payload["max_completion_tokens"] = max(max_tokens, 4000)
    else:
        payload["max_completion_tokens"] = max_tokens
        payload["temperature"] = temperature
    return post_with_rate_limit(
        STATE,
        url=f"{Config.OPENAI_BASE_URL}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        payload=payload,
        model_label=f"OpenAI:{model}",
        extract_fn=chat_completion_text,   # same chat/completions response shape
        retries=retries,
    )


def status() -> dict:
    """OpenAI readiness via GET /models (no tokens spent)."""
    model_id = Config.OPENAI_MODEL
    base = {"provider": "openai", "configured_model": model_id, "available_models": []}
    if not Config.OPENAI_API_KEY:
        return {**base, "running": False, "model_available": False, "note": "OPENAI_API_KEY is not set"}
    try:
        resp = SESSION.get(f"{Config.OPENAI_BASE_URL}/models/{urllib.parse.quote(model_id, safe='')}",
                            headers={"Authorization": f"Bearer {Config.OPENAI_API_KEY}"}, timeout=8)
        if resp.status_code == 200:
            return {**base, "running": True, "model_available": True, "note": "Connected to OpenAI API"}
        return {**base, "running": resp.status_code != 401, "model_available": False,
                "note": f"OpenAI API returned HTTP {resp.status_code}"}
    except Exception as e:
        return {**base, "running": False, "model_available": False, "note": f"Cannot reach OpenAI API: {e}"}
