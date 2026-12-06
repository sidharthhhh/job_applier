"""
engine/ai/providers/bedrock.py
AWS Bedrock (Converse API with an API key / bearer token): call() and status().
"""

import re
import urllib.parse

from engine.core.config import Config
from engine.ai.providers.transport import SESSION, ProviderRateState, post_with_rate_limit

from engine.core.log import get_logger

log = get_logger(__name__)


STATE = ProviderRateState("Bedrock", pacing_sec=2.5)


def _extract_text(data: dict) -> str:
    content_blocks = data.get("output", {}).get("message", {}).get("content", [])
    return "".join(
        block.get("text", "") for block in content_blocks if isinstance(block, dict)
    )


def call(prompt: str, max_tokens: int = 550, temperature: float = 0.7, retries: int = 4) -> str | None:
    """Call AWS Bedrock Converse API using Bearer Token authentication (AWS_BEARER_TOKEN_BEDROCK)."""
    token = Config.AWS_BEARER_TOKEN_BEDROCK
    if not token:
        if not STATE.circuit_open:
            log.info("[Bedrock] AWS_BEARER_TOKEN_BEDROCK is not configured")
            STATE.circuit_open = True
        return None

    encoded_model = urllib.parse.quote(Config.BEDROCK_MODEL_ID, safe="")
    url = f"https://bedrock-runtime.{Config.AWS_BEDROCK_REGION}.amazonaws.com/model/{encoded_model}/converse"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    payload = {
        "messages": [{"role": "user", "content": [{"text": prompt}]}],
        "inferenceConfig": {"maxTokens": max_tokens, "temperature": temperature},
    }
    return post_with_rate_limit(
        STATE,
        url=url,
        headers=headers,
        payload=payload,
        model_label=Config.BEDROCK_MODEL_ID,
        extract_fn=_extract_text,
        retries=retries,
    )


def status() -> dict:
    """Check if AWS Bedrock API key is configured and endpoint is reachable."""
    model_id = Config.BEDROCK_MODEL_ID
    region = Config.AWS_BEDROCK_REGION
    token = Config.AWS_BEARER_TOKEN_BEDROCK

    if not token:
        return {
            "provider": "bedrock",
            "running": False,
            "configured_model": model_id,
            "region": region,
            "model_available": False,
            "available_models": [],
            "note": "AWS_BEARER_TOKEN_BEDROCK is missing in .env",
        }

    # Strip cross-region prefix (us./eu./apac./global.) when matching base foundation models
    base_model_id = re.sub(r"^(?:us|eu|apac|global)\.", "", model_id)

    try:
        resp = SESSION.get(
            f"https://bedrock.{region}.amazonaws.com/foundation-models",
            params={"byOutputModality": "TEXT"},
            headers={"Authorization": f"Bearer {token}"},
            timeout=5,
        )
        if resp.status_code == 200:
            models = [m.get("modelId", "") for m in resp.json().get("modelSummaries", [])]
            return {
                "provider": "bedrock",
                "running": True,
                "configured_model": model_id,
                "region": region,
                "model_available": any(base_model_id in m for m in models),
                "available_models": models[:10],
                "note": "Connected to AWS Bedrock",
            }
        if resp.status_code == 403:
            # Runtime-scoped Bedrock API keys may lack ListFoundationModels permission
            return {
                "provider": "bedrock",
                "running": True,
                "configured_model": model_id,
                "region": region,
                "model_available": True,
                "available_models": [],
                "note": "Bedrock key configured (runtime-scoped; model list check skipped)",
            }
        if resp.status_code == 401:
            return {
                "provider": "bedrock",
                "running": False,
                "configured_model": model_id,
                "region": region,
                "model_available": False,
                "available_models": [],
                "note": "AWS Bedrock API key rejected (HTTP 401 — check/regenerate key)",
            }
        return {
            "provider": "bedrock",
            "running": False,
            "configured_model": model_id,
            "region": region,
            "model_available": False,
            "available_models": [],
            "note": f"Unexpected HTTP {resp.status_code} from Bedrock",
        }
    except Exception as e:
        return {
            "provider": "bedrock",
            "running": False,
            "configured_model": model_id,
            "region": region,
            "model_available": False,
            "available_models": [],
            "note": f"Cannot reach AWS Bedrock in {region}: {e}",
        }
