"""
AI provider chain: on/off switches, ordering, --ai, ChatGPT (OpenAI) and Claude (Anthropic) providers.
No network: provider calls and the Anthropic client are faked.
"""

import os
from types import SimpleNamespace

import pytest

from engine.core.config import Config

ALL_ON = {p: True for p in Config.ALL_AI_PROVIDERS}


@pytest.fixture
def chain_cfg(monkeypatch):
    """Every provider configured; switches set per test."""
    monkeypatch.setattr(Config, "AI_PROVIDER", "bedrock")
    monkeypatch.setattr(Config, "AI_FALLBACK_PROVIDER", "gemini")
    monkeypatch.setattr(Config, "AI_PROVIDERS", [])
    monkeypatch.setattr(Config, "AWS_BEARER_TOKEN_BEDROCK", "x" * 20)
    monkeypatch.setattr(Config, "GEMINI_API_KEY", "x" * 20)
    monkeypatch.setattr(Config, "GROK_API_KEY", "x" * 20)
    monkeypatch.setattr(Config, "OPENAI_API_KEY", "x" * 20)
    monkeypatch.setattr(Config, "ANTHROPIC_API_KEY", "x" * 20)
    monkeypatch.setattr(Config, "OLLAMA_BASE_URL", "http://localhost:11434")
    monkeypatch.setattr(Config, "ENABLED_AI_PROVIDERS",
                        {p: p in Config._DEFAULT_ON for p in Config.ALL_AI_PROVIDERS})
    monkeypatch.setattr(Config, "EXPLICIT_AI_SWITCHES", set())     # nothing written in .env
    return Config


def _switch_on(cfg, monkeypatch, *names):
    """Same as writing ENABLE_<NAME>=true in .env."""
    for n in names:
        monkeypatch.setitem(cfg.ENABLED_AI_PROVIDERS, n, True)
    monkeypatch.setattr(cfg, "EXPLICIT_AI_SWITCHES", set(cfg.EXPLICIT_AI_SWITCHES) | set(names))


# ── existing flow is untouched ────────────────────────────────
def _old_chain(cfg):
    """The chain exactly as engine/ai/llm_handler.py built it before Claude/ChatGPT were added."""
    providers = [cfg.AI_PROVIDER]
    if cfg.AI_FALLBACK_PROVIDER and cfg.AI_FALLBACK_PROVIDER not in ("none", cfg.AI_PROVIDER):
        providers.append(cfg.AI_FALLBACK_PROVIDER)
    if cfg.GROK_API_KEY and "grok" not in providers:
        providers.append("grok")
    if "ollama" not in providers and cfg.OLLAMA_BASE_URL:
        providers.append("ollama")
    # the old code also *called* unconfigured providers, which just returned None → same outcome as skipping
    return [p for p in providers if cfg.provider_configured(p)]


@pytest.mark.parametrize("primary", ["bedrock", "gemini", "grok", "ollama"])
@pytest.mark.parametrize("fallback", ["gemini", "bedrock", "grok", "ollama", "none", ""])
@pytest.mark.parametrize("keys", ["all", "no_bedrock", "no_gemini", "no_grok", "none"])
@pytest.mark.parametrize("ollama_url", ["http://localhost:11434", ""])
def test_default_chain_is_identical_to_before(chain_cfg, monkeypatch, primary, fallback, keys, ollama_url):
    monkeypatch.setattr(chain_cfg, "AI_PROVIDER", primary)
    monkeypatch.setattr(chain_cfg, "AI_FALLBACK_PROVIDER", fallback)
    monkeypatch.setattr(chain_cfg, "OLLAMA_BASE_URL", ollama_url)
    if keys in ("no_bedrock", "none"):
        monkeypatch.setattr(chain_cfg, "AWS_BEARER_TOKEN_BEDROCK", "")
    if keys in ("no_gemini", "none"):
        monkeypatch.setattr(chain_cfg, "GEMINI_API_KEY", "")
    if keys in ("no_grok", "none"):
        monkeypatch.setattr(chain_cfg, "GROK_API_KEY", "")
    # Claude/ChatGPT keys present but not switched on → must change nothing
    assert chain_cfg.ai_provider_chain() == _old_chain(chain_cfg)


# ── chain rules ───────────────────────────────────────────────
def test_claude_and_openai_are_off_by_default(chain_cfg):
    assert chain_cfg.ai_provider_chain() == ["bedrock", "gemini", "grok", "ollama"]


def test_enabling_claude_and_openai_adds_them(chain_cfg, monkeypatch):
    _switch_on(chain_cfg, monkeypatch, "claude", "openai")
    assert chain_cfg.ai_provider_chain() == ["bedrock", "gemini", "claude", "openai", "grok", "ollama"]


def test_extra_bedrock_only_joins_when_switched_on_in_env(chain_cfg, monkeypatch):
    monkeypatch.setattr(chain_cfg, "AI_PROVIDER", "gemini")
    monkeypatch.setattr(chain_cfg, "AI_FALLBACK_PROVIDER", "none")
    assert chain_cfg.ai_provider_chain() == ["gemini", "grok", "ollama"]          # as before
    _switch_on(chain_cfg, monkeypatch, "bedrock")
    assert chain_cfg.ai_provider_chain() == ["gemini", "bedrock", "grok", "ollama"]


def test_disabled_provider_is_skipped_even_as_primary(chain_cfg, monkeypatch):
    monkeypatch.setitem(chain_cfg.ENABLED_AI_PROVIDERS, "bedrock", False)
    assert chain_cfg.ai_provider_chain()[0] == "gemini"


def test_primary_can_be_claude(chain_cfg, monkeypatch):
    monkeypatch.setattr(chain_cfg, "AI_PROVIDER", "claude")
    _switch_on(chain_cfg, monkeypatch, "claude")
    assert chain_cfg.ai_provider_chain()[:2] == ["claude", "gemini"]


def test_explicit_list_wins_and_accepts_aliases(chain_cfg, monkeypatch):
    monkeypatch.setattr(chain_cfg, "AI_PROVIDERS", chain_cfg._parse_provider_list("chatgpt, anthropic, bogus"))
    assert chain_cfg.ai_provider_chain() == ["openai", "claude"]   # off-by-default ones enabled by listing


def test_unconfigured_provider_is_skipped(chain_cfg, monkeypatch):
    monkeypatch.setattr(chain_cfg, "OPENAI_API_KEY", "")
    monkeypatch.setattr(chain_cfg, "AI_PROVIDERS", ["openai", "gemini"])
    assert chain_cfg.ai_provider_chain() == ["gemini"]


def test_generate_text_falls_through_the_chain(chain_cfg, monkeypatch):
    from engine.ai import llm_handler

    monkeypatch.setattr(chain_cfg, "AI_PROVIDERS", ["claude", "openai", "gemini"])
    calls = []

    def fake(name, answer):
        def fn(prompt, max_tokens, temperature):
            calls.append(name)
            return answer
        return fn

    monkeypatch.setitem(llm_handler._PROVIDER_CALLS, "claude", fake("claude", None))   # e.g. refused
    monkeypatch.setitem(llm_handler._PROVIDER_CALLS, "openai", fake("openai", "hello from gpt"))
    monkeypatch.setitem(llm_handler._PROVIDER_CALLS, "gemini", fake("gemini", "never reached"))
    assert llm_handler._generate_text("hi", 100, 0.3) == ("hello from gpt", "openai")
    assert calls == ["claude", "openai"]


def test_no_provider_means_templates(chain_cfg, monkeypatch):
    from engine.ai import llm_handler

    monkeypatch.setattr(chain_cfg, "ENABLED_AI_PROVIDERS", {p: False for p in chain_cfg.ALL_AI_PROVIDERS})
    assert llm_handler._generate_text("hi", 100, 0.3) == (None, "templates")


def test_ai_cli_flag_sets_chain_env(monkeypatch):
    import engine.cli as main

    monkeypatch.delenv("AI_PROVIDERS", raising=False)
    main._apply_ai_flag(["--linkedin", "--ai", "claude,openai"])
    assert os.environ["AI_PROVIDERS"] == "claude,openai"
    main._apply_ai_flag(["--ai=gemini"])
    assert os.environ["AI_PROVIDERS"] == "gemini"
    monkeypatch.delenv("AI_PROVIDERS")


# ── ChatGPT request shape ─────────────────────────────────────
@pytest.mark.parametrize("model, reasoning", [("gpt-4.1-mini", False), ("gpt-5-mini", True), ("o4-mini", True)])
def test_openai_payload(chain_cfg, monkeypatch, model, reasoning):
    from engine.ai import llm_handler

    seen = {}
    monkeypatch.setattr(chain_cfg, "OPENAI_MODEL", model)
    monkeypatch.setattr(llm_handler, "_post_with_rate_limit", lambda state, **kw: seen.update(kw) or "ok")
    monkeypatch.setattr(llm_handler._OPENAI_STATE, "circuit_open", False)
    assert llm_handler._call_openai("hi", max_tokens=60, temperature=0.5) == "ok"
    payload = seen["payload"]
    assert seen["url"].endswith("/chat/completions")
    if reasoning:   # fixed sampling; room for hidden reasoning tokens
        assert "temperature" not in payload and payload["max_completion_tokens"] >= 4000
    else:
        assert payload["temperature"] == 0.5 and payload["max_completion_tokens"] == 60


def test_openai_out_of_credit_stops_retrying(chain_cfg, monkeypatch):
    from engine.ai import llm_handler

    calls = []

    class _Resp:
        status_code = 429
        text = '{"error": {"code": "insufficient_quota", "message": "You exceeded your current quota"}}'
        headers = {}

    monkeypatch.setattr(llm_handler._SESSION, "post", lambda *a, **k: calls.append(1) or _Resp())
    monkeypatch.setattr(llm_handler._OPENAI_STATE, "circuit_open", False)
    monkeypatch.setattr(llm_handler._OPENAI_STATE, "last_call_ts", 0.0)
    assert llm_handler._call_openai("hi") is None
    assert llm_handler._call_openai("hi") is None
    assert len(calls) == 1                     # no backoff retries, and OpenAI is skipped for the rest of the run


def test_chain_label_matches_what_runs(chain_cfg, monkeypatch):
    monkeypatch.setattr(chain_cfg, "AI_PROVIDERS", ["claude", "gemini"])
    monkeypatch.setattr(chain_cfg, "CLAUDE_MODEL", "claude-opus-5-5")
    monkeypatch.setattr(chain_cfg, "GEMINI_MODEL", "gemini-2.5-flash")
    assert chain_cfg.ai_chain_label() == "claude (claude-opus-5-5) → gemini (gemini-2.5-flash) → templates"


# ── Claude provider (fake Anthropic client) ───────────────────
class _FakeMessages:
    def __init__(self, response, sink):
        self.response, self.sink = response, sink

    def create(self, **kw):
        self.sink.append(kw)
        if isinstance(self.response, BaseException):
            raise self.response
        return self.response


def _fake_client(response):
    sink = []
    client = SimpleNamespace(messages=_FakeMessages(response, sink),
                             beta=SimpleNamespace(messages=_FakeMessages(response, sink)))
    return client, sink


def _msg(text="Hello there", stop="end_turn"):
    return SimpleNamespace(stop_reason=stop, stop_details=None,
                           content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)])


@pytest.fixture
def claude(monkeypatch):
    from engine.ai import claude_provider

    claude_provider.reset()
    cfg = SimpleNamespace(CLAUDE_MODEL="claude-opus-5-5", CLAUDE_EFFORT="low", CLAUDE_MAX_TOKENS=16000,
                          ANTHROPIC_API_KEY="")
    yield claude_provider, cfg
    claude_provider.reset()


def test_claude_returns_text_with_refusal_fallback_and_effort(claude, monkeypatch):
    mod, cfg = claude
    client, sink = _fake_client(_msg("Hi team, I build platforms."))
    monkeypatch.setattr(mod, "_get_client", lambda c: client)
    assert mod.generate("prompt", cfg, max_tokens=60) == "Hi team, I build platforms."
    kw = sink[0]
    assert kw["model"] == "claude-opus-5-5"
    assert kw["fallbacks"] == "default" and kw["betas"] == ["server-side-fallback-2026-07-01"]
    assert kw["output_config"] == {"effort": "low"}
    assert kw["max_tokens"] >= 16000                 # never the caller's tiny limit: thinking counts toward it
    assert "temperature" not in kw                   # sampling params are rejected by current models


def test_claude_model_without_fallback_support_uses_plain_endpoint(claude, monkeypatch):
    mod, cfg = claude
    cfg.CLAUDE_MODEL = "claude-haiku-5-5"
    client, sink = _fake_client(_msg())
    monkeypatch.setattr(mod, "_get_client", lambda c: client)
    assert mod.generate("prompt", cfg) == "Hello there"
    assert "fallbacks" not in sink[0] and "betas" not in sink[0]


def test_claude_refusal_and_truncation_fall_through(claude, monkeypatch):
    mod, cfg = claude
    for stop in ("refusal", "max_tokens"):
        client, _ = _fake_client(_msg("partial", stop=stop))
        monkeypatch.setattr(mod, "_get_client", lambda c, client=client: client)
        assert mod.generate("prompt", cfg) is None, stop


def test_claude_without_credentials_is_skipped_not_crashing(chain_cfg, claude, monkeypatch, tmp_path):
    mod, cfg = claude
    # chain: no key anywhere → Claude counts as not configured
    monkeypatch.setattr(chain_cfg, "ANTHROPIC_API_KEY", "")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(tmp_path))
    monkeypatch.setattr(chain_cfg, "AI_PROVIDERS", ["claude", "gemini"])
    assert chain_cfg.ai_provider_chain() == ["gemini"]
    # provider: the SDK's TypeError for missing credentials becomes a clean "skip"
    client, _ = _fake_client(TypeError('"Could not resolve authentication method. Expected one of api_key"'))
    monkeypatch.setattr(mod, "_get_client", lambda c: client)
    assert mod.generate("prompt", cfg) is None


def test_claude_keeps_only_the_fallback_models_answer(claude, monkeypatch):
    mod, cfg = claude
    resp = SimpleNamespace(stop_reason="end_turn", stop_details=None, content=[
        SimpleNamespace(type="text", text="Partial text from the model that declined"),
        SimpleNamespace(type="fallback"),
        SimpleNamespace(type="thinking", thinking=""),
        SimpleNamespace(type="text", text="Final email from the fallback model."),
    ])
    client, _ = _fake_client(resp)
    monkeypatch.setattr(mod, "_get_client", lambda c: client)
    assert mod.generate("p", cfg) == "Final email from the fallback model."


def test_unknown_provider_names_are_reported(capsys):
    import engine.cli as main

    assert Config.unknown_provider_names("claud, gemini, chatgpt") == ["claud"]
    main._apply_ai_flag(["--ai", "claud,gemini"])
    assert "ignoring unknown provider(s) claud" in capsys.readouterr().out
    os.environ.pop("AI_PROVIDERS", None)


def test_display_explains_unused_providers(chain_cfg, monkeypatch, capsys):
    monkeypatch.setattr(chain_cfg, "AI_PROVIDER", "gemini")
    monkeypatch.setattr(chain_cfg, "AI_FALLBACK_PROVIDER", "none")
    monkeypatch.setattr(chain_cfg, "OPENAI_API_KEY", "")
    chain_cfg.display_ai_providers()
    out = capsys.readouterr().out
    assert "gemini   ✅ used (#1)" in out
    assert "bedrock  standby" in out                       # on by default, but not primary/fallback
    assert "claude   off (ENABLE_CLAUDE=true to use)" in out


def test_claude_drops_fallback_option_once_if_api_rejects_it(claude, monkeypatch):
    import anthropic

    mod, cfg = claude
    rejected = anthropic.BadRequestError.__new__(anthropic.BadRequestError)
    rejected.message = "fallbacks: unknown parameter"
    plain_calls, beta_calls = [], []
    client = SimpleNamespace(messages=_FakeMessages(_msg("plain ok"), plain_calls),
                             beta=SimpleNamespace(messages=_FakeMessages(rejected, beta_calls)))
    monkeypatch.setattr(mod, "_get_client", lambda c: client)
    assert mod.generate("p", cfg) == "plain ok"
    assert mod.generate("p", cfg) == "plain ok"
    assert len(beta_calls) == 1 and len(plain_calls) == 2     # rejected once, never retried


def test_wellfound_note_skips_direct_ollama_when_switched_off(chain_cfg, monkeypatch):
    from engine.ai import llm_handler
    from personal.wellfound.scraper import auto_apply

    monkeypatch.setitem(chain_cfg.ENABLED_AI_PROVIDERS, "ollama", False)
    monkeypatch.setattr(llm_handler, "_generate_text", lambda *a, **k: (None, "templates"))

    def must_not_call(*a, **k):
        raise AssertionError("Ollama is switched off — must not be called")

    monkeypatch.setattr(auto_apply.requests, "post", must_not_call)
    note = auto_apply._generate_intro_note({"title": "SRE", "company": "Acme"}, "T", "DevOps Engineer",
                                           "AWS, Kubernetes", "2 years", "http://localhost:11434", "m")
    assert len(note.split()) >= 10                            # profile template used


def test_bad_claude_max_tokens_does_not_break_config(monkeypatch):
    monkeypatch.setitem(Config._ENV, "CLAUDE_MAX_TOKENS", "16k")
    import engine.core.config as config_mod
    monkeypatch.setitem(config_mod._INITIAL_SHELL_ENV, "CLAUDE_MAX_TOKENS", "16k")
    try:
        Config.load()
        assert Config.CLAUDE_MAX_TOKENS == 16000
    finally:
        config_mod._INITIAL_SHELL_ENV.pop("CLAUDE_MAX_TOKENS", None)
        Config.load()


def test_claude_bad_key_disables_for_the_run(claude, monkeypatch):
    import anthropic

    mod, cfg = claude
    client, sink = _fake_client(anthropic.AuthenticationError.__new__(anthropic.AuthenticationError))
    monkeypatch.setattr(mod, "_get_client", lambda c: client)
    assert mod.generate("prompt", cfg) is None
    assert mod.generate("prompt", cfg) is None
    assert len(sink) == 1                            # second call skipped without hitting the API
