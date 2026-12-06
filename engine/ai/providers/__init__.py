"""
One module per AI provider. Each REST provider has call(prompt, max_tokens, temperature) -> text or None and
status() -> readiness dict; engine/ai/router.py chains them in the configured order. claude.py (Anthropic SDK)
and assisted.py (you paste the prompt into ChatGPT / Claude / Gemini in your browser) load only when used.
"""
