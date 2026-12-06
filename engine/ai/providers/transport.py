"""
engine/ai/providers/transport.py
One HTTP session for the REST providers, with per-provider pacing, 429 backoff and a circuit breaker:
a bad key or an exhausted daily quota switches that provider off for the rest of the run.
"""

import random
import time

import requests

from engine.core.log import get_logger

log = get_logger(__name__)


SESSION = requests.Session()


class ProviderRateState:
    """Tracks pacing and circuit-breaker state for a rate-limited LLM API."""

    def __init__(self, name: str, pacing_sec: float):
        self.name = name
        self.default_pacing_sec = pacing_sec
        self.pacing_sec = pacing_sec
        self.last_call_ts = 0.0
        self.consecutive_429 = 0
        self.circuit_open = False

    def reset(self):
        self.pacing_sec = self.default_pacing_sec
        self.last_call_ts = 0.0
        self.consecutive_429 = 0
        self.circuit_open = False


def _is_daily_quota_error(err_msg: str) -> bool:
    low = err_msg.lower()
    # also OpenAI's out-of-credit 429 ("insufficient_quota"): retrying can't succeed this run
    return any(tok in low for tok in ("tokens per day", "requests per day", "perday", "daily", "insufficient_quota"))


def post_with_rate_limit(
    state: ProviderRateState,
    url: str,
    headers: dict,
    payload: dict,
    model_label: str,
    extract_fn,
    retries: int = 4,
    timeout: int = 60,
) -> str | None:
    """Shared HTTP POST helper with RPM pacing, 429 backoff, and circuit-breaker handling."""
    if state.circuit_open:
        return None

    saw_429 = False
    for attempt in range(1, retries + 1):
        elapsed = time.monotonic() - state.last_call_ts
        if state.last_call_ts > 0 and elapsed < state.pacing_sec:
            time.sleep(state.pacing_sec - elapsed)

        try:
            state.last_call_ts = time.monotonic()
            response = SESSION.post(url, headers=headers, json=payload, timeout=timeout)

            if response.status_code in (400, 401, 403, 404):
                err_msg = response.text[:300].replace("\n", " ")
                log.info(f"[{state.name}] HTTP {response.status_code} ({model_label}): {err_msg}")
                if response.status_code in (401, 403):
                    state.circuit_open = True
                return None

            if response.status_code == 429:
                saw_429 = True
                err_msg = response.text[:250].replace("\n", " ")
                if _is_daily_quota_error(err_msg):
                    state.circuit_open = True
                    log.info(
                        f"[{state.name}] ⚠️  Daily quota exhausted ({err_msg}) — "
                        f"disabling {state.name} for this run."
                    )
                    return None

                retry_after_raw = response.headers.get("Retry-After", "")
                try:
                    wait_s = max(3.0, float(retry_after_raw))
                except ValueError:
                    wait_s = (2 ** attempt) * 2.5 + random.uniform(0.5, 2.0)

                state.pacing_sec = min(10.0, state.pacing_sec + 1.5)
                log.info(f"[{state.name}] HTTP 429 throttled on attempt {attempt}/{retries} ({err_msg}) — waiting {wait_s:.1f}s")
                if attempt < retries:
                    time.sleep(wait_s)
                    continue
                break

            if response.status_code in (500, 502, 503, 504):
                log.info(f"[{state.name}] Transient HTTP {response.status_code} on attempt {attempt}/{retries}")
                if attempt < retries:
                    time.sleep(attempt * 2.0)
                    continue
                return None

            response.raise_for_status()
            resp_text = (extract_fn(response.json()) or "").strip()
            if resp_text:
                state.consecutive_429 = 0
                return resp_text
            log.info(f"[{state.name}] Empty response on attempt {attempt}/{retries}")
        except requests.exceptions.Timeout:
            log.info(f"[{state.name}] Timeout on attempt {attempt}/{retries}")
        except requests.exceptions.ConnectionError:
            log.info(f"[{state.name}] Connection error reaching {url.split('/v1')[0].split('/model')[0]}")
            return None
        except Exception as e:
            log.info(f"[{state.name}] Generation failed (attempt {attempt}/{retries}): {e}")

    if saw_429:
        state.consecutive_429 += 1
        if state.consecutive_429 >= 3:
            state.circuit_open = True
            log.info(
                f"[{state.name}] ⚠️  Repeated HTTP 429 throttling across 3 requests — "
                f"switching away from {state.name} for this run."
            )
    return None


def chat_completion_text(data: dict) -> str:
    choices = data.get("choices", [])
    if not choices:
        return ""
    return choices[0].get("message", {}).get("content", "").strip()
