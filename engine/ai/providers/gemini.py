"""
engine/ai/providers/gemini.py
Google Gemini (generateContent REST API): call() and status().
"""

import urllib.parse

from engine.core.config import Config
from engine.ai.providers.transport import SESSION, ProviderRateState, post_with_rate_limit

from engine.core.log import get_logger

log = get_logger(__name__)


STATE = ProviderRateState("Gemini", pacing_sec=4.2)


def _extract_text(data: dict) -> str:
    candidates = data.get("candidates", [])
    if not candidates:
        return ""
    parts = candidates[0].get("content", {}).get("parts", [])
    # Skip internal reasoning/thought parts on Gemini 2.5 thinking models
    return "".join(
        part.get("text", "")
        for part in parts
        if isinstance(part, dict) and not part.get("thought")
    )


def call(prompt: str, max_tokens: int = 600, temperature: float = 0.7, retries: int = 4) -> str | None:
    """Call Google Gemini API generateContent endpoint using x-goog-api-key header."""
    api_key = Config.GEMINI_API_KEY
    if not api_key:
        if not STATE.circuit_open:
            log.info("[Gemini] GEMINI_API_KEY is not configured")
            STATE.circuit_open = True
        return None

    encoded_model = urllib.parse.quote(Config.GEMINI_MODEL, safe="")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{encoded_model}:generateContent"
    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
    }
    gen_config: dict = {
        "temperature": temperature,
        "maxOutputTokens": max(max_tokens, 2048 if "2.5-flash" in Config.GEMINI_MODEL.lower() else 4096),
    }
    if "2.5-flash" in Config.GEMINI_MODEL.lower():
        # Prevent hidden thinking tokens from exhausting maxOutputTokens on email drafts
        gen_config["thinkingConfig"] = {"thinkingBudget": 0}

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": gen_config,
    }
    return post_with_rate_limit(
        STATE,
        url=url,
        headers=headers,
        payload=payload,
        model_label=Config.GEMINI_MODEL,
        extract_fn=_extract_text,
        retries=retries,
    )


def status() -> dict:
    """Check if Google Gemini API key is configured and valid."""
    model_id = Config.GEMINI_MODEL
    api_key = Config.GEMINI_API_KEY

    if not api_key:
        return {
            "provider": "gemini",
            "running": False,
            "configured_model": model_id,
            "model_available": False,
            "available_models": [],
            "note": "GEMINI_API_KEY is missing in .env",
        }

    try:
        resp = SESSION.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            headers={"x-goog-api-key": api_key},
            timeout=5,
        )
        if resp.status_code == 200:
            models = [
                m.get("name", "").replace("models/", "")
                for m in resp.json().get("models", [])
            ]
            return {
                "provider": "gemini",
                "running": True,
                "configured_model": model_id,
                "model_available": any(model_id == m or model_id in m for m in models),
                "available_models": [m for m in models if "gemini" in m][:10],
                "note": "Connected to Google Gemini API",
            }
        if resp.status_code in (400, 401, 403):
            return {
                "provider": "gemini",
                "running": False,
                "configured_model": model_id,
                "model_available": False,
                "available_models": [],
                "note": f"Gemini API key rejected (HTTP {resp.status_code} — check GEMINI_API_KEY)",
            }
        return {
            "provider": "gemini",
            "running": False,
            "configured_model": model_id,
            "model_available": False,
            "available_models": [],
            "note": f"Unexpected HTTP {resp.status_code} from Gemini API",
        }
    except Exception as e:
        return {
            "provider": "gemini",
            "running": False,
            "configured_model": model_id,
            "model_available": False,
            "available_models": [],
            "note": f"Cannot reach Gemini API: {e}",
        }
