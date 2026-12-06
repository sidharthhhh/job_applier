"""
engine/ai/providers/ollama.py
Ollama, local or remote (/api/generate): call() and status().
"""

import requests

from engine.core.config import Config
from engine.ai.providers.transport import SESSION

from engine.core.log import get_logger

log = get_logger(__name__)


def call(prompt: str, max_tokens: int = 600, temperature: float = 0.7, retries: int = 2) -> str | None:
    """Call local/remote Ollama API with retry logic."""
    for attempt in range(1, retries + 1):
        try:
            response = SESSION.post(
                f"{Config.OLLAMA_BASE_URL}/api/generate",
                json={
                    "model": Config.OLLAMA_MODEL,
                    "prompt": prompt,
                    "stream": False,
                    "options": {
                        "temperature": temperature,
                        "num_predict": max_tokens,
                    },
                },
                timeout=300,
            )
            response.raise_for_status()
            data = response.json()
            resp_text = (data.get("response") or "").strip()
            if resp_text:
                return resp_text
            log.info(f"[Ollama] Empty response on attempt {attempt}/{retries}")
        except requests.exceptions.Timeout:
            log.info(f"[Ollama] Timeout on attempt {attempt}/{retries} (model may be slow)")
        except requests.exceptions.ConnectionError:
            log.info(f"[Ollama] Connection error at {Config.OLLAMA_BASE_URL}")
            return None
        except Exception as e:
            log.info(f"[Ollama] Generation failed (attempt {attempt}/{retries}): {e}")
    return None


def status() -> dict:
    """Check if Ollama is running and configured model is available."""
    try:
        resp = SESSION.get(f"{Config.OLLAMA_BASE_URL}/api/tags", timeout=5)
        models = [m["name"] for m in resp.json().get("models", [])]
        return {
            "provider": "ollama",
            "running": True,
            "available_models": models,
            "configured_model": Config.OLLAMA_MODEL,
            "model_available": any(Config.OLLAMA_MODEL in m for m in models),
            "note": "Connected to Ollama",
        }
    except Exception:
        return {
            "provider": "ollama",
            "running": False,
            "available_models": [],
            "configured_model": Config.OLLAMA_MODEL,
            "model_available": False,
            "note": f"Ollama not running at {Config.OLLAMA_BASE_URL}",
        }
