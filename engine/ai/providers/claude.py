"""
engine/ai/providers/claude.py
Claude (Anthropic) provider for the shared AI chain — official `anthropic` Python SDK.

Enabled only with ENABLE_CLAUDE=true (or by listing it in AI_PROVIDERS / --ai).
  ANTHROPIC_API_KEY   API key (optional if `ant auth login` credentials exist)
  CLAUDE_MODEL        default claude-opus-5-5
  CLAUDE_EFFORT       low | medium | high | xhigh | max   (default low: short emails/answers don't need deep thinking)
  CLAUDE_MAX_TOKENS   default 16000 (thinking counts toward it, so it is never lowered to the caller's tiny limits)

Refusals: on models that support it, the server-side `fallbacks: "default"` option is sent, so a
safety-classifier decline is retried on a suitable fallback model inside the same request. If the
whole chain still declines, this provider returns None and the next provider in the chain is tried.
"""

from __future__ import annotations

import threading
from typing import Any

import anthropic

from engine.core.log import get_logger

log = get_logger(__name__)

# Models that accept the server-side refusal fallback (beta `server-side-fallback-2026-07-01`)
_FALLBACK_MODELS = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_EFFORTS = {"low", "medium", "high", "xhigh", "max"}

_lock = threading.Lock()
_client: anthropic.Anthropic | None = None
_disabled_reason = ""          # set after a non-recoverable error (bad key, unknown model) → skipped for this run
_fallback_unsupported = False  # the API rejected the refusal-fallback beta → plain requests from then on
_warned_effort = False


def reset() -> None:
    """Forget the client and any 'disabled' state (tests / config reload)."""
    global _client, _disabled_reason, _fallback_unsupported, _warned_effort
    with _lock:
        _client = None
        _disabled_reason = ""
        _fallback_unsupported = False
        _warned_effort = False


def _get_client(cfg) -> anthropic.Anthropic:
    global _client
    with _lock:
        if _client is None:
            kwargs: dict[str, Any] = {"max_retries": 2, "timeout": 120.0}
            if getattr(cfg, "ANTHROPIC_API_KEY", ""):
                kwargs["api_key"] = cfg.ANTHROPIC_API_KEY
            # without a key, the SDK resolves ANTHROPIC_AUTH_TOKEN / an `ant auth login` profile itself
            _client = anthropic.Anthropic(**kwargs)
        return _client


def _disable(reason: str) -> None:
    global _disabled_reason
    _disabled_reason = reason
    log.info(f"[Claude] ⛔ {reason} — Claude skipped for this run")


def generate(prompt: str, cfg, max_tokens: int = 600) -> str | None:
    """One prompt → text, or None (caller falls through to the next provider)."""
    if _disabled_reason:
        return None
    model = cfg.CLAUDE_MODEL
    params: dict = {
        "model": model,
        # thinking is always on for current models and counts toward max_tokens — keep room for it
        "max_tokens": max(int(getattr(cfg, "CLAUDE_MAX_TOKENS", 16000) or 16000), max_tokens),
        "messages": [{"role": "user", "content": prompt}],
    }
    global _fallback_unsupported, _warned_effort
    effort = (getattr(cfg, "CLAUDE_EFFORT", "") or "").strip().lower()
    if effort in _EFFORTS:
        params["output_config"] = {"effort": effort}
    elif effort and not _warned_effort:
        _warned_effort = True
        log.info(f"[Claude] CLAUDE_EFFORT='{effort}' is not one of {sorted(_EFFORTS)} — using the model default")

    try:
        client = _get_client(cfg)
        response = None
        if model in _FALLBACK_MODELS and not _fallback_unsupported:
            try:
                response = client.beta.messages.create(**params, betas=[_FALLBACK_BETA], fallbacks="default")
            except anthropic.BadRequestError as e:
                if "fallback" not in str(e.message).lower():
                    raise
                _fallback_unsupported = True          # this account/API doesn't take it: plain requests from now on
                log.info("[Claude] Refusal fallback not available here — continuing without it")
        if response is None:
            response = client.messages.create(**params)
    except anthropic.AuthenticationError:
        _disable("invalid ANTHROPIC_API_KEY (401)")
        return None
    except anthropic.PermissionDeniedError as e:
        _disable(f"permission denied (403): {e.message}")
        return None
    except anthropic.NotFoundError:
        _disable(f"model '{model}' not found — check CLAUDE_MODEL")
        return None
    except anthropic.BadRequestError as e:
        log.info(f"[Claude] Bad request ({model}): {e.message}")
        return None
    except anthropic.RateLimitError:
        log.info(f"[Claude] Rate limited ({model}) after SDK retries — trying the next provider")
        return None
    except anthropic.APIStatusError as e:
        log.info(f"[Claude] API error {e.status_code} ({model}): {e.message}")
        return None
    except anthropic.APIConnectionError:
        log.info("[Claude] Network error reaching the Anthropic API")
        return None
    except anthropic.AnthropicError as e:
        _disable(f"not configured: {e}")
        return None
    except TypeError as e:                          # the SDK raises TypeError when no credentials resolve at all
        if "authentication" in str(e).lower():
            _disable("no Anthropic credentials — set ANTHROPIC_API_KEY")
            return None
        raise

    if response.stop_reason == "refusal":
        category = getattr(getattr(response, "stop_details", None), "category", None)
        log.info(f"[Claude] Declined the request (category: {category or 'unspecified'}) — trying the next provider")
        return None
    if response.stop_reason == "max_tokens":
        log.info(f"[Claude] Output cut off at max_tokens={params['max_tokens']} — raise CLAUDE_MAX_TOKENS")
        return None
    # After a refusal fallback, content can hold the declining model's partial text, then a `fallback`
    # block, then the fallback model's answer — keep only what comes after the last switch point.
    blocks = list(response.content)
    last_switch = max((i for i, b in enumerate(blocks) if b.type == "fallback"), default=-1)
    text = "".join(b.text for b in blocks[last_switch + 1:] if b.type == "text").strip()
    return text or None


def status(cfg) -> dict:
    """Claude readiness via the Models API (no tokens spent)."""
    model_id = cfg.CLAUDE_MODEL
    base = {"provider": "claude", "configured_model": model_id, "available_models": []}
    try:
        _get_client(cfg).models.retrieve(model_id)
        return {**base, "running": True, "model_available": True, "note": "Connected to Anthropic API"}
    except anthropic.AuthenticationError:
        return {**base, "running": False, "model_available": False, "note": "ANTHROPIC_API_KEY is invalid or missing"}
    except anthropic.NotFoundError:
        return {**base, "running": True, "model_available": False, "note": f"Model '{model_id}' not found"}
    except anthropic.APIConnectionError:
        return {**base, "running": False, "model_available": False, "note": "Cannot reach the Anthropic API"}
    except anthropic.AnthropicError as e:
        return {**base, "running": False, "model_available": False, "note": f"Anthropic API: {e}"}
    except TypeError:   # SDK: no credentials resolved
        return {**base, "running": False, "model_available": False, "note": "ANTHROPIC_API_KEY is not set"}
