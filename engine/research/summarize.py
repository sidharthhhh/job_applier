"""
engine/research/summarize.py
AI company & product summary, written ONLY from text crawled off the company's own site
(plus YC / GitHub facts). Uses the shared AI chain (Bedrock → Gemini → Grok → Ollama).
Also explains how the active candidate profile fits the company — useful for outreach.
"""

from __future__ import annotations

import json
import re
import threading

from engine.research.safety import UNTRUSTED_NOTE, neutralize

# AI providers have their own rate limits: research runs in parallel, summaries run one at a time
_AI_LOCK = threading.Lock()

SUMMARY_FIELDS = ("one_liner", "overview", "products", "target_customers", "use_cases", "business_model",
                  "pricing_model", "industries", "tech_keywords", "candidate_fit")

PROMPT = """You are a precise analyst. Using ONLY the source material below, describe the company and its products.
Never invent facts. If something is not stated in the material, use "" or [].
{untrusted_note}

Return ONE JSON object (no markdown, no commentary) with exactly these keys:
{{
  "one_liner": "what the company does, max 20 words",
  "overview": "2-3 sentences: what they build, for whom, and why it matters",
  "products": [{{"name": "...", "description": "max 25 words", "key_features": ["max 5 short features"]}}],
  "target_customers": "who buys/uses it (e.g. platform teams at mid-size SaaS companies)",
  "use_cases": ["max 5 short use cases"],
  "business_model": "B2B SaaS | B2C | open-core | marketplace | services | ... (only if evident)",
  "pricing_model": "free tier / trial / per seat / usage-based / enterprise ... (only if evident)",
  "industries": ["max 4"],
  "tech_keywords": ["technologies/platforms they build on or for, max 10"],
  "candidate_fit": "1-2 sentences on how a {role} with skills in {skills} could contribute here (grounded in the material)"
}}

<source_material company="{name}" domain="{domain}">
{material}
</source_material>
"""


def build_material(profile: dict, page_texts: dict[str, str], limit: int = 7000) -> str:
    """Compact, labelled source text: meta + YC + structured products + product/pricing/about pages."""
    parts = []
    company = profile.get("company") or {}
    if company.get("tagline") or company.get("meta_description"):
        parts.append(f"[Homepage] {company.get('tagline') or ''} — {company.get('meta_description') or ''}")
    yc = profile.get("yc") or {}
    if yc.get("one_liner") or yc.get("description"):
        parts.append(f"[YC profile] {yc.get('one_liner') or ''}. {yc.get('description') or ''}")
    if (profile.get("board_info") or {}).get("pitch"):
        parts.append(f"[Wellfound pitch] {profile['board_info']['pitch']}")
    for p in (profile.get("product") or {}).get("products", []):
        parts.append(f"[Product] {p.get('name')}: {p.get('description') or ''}")
    feats = (profile.get("product") or {}).get("features") or []
    if feats:
        parts.append("[Feature headings] " + "; ".join(feats))
    for repo in (profile.get("github") or {}).get("top_repos", [])[:3]:
        parts.append(f"[Open-source repo] {repo['name']} ({repo.get('stars', 0)}★, {repo.get('language') or '?'}): "
                     f"{repo.get('description') or ''}")
    budget = max(0, limit - sum(len(x) for x in parts))
    for kind in ("product", "home", "launch", "pricing", "about", "updates", "customers"):
        text = page_texts.get(kind)
        if text and budget > 300:
            chunk = text[: min(len(text), budget // 2 if kind != "pricing" else 1200)]
            parts.append(f"[{kind.title()} page] {chunk}")
            budget -= len(chunk)
    # Every part is third-party text: neutralise injection attempts before it reaches the model
    return "\n".join(neutralize(x, limit) for x in parts)[:limit]


def _parse_json(raw: str) -> dict | None:
    if not raw:
        return None
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(raw[start: end + 1])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _clean(data: dict) -> dict:
    out: dict = {}
    for key in SUMMARY_FIELDS:
        val = data.get(key)
        if key == "products":
            prods = []
            for p in val or []:
                if isinstance(p, dict) and str(p.get("name") or "").strip():
                    prods.append({"name": str(p["name"]).strip()[:80],
                                  "description": str(p.get("description") or "").strip()[:300],
                                  "key_features": [str(f).strip()[:80] for f in (p.get("key_features") or []) if str(f).strip()][:5]})
            out[key] = prods[:6]
        elif isinstance(val, list):
            out[key] = [str(v).strip()[:80] for v in val if str(v).strip()][:10]
        elif isinstance(val, str):
            out[key] = val.strip()[:600]
        else:
            out[key] = [] if key in ("use_cases", "industries", "tech_keywords") else ""
    return out


def ai_summary(profile: dict, page_texts: dict[str, str], role: str, skills: str, generate=None) -> dict | None:
    """Returns the cleaned summary dict, or None if no AI provider answered / material is too thin."""
    material = build_material(profile, page_texts)
    if len(material) < 200:
        return None
    if generate is None:
        from functools import partial

        from engine.ai.router import generate_text
        generate = partial(generate_text, purpose="summary",
                           label=f"Company summary for {profile.get('name') or profile.get('domain')}")
    safe_name = neutralize(profile.get("name") or profile.get("domain") or "", 80).replace('"', "'")
    prompt = PROMPT.format(role=role or "software engineer", skills=(skills or "")[:300], untrusted_note=UNTRUSTED_NOTE,
                           name=safe_name, domain=neutralize(profile.get("domain") or "", 120).replace('"', "'"),
                           material=material)
    with _AI_LOCK:
        raw = generate(prompt, max_tokens=900, temperature=0.2)
    data = _parse_json(raw or "")
    return _clean(data) if data else None
