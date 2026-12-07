"""
engine/research/safety.py
Company Intel uses the project-wide guardrails (engine/ai/guardrails.py); kept as an import shim.
"""

from engine.ai.guardrails import INJECTION_RE, UNTRUSTED_NOTE, neutralize  # noqa: F401
