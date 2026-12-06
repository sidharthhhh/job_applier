"""
engine/ai/providers/grok.py
Groq / xAI Grok (OpenAI-compatible chat completions): call() and status().
"""

from engine.core.config import Config
from engine.ai.providers.transport import SESSION, ProviderRateState, chat_completion_text, post_with_rate_limit

from engine.core.log import get_logger

log = get_logger(__name__)


STATE = ProviderRateState("Grok", pacing_sec=1.5)


def call(prompt: str, max_tokens: int = 600, temperature: float = 0.7, retries: int = 3) -> str | None:
    """Call Groq or xAI Grok API (chat/completions) using Bearer Token authentication (GROK_API_KEY)."""
    api_key = Config.GROK_API_KEY
    if not api_key:
        if not STATE.circuit_open:
            log.info("[Grok/Groq] GROK_API_KEY is not configured")
            STATE.circuit_open = True
        return None

    is_groq = api_key.startswith("gsk_")
    label = "Groq" if is_groq else "xAI-Grok"

    url = f"{Config.GROK_BASE_URL}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "messages": [{"role": "user", "content": prompt}],
        "model": Config.GROK_MODEL,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    return post_with_rate_limit(
        STATE,
        url=url,
        headers=headers,
        payload=payload,
        model_label=f"{label}:{Config.GROK_MODEL}",
        extract_fn=chat_completion_text,
        retries=retries,
    )


def status() -> dict:
    """Check if Groq or xAI Grok API is configured and reachable."""
    api_key = Config.GROK_API_KEY
    model_id = Config.GROK_MODEL
    is_groq = api_key.startswith("gsk_")
    label = "GroqCloud" if is_groq else "xAI Grok"

    if not api_key:
        return {
            "provider": "grok",
            "running": False,
            "configured_model": model_id,
            "model_available": False,
            "available_models": [],
            "note": "GROK_API_KEY / GROQ_API_KEY is not set in .env",
        }
    try:
        url = f"{Config.GROK_BASE_URL}/models"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        resp = SESSION.get(url, headers=headers, timeout=8)
        if resp.status_code == 200:
            data = resp.json()
            models = [m.get("id", "") for m in data.get("data", []) if m.get("id")]
            return {
                "provider": "grok",
                "running": True,
                "configured_model": model_id,
                "model_available": any(model_id in m for m in models) if models else True,
                "available_models": models[:6],
                "note": f"Connected to {label} API ({len(models)} models available)",
            }
        return {
            "provider": "grok",
            "running": False,
            "configured_model": model_id,
            "model_available": False,
            "available_models": [],
            "note": f"{label} API returned HTTP {resp.status_code}",
        }
    except Exception as e:
        return {
            "provider": "grok",
            "running": False,
            "configured_model": model_id,
            "model_available": False,
            "available_models": [],
            "note": f"Cannot reach {label} API: {e}",
        }
