"""Shared helpers for the logged-in browser bots (LinkedIn, X): persistent Chrome profile, navigation, pauses."""

from engine.browser.chrome import (
    STEALTH_JS,
    get_random_user_agent,
    get_random_viewport,
    human_pause,
    open_persistent_context,
    resilient_goto,
    show_banner,
)

__all__ = [
    "STEALTH_JS",
    "get_random_user_agent",
    "get_random_viewport",
    "human_pause",
    "open_persistent_context",
    "resilient_goto",
    "show_banner",
]
