"""
engine/core/settings/ai.py - Which AI providers to call, in what order, and with which model:
keys and models per provider, ENABLE_<NAME> switches, AI_PROVIDERS / --ai, and Assisted mode
(you paste the prompt into ChatGPT / Claude / Gemini in your browser). Keys are never printed.
"""

import os
from collections.abc import Callable

from engine.core.log import get_logger
from engine.core.settings.profile_env import ProfileEnv

log = get_logger(__name__)


class AISettings:
    # provided by Config
    setting: Callable[..., str]
    assisted_available: Callable[[], bool]

    AI_PROVIDER: str = "bedrock"
    AI_FALLBACK_PROVIDER: str = "gemini"
    AWS_BEDROCK_REGION: str = "us-east-1"
    AWS_BEARER_TOKEN_BEDROCK: str = ""
    BEDROCK_MODEL_ID: str = "us.amazon.nova-lite-v1:0"
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.5-flash"
    GROK_API_KEY: str = ""
    GROK_MODEL: str = "grok-2-latest"
    GROK_BASE_URL: str = "https://api.x.ai/v1"
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "gemma3:12b"            # the model the README and .env.example tell you to pull
    # Claude (Anthropic) & ChatGPT (OpenAI) — off unless ENABLE_CLAUDE / ENABLE_OPENAI=true
    ANTHROPIC_API_KEY: str = ""
    CLAUDE_MODEL: str = "claude-opus-5-5"
    CLAUDE_EFFORT: str = "low"
    CLAUDE_MAX_TOKENS: int = 16000
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4.1-mini"
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    # Assisted mode: YOU paste the prompt into ChatGPT / Claude / Gemini in your browser (no API key needed)
    ASSISTED_SITE: str = "chatgpt"
    ASSISTED_FOR: set[str] = {"email", "outreach"}
    ASSISTED_OPEN_BROWSER: bool = True
    ASSISTED_INPUT: str = "clipboard"
    ASSISTED_MAX_PER_RUN: int = 25
    ASSISTED_AUTO_ACCEPT: bool = False
    ASSISTED_BATCH_SIZE: int = 10
    # Provider switches: ENABLE_<NAME>=true/false. AI_PROVIDERS (or --ai) = exact ordered chain for a run.
    AI_PROVIDERS: list[str] = []
    ENABLED_AI_PROVIDERS: dict[str, bool] = {}

    # ── AI provider chain ───────────────────────────────────────
    ALL_AI_PROVIDERS = ("bedrock", "gemini", "claude", "openai", "grok", "ollama", "assisted")
    _DEFAULT_ON = {"bedrock", "gemini", "grok", "ollama"}
    _AUTO_EXTRAS = ("grok", "ollama")      # added behind primary/fallback automatically (as before)
    EXPLICIT_AI_SWITCHES: set[str] = set()
    _PROVIDER_ALIASES = {"chatgpt": "openai", "gpt": "openai", "anthropic": "claude", "groq": "grok", "xai": "grok",
                         "manual": "assisted", "browser": "assisted"}

    @classmethod
    def _load_ai(cls, s: ProfileEnv) -> None:
        # ─── AI PROVIDER & FALLBACK ─────────────────────────
        _alias = {"chatgpt": "openai", "gpt": "openai", "anthropic": "claude", "groq": "grok", "xai": "grok"}
        cls.AI_PROVIDER = s.get("AI_PROVIDER", "bedrock").strip().lower()
        cls.AI_PROVIDER = _alias.get(cls.AI_PROVIDER, cls.AI_PROVIDER)
        cls.AI_FALLBACK_PROVIDER = s.get("AI_FALLBACK_PROVIDER", "gemini").strip().lower()
        cls.AI_FALLBACK_PROVIDER = _alias.get(cls.AI_FALLBACK_PROVIDER, cls.AI_FALLBACK_PROVIDER)
        cls.AWS_BEDROCK_REGION = (
            s.get("AWS_BEDROCK_REGION") or s.get("AWS_REGION") or s.get("AWS_DEFAULT_REGION") or "us-east-1"
        ).strip()
        cls.AWS_BEARER_TOKEN_BEDROCK = (
            s.get("AWS_BEARER_TOKEN_BEDROCK") or s.get("BEDROCK_API_KEY") or ""
        ).strip()
        cls.BEDROCK_MODEL_ID = s.get("BEDROCK_MODEL_ID", "us.amazon.nova-lite-v1:0").strip()

        cls.GEMINI_API_KEY = (s.get("GEMINI_API_KEY") or s.get("GOOGLE_API_KEY") or "").strip()
        cls.GEMINI_MODEL = s.get("GEMINI_MODEL", "gemini-2.5-flash").strip()

        raw_grok_key = (s.get("GROK_API_KEY") or s.get("GROQ_API_KEY") or s.get("XAI_API_KEY") or "").strip()
        cls.GROK_API_KEY = raw_grok_key
        if raw_grok_key.startswith("gsk_"):
            cls.GROK_BASE_URL = s.get("GROK_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
            if "api.x.ai" in cls.GROK_BASE_URL:
                cls.GROK_BASE_URL = "https://api.groq.com/openai/v1"
            cls.GROK_MODEL = s.get("GROK_MODEL", "openai/gpt-oss-120b").strip()
            if cls.GROK_MODEL.startswith("grok-"):
                cls.GROK_MODEL = "openai/gpt-oss-120b"
        else:
            cls.GROK_BASE_URL = s.get("GROK_BASE_URL", "https://api.x.ai/v1").rstrip("/")
            cls.GROK_MODEL = s.get("GROK_MODEL", "grok-2-latest").strip()

        cls.OLLAMA_BASE_URL = s.get("OLLAMA_BASE_URL", "http://localhost:11434").strip()
        cls.OLLAMA_MODEL = s.get("OLLAMA_MODEL", "gemma3:12b").strip()

        cls.ANTHROPIC_API_KEY = s.get("ANTHROPIC_API_KEY", "").strip()
        cls.CLAUDE_MODEL = s.get("CLAUDE_MODEL", "claude-opus-5-5").strip()
        cls.CLAUDE_EFFORT = s.get("CLAUDE_EFFORT", "low").strip().lower()
        try:
            cls.CLAUDE_MAX_TOKENS = max(1024, int(s.get("CLAUDE_MAX_TOKENS", "16000") or "16000"))
        except ValueError:
            cls.CLAUDE_MAX_TOKENS = 16000   # a typo here must not stop every platform from starting
        cls.OPENAI_API_KEY = (s.get("OPENAI_API_KEY") or s.get("CHATGPT_API_KEY") or "").strip()
        cls.OPENAI_MODEL = s.get("OPENAI_MODEL", "gpt-4.1-mini").strip()
        cls.OPENAI_BASE_URL = s.get("OPENAI_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/")

        cls.ASSISTED_SITE = s.get("ASSISTED_SITE", "chatgpt").strip().lower()
        if cls.ASSISTED_SITE not in ("chatgpt", "claude", "gemini"):
            cls.ASSISTED_SITE = "chatgpt"
        # live-apply steps can never wait for a human, whatever the setting says
        cls.ASSISTED_FOR = {x.strip().lower() for x in s.get("ASSISTED_FOR", "email,outreach").split(",") if x.strip()} \
            - {"screening", "intro_note"}
        cls.ASSISTED_OPEN_BROWSER = s.get("ASSISTED_OPEN_BROWSER", "true").strip().lower() in ("1", "true", "yes", "on")
        cls.ASSISTED_INPUT = s.get("ASSISTED_INPUT", "clipboard").strip().lower()
        if cls.ASSISTED_INPUT not in ("clipboard", "paste", "file"):
            cls.ASSISTED_INPUT = "clipboard"
        cls.ASSISTED_AUTO_ACCEPT = s.get("ASSISTED_AUTO_ACCEPT", "false").strip().lower() in ("1", "true", "yes", "on")
        for attr, key, default in (("ASSISTED_MAX_PER_RUN", "ASSISTED_MAX_PER_RUN", 25),
                                   ("ASSISTED_BATCH_SIZE", "ASSISTED_BATCH_SIZE", 10)):
            try:
                setattr(cls, attr, max(1, int(s.get(key, str(default)) or default)))
            except ValueError:
                setattr(cls, attr, default)

        # Existing providers stay on by default (used when configured); Claude & ChatGPT are opt-in.
        cls.ENABLED_AI_PROVIDERS = {
            name: s.get(f"ENABLE_{name.upper()}", "true" if name in cls._DEFAULT_ON else "false").strip().lower()
            in ("1", "true", "yes", "on")
            for name in cls.ALL_AI_PROVIDERS
        }
        # switches written in .env/profile/shell (vs. defaults) — see ai_provider_chain()
        cls.EXPLICIT_AI_SWITCHES = {name for name in cls.ALL_AI_PROVIDERS if s.get(f"ENABLE_{name.upper()}", "").strip()}
        cls.AI_PROVIDERS = cls._parse_provider_list(s.get("AI_PROVIDERS", ""))

    @classmethod
    def _parse_provider_list(cls, raw: str) -> list[str]:
        names = [cls._PROVIDER_ALIASES.get(x.strip().lower(), x.strip().lower()) for x in (raw or "").split(",")]
        return list(dict.fromkeys(n for n in names if n in cls.ALL_AI_PROVIDERS))

    @classmethod
    def provider_configured(cls, name: str) -> bool:
        """Has what it needs to be called (key / URL)."""
        return {
            "bedrock": bool(cls.AWS_BEARER_TOKEN_BEDROCK),
            "gemini": bool(cls.GEMINI_API_KEY),
            "grok": bool(cls.GROK_API_KEY),
            "openai": bool(cls.OPENAI_API_KEY),
            "claude": cls.claude_credentials_available(),
            "ollama": bool(cls.OLLAMA_BASE_URL),
            "assisted": cls.assisted_available(),
        }.get(name, False)

    @classmethod
    def claude_credentials_available(cls) -> bool:
        """ANTHROPIC_API_KEY in config, or credentials the SDK finds itself (env token / `ant auth login` profile)."""
        if cls.ANTHROPIC_API_KEY or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
            return True
        return os.path.isdir(os.path.join(os.path.expanduser("~"), ".config", "anthropic"))

    @classmethod
    def ai_provider_chain(cls) -> list[str]:
        """
        Ordered providers to try for every AI call (first success wins, then templates).
          · AI_PROVIDERS / --ai set  → exactly that list, in that order (listing one enables it)
          · otherwise                → AI_PROVIDER, AI_FALLBACK_PROVIDER, then providers switched on with
                                       ENABLE_<NAME>=true, then Grok and Ollama (as before); ENABLE_<NAME>=false
                                       removes any of them
        Providers without their key/URL are skipped.
        """
        if cls.AI_PROVIDERS:
            order = list(cls.AI_PROVIDERS)
        else:
            # Same chain as before this feature: primary, fallback, then Grok and Ollama as automatic extras.
            # Any other provider (Claude, ChatGPT, or an extra Bedrock/Gemini) joins only if its ENABLE_<NAME>
            # switch is written in your settings — so existing setups run exactly as they did.
            extras = [p for p in cls.ALL_AI_PROVIDERS
                      if p in cls._AUTO_EXTRAS or p in getattr(cls, "EXPLICIT_AI_SWITCHES", set())]
            order = [cls.AI_PROVIDER, cls.AI_FALLBACK_PROVIDER, *extras]
            order = [p for p in order if cls.ENABLED_AI_PROVIDERS.get(p, False)]
        order = [p for p in dict.fromkeys(order) if p in cls.ALL_AI_PROVIDERS]
        return [p for p in order if cls.provider_configured(p)]

    @classmethod
    def provider_model(cls, name: str) -> str:
        return {"bedrock": cls.BEDROCK_MODEL_ID, "gemini": cls.GEMINI_MODEL, "grok": cls.GROK_MODEL,
                "openai": cls.OPENAI_MODEL, "claude": cls.CLAUDE_MODEL, "ollama": cls.OLLAMA_MODEL,
                "assisted": f"you via {cls.ASSISTED_SITE} in the browser"}.get(name, "")

    @classmethod
    def ai_chain_label(cls) -> str:
        """e.g. 'claude (claude-opus-5-5) → gemini (gemini-2.5-flash) → templates' — what AI calls will actually use."""
        chain = cls.ai_provider_chain()
        return " → ".join([*(f"{p} ({cls.provider_model(p)})" for p in chain), "templates"])

    @classmethod
    def display_ai_providers(cls):
        """AI chain + every provider's switch / key state (keys are never printed)."""
        chain = cls.ai_provider_chain()
        how = "AI_PROVIDERS / --ai" if cls.AI_PROVIDERS else "AI_PROVIDER → AI_FALLBACK_PROVIDER → ENABLE_* → grok → ollama"
        log.info(f"  AI chain         : {cls.ai_chain_label()}   [{how}]")
        unknown = cls.unknown_provider_names(cls.setting("AI_PROVIDERS"))
        if unknown:
            log.warning(f"  ⚠️  Ignored unknown AI provider name(s): {', '.join(unknown)} "
                  f"(known: {', '.join(cls.ALL_AI_PROVIDERS)}, chatgpt, anthropic)")
        key_names = {"bedrock": "AWS_BEARER_TOKEN_BEDROCK", "gemini": "GEMINI_API_KEY", "grok": "GROK_API_KEY",
                     "openai": "OPENAI_API_KEY", "claude": "ANTHROPIC_API_KEY", "ollama": "OLLAMA_BASE_URL",
                     "assisted": "an interactive terminal (not NON_INTERACTIVE)"}
        for name in cls.ALL_AI_PROVIDERS:
            if name in chain:
                state = f"✅ used (#{chain.index(name) + 1})"
            elif cls.AI_PROVIDERS and name not in cls.AI_PROVIDERS:
                state = "– not in --ai / AI_PROVIDERS"
            elif not cls.AI_PROVIDERS and not cls.ENABLED_AI_PROVIDERS.get(name, False):
                state = f"off (ENABLE_{name.upper()}=true to use)"
            elif not cls.provider_configured(name):
                state = f"⚠️ {key_names[name]} not set"
            else:
                state = f"standby (not primary/fallback — ENABLE_{name.upper()}=true adds it)"
            log.info(f"    {name:<8} {state}")

    @classmethod
    def unknown_provider_names(cls, raw: str) -> list[str]:
        names = [x.strip().lower() for x in (raw or "").split(",") if x.strip()]
        return [n for n in names if n not in cls.ALL_AI_PROVIDERS and n not in cls._PROVIDER_ALIASES]

    @classmethod
    def _ai_setting_errors(cls) -> list[str]:
        """Provider names that are not known (part of Config.validate)."""
        errors = []
        names = ", ".join(cls.ALL_AI_PROVIDERS)
        if cls.AI_PROVIDER not in cls.ALL_AI_PROVIDERS:
            errors.append(f"Unsupported AI_PROVIDER '{cls.AI_PROVIDER}' (expected one of: {names})")
        if cls.AI_FALLBACK_PROVIDER not in ("", "none", *cls.ALL_AI_PROVIDERS):
            errors.append(f"Unsupported AI_FALLBACK_PROVIDER '{cls.AI_FALLBACK_PROVIDER}' (expected one of: {names}, none)")
        raw_chain = cls.setting("AI_PROVIDERS")
        if raw_chain and not cls.AI_PROVIDERS:
            errors.append(f"AI_PROVIDERS='{raw_chain}' names no known provider (expected: {names})")
        return errors
