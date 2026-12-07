"""
engine/ai/router.py
The AI provider chain. A prompt goes to the providers in Config.ai_provider_chain() order (ENABLE_<PROVIDER>
switches, AI_PROVIDER / AI_FALLBACK_PROVIDER, or AI_PROVIDERS / --ai for an exact list) until one answers;
callers use their templates when none does. check_llm_status() is the readiness check shown at startup.
"""

from engine.ai.providers import bedrock, gemini, grok, ollama, openai_api
from engine.core.config import Config
from engine.core.log import get_logger

log = get_logger(__name__)


def model_name(provider: str) -> str:
    return Config.provider_model(provider) or provider


def _call_claude(prompt: str, max_tokens: int = 600, temperature: float = 0.7) -> str | None:
    """Claude via the official Anthropic SDK (providers/claude.py), loaded only when used. temperature is not used by
    current models."""
    try:
        from engine.ai.providers import claude
    except ImportError:
        log.info("[Claude] The 'anthropic' package is not installed — run: pip install -r requirements.txt")
        return None
    return claude.generate(prompt, Config, max_tokens=max_tokens)


PROVIDER_CALLS = {
    "bedrock": bedrock.call,
    "gemini": gemini.call,
    "claude": _call_claude,
    "openai": openai_api.call,
    "grok": grok.call,
    "ollama": ollama.call,
}


def _call_provider(provider: str, prompt: str, max_tokens: int, temperature: float) -> str | None:
    fn = PROVIDER_CALLS.get(provider)
    return fn(prompt, max_tokens=max_tokens, temperature=temperature) if fn else None


_NO_KEY_HINT_SHOWN = False


def _print_no_key_hint() -> None:
    """Phase 0: tell people without a paid API key how to get AI for free (once per run)."""
    global _NO_KEY_HINT_SHOWN
    if _NO_KEY_HINT_SHOWN:
        return
    _NO_KEY_HINT_SHOWN = True
    log.info("[AI] 💡 No API key? Free options (see assets/docs/AI_PROVIDERS.md → 'No API key? Start here'):\n"
          "       1. Gemini free key (2 min, no card): https://aistudio.google.com/apikey → GEMINI_API_KEY=… and AI_PROVIDER=gemini\n"
          "       2. Groq free key: https://console.groq.com/keys → GROK_API_KEY=gsk_…\n"
          "       3. Ollama (offline, no key): https://ollama.com → ollama pull gemma3:12b\n"
          "       4. Your ChatGPT / Claude / Gemini account by copy-paste: add --ai assisted")


def generate_with_provider(prompt: str, max_tokens: int, temperature: float,
                   purpose: str = "general", label: str = "") -> tuple[str | None, str]:
    """
    Try each provider in Config.ai_provider_chain() until one returns text (then templates).
    The chain honours ENABLE_<PROVIDER> switches, AI_PROVIDER / AI_FALLBACK_PROVIDER order,
    and AI_PROVIDERS / --ai for an exact per-run list. Returns: (text_or_None, provider_used).
    purpose: email | outreach | summary | screening | intro_note | general — the assisted (copy-paste)
    provider only answers the purposes in ASSISTED_FOR, and never live-apply steps.
    label: short description shown to the person in assisted mode (e.g. "Email for Acme (DevOps)").
    """
    providers = [p for p in Config.ai_provider_chain() if p != "assisted" or purpose in Config.ASSISTED_FOR]
    if not providers:
        log.warning("[AI] ⚠️  No AI provider is enabled and configured — using templates")
        _print_no_key_hint()
        return None, "templates"

    for idx, provider in enumerate(providers):
        if idx > 0:
            log.info(f"[AI] ↪ Trying fallback provider ({provider.upper()}: {model_name(provider)})")
        if provider == "assisted":
            result = _call_assisted(prompt, purpose=purpose, label=label)
        else:
            result = _call_provider(provider, prompt, max_tokens, temperature)
        if result:
            return result, provider

    return None, providers[0]


def _call_assisted(prompt: str, purpose: str = "general", label: str = "") -> str | None:
    """You paste the prompt into ChatGPT / Claude / Gemini in your browser (providers/assisted.py)."""
    from engine.ai.providers import assisted
    return assisted.generate(prompt, Config, purpose=purpose, label=label)


def generate_text(prompt: str, max_tokens: int = 200, temperature: float = 0.3,
                  purpose: str = "general", label: str = "") -> str | None:
    """Public wrapper: run a free-form prompt through the configured provider chain."""
    text, _ = generate_with_provider(prompt, max_tokens=max_tokens, temperature=temperature, purpose=purpose, label=label)
    return text.strip() if text else None


def _check_claude_status() -> dict:
    try:
        from engine.ai.providers import claude
    except ImportError:
        return {"provider": "claude", "configured_model": Config.CLAUDE_MODEL, "available_models": [],
                "running": False, "model_available": False, "note": "'anthropic' package not installed"}
    return claude.status(Config)


STATUS_CHECKS = {
    "bedrock": lambda: bedrock.status(),
    "gemini": lambda: gemini.status(),
    "grok": lambda: grok.status(),
    "ollama": lambda: ollama.status(),
    "openai": lambda: openai_api.status(),
    "claude": _check_claude_status,
}


def _check_provider_status(provider: str) -> dict:
    return STATUS_CHECKS.get(provider, STATUS_CHECKS["bedrock"])()


def check_llm_status() -> dict:
    """Readiness of the first provider in the chain, plus every later one under 'chain'."""
    chain = Config.ai_provider_chain()
    if not chain:
        return {"provider": "none", "running": False, "configured_model": "", "model_available": False,
                "available_models": [], "note": "No AI provider enabled/configured — templates only", "chain": []}
    status = _check_provider_status(chain[0])
    status["chain"] = [{"provider": p, **_check_provider_status(p)} for p in chain[1:]]
    if len(chain) > 1:
        status["fallback"] = status["chain"][0]
    return status
