"""
engine/radar/engage.py
Meaningful engagement: the AI picks saved posts where you can add something real and writes one short reply for each.
Code (and an AI judge) checks every reply before it can be posted. Platform-neutral: the X bot posts the approved ones
(personal/x/scraper/commenter.py).

  choose   posts first seen in the last X_ENGAGE_MAX_AGE_HOURS (48); never an author you replied to in the last
           X_ENGAGE_AUTHOR_DAYS (30), your own posts, politics, tragedy, giveaways, job seekers or self-promotion.
           The AI rates "can you add something real" and "is the author worth knowing" (0-10 each) and picks an angle.
  write    1-3 sentences about something specific in the post: no hashtags, links, @mentions, flattery openers,
           "DM me" or selling
  gate     code rejects a generic reply, fewer than 2 meaningful words shared with the post, a technology or number
           that is in neither the post nor your profile, anything too close to your last 50 replies, selling, and
           every usual AI-output problem (links, emails, phones, secrets, placeholders, AI self-talk). The AI judge
           then asks "would a thoughtful person post this as it is?". One rewrite; if that fails too, nothing is posted.
  pace     at most X_COMMENTS_PER_DAY (5) in any 24 hours, 20-60 minutes apart (random). Review mode by default;
           auto mode only after a week of reviewed replies, and back to review for a week after any check page.
"""

from __future__ import annotations

import json
import random
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher

from engine.ai.guardrails import UNTRUSTED_NOTE, fence, neutralize, output_problems

VERSION = 1
ANGLES = ("answer", "question", "experience", "pointer", "interest")
AVOID_CLASSES = ("job_seeker",)
AVOID_TYPES = ("self_promo_job_seeker", "spam_or_giveaway")
TRIAL_DAYS = 7                       # review-only days before auto mode, and after a check page
MIN_SHARED_TERMS = 2
SIMILAR = 0.75                       # replies this close to one of your last 50 are rejected

_SENSITIVE = re.compile(
    r"\b(?:elections?|voting|vote for|bjp|congress party|aam aadmi|modi|rahul gandhi|trump|biden|kamala|democrats?|"
    r"republicans?|left[- ]wing|right[- ]wing|politics|political|politicians?|war|genocide|terroris[mt]s?|"
    r"passed away|rest in peace|rip|r\.i\.p|condolences?|tragedy|tragic|funeral|earthquake|riots?|"
    r"giveaways?|give away|airdrops?|retweet to win|rt to win|follow (?:&|and) (?:rt|retweet)|win a free|nft drop)\b",
    re.IGNORECASE)
_GENERIC = re.compile(
    r"\b(?:great|nice|awesome|amazing|excellent|good|cool|interesting|insightful|helpful|fantastic|brilliant|"
    r"wonderful|solid) (?:post|thread|point|share|read|take|insights?|work|stuff|one)\b|\bwell said\b|\bso true\b|"
    r"\blove (?:this|it|that)\b|\bthanks? (?:you )?for sharing\b|\bcongrat\w*|\bspot on\b|"
    r"\bthis is (?:great|amazing|awesome|gold|huge)\b|\bkeep (?:it up|up the good work)\b|\bcouldn'?t agree more\b|"
    r"\bgame[- ]?changer\b|\bmind[- ]?blown\b", re.IGNORECASE)
_FLATTERY_OPEN = re.compile(
    r"^\W*(?:great|love|loved|loving|amazing|awesome|congrats|congratulations|what a|wow|nice|brilliant|fantastic|"
    r"excellent|incredible|so true|well said|this is (?:great|amazing|gold)|totally agree|absolutely)\b",
    re.IGNORECASE)
_SELLING = re.compile(
    r"\b(?:dm me|dm'?d you|check (?:out )?my (?:profile|bio|website|product|resume|portfolio|newsletter)|"
    r"link in (?:my )?bio|hire me|my resume|my cv|book a call|sign up|discount|promo code|our (?:product|service|"
    r"platform|agency|tool)|we offer|i offer|my services|free trial|buy now|subscribe to|follow me)\b", re.IGNORECASE)
_HASHTAG = re.compile(r"(?<![\w&])#[A-Za-z_]\w*")
_MENTION = re.compile(r"(?<!\w)@\w{1,15}")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_WORD = re.compile(r"[a-z][a-z0-9+#]*(?:[./-][a-z0-9+#]+)*")

_STOP_TEXT = """
a about above after again against all also am an and any are aren't as at be because been before being below
between both but by can can't cannot could couldn't did didn't do does doesn't doing don't down during each even
ever every few for from further get gets got had hadn't has hasn't have haven't having he her here hers him his how
i i'd i'll i'm i've if in into is isn't it it's its itself just know let let's like lot lots made make makes many
me might more most much must my myself need needs new no nor not now of off on once one only or other our ours out
over own really right same see she should shouldn't so some something still such sure take than that that's the
their theirs them then there there's these they they're thing things think this those though through time to too
try under until up use used using very want was wasn't way we we're well were what what's when where which while
who why will with won't would wouldn't yes yet you you'd you'll you're you've your yours yourself
"""
STOP = set(_STOP_TEXT.split())

# Technologies a reply could claim experience with. One the reply names that is in neither the post nor your profile
# is treated as an invented claim.
TECH = (
    "kubernetes", "k8s", "docker", "terraform", "pulumi", "ansible", "helm", "argocd", "argo cd", "flux", "jenkins",
    "github actions", "gitlab ci", "circleci", "aws", "gcp", "azure", "eks", "gke", "aks", "ec2", "s3", "lambda",
    "cloudformation", "cloudflare", "vercel", "nginx", "envoy", "istio", "linkerd", "karpenter", "prometheus", "grafana",
    "datadog", "splunk", "opentelemetry", "jaeger", "loki", "elk", "elasticsearch", "kafka", "rabbitmq", "redis",
    "postgres", "postgresql", "mysql", "mongodb", "dynamodb", "cassandra", "clickhouse", "snowflake", "spark",
    "airflow", "dbt", "vault", "python", "golang", "java", "rust", "typescript", "javascript", "node.js", "nodejs",
    "react", "next.js", "django", "flask", "fastapi", "spring", "c++", "kotlin", "swift", "linux", "bash",
    "pytorch", "tensorflow", "jax", "cuda", "triton", "vllm", "ray", "kubeflow", "mlflow", "hugging face",
    "huggingface", "langchain", "langgraph", "llamaindex", "ollama", "pinecone", "weaviate", "qdrant", "chroma",
    "pgvector", "openai", "anthropic", "claude", "gpt-4", "llama", "mistral", "gemini", "rag", "mcp", "ros",
    "solidity", "ethereum", "graphql", "grpc", "websocket", "webassembly", "wasm",
)
_TECH_RE = re.compile(r"(?<![\w.+#-])(" + "|".join(re.escape(t) for t in sorted(TECH, key=len, reverse=True))
                      + r")(?![\w+#-])", re.IGNORECASE)


# ── choosing posts ──────────────────────────────────────────────


def _aware(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        dt = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def age_hours(post: dict, now: datetime | None = None) -> float | None:
    """Hours since the post was written (its time on X; else when it was first saved)."""
    when = _aware(post.get("created_at")) or _aware(post.get("first_seen"))
    if when is None:
        return None
    return ((now or datetime.now(UTC)) - when).total_seconds() / 3600


def skip_reason(post: dict, recent_authors: set[str], own_handle: str = "", max_age_hours: float = 48.0,
                now: datetime | None = None) -> str:
    """Why a post is never replied to ('' = it can be)."""
    text = post.get("text") or ""
    a = post.get("analysis") or {}
    if not text.strip():
        return "no text"
    if a.get("status") != "analysed":
        return "not analysed yet"
    if a.get("hiring_class") in AVOID_CLASSES or set(a.get("post_types") or []) & set(AVOID_TYPES):
        return "a job seeker, self-promotion or a giveaway"
    handle = ((post.get("author") or {}).get("handle") or "").lower()
    if not handle:
        return "no author"
    if own_handle and handle == own_handle.lstrip("@").lower():
        return "your own post"
    if handle in recent_authors:
        return "you replied to this author recently"
    age = age_hours(post, now)
    if age is None or age > max_age_hours:
        return f"older than {max_age_hours:g} hours"
    if _SENSITIVE.search(text):
        return "politics, tragedy or a giveaway"
    return ""


# ── the AI's choice and reply ───────────────────────────────────

CHOOSE_PROMPT = """You help a job seeker and builder take part in conversations on X in a useful, honest way.
For EACH post decide whether they can add something real, using ONLY their profile, and if so write one reply.

{untrusted_note}

Their profile (the only facts you may use about them): {profile}

For each post:
  can_add 0-10       can THEY add something specific here (a fix, a sharp question, a real experience)?
  worth_knowing 0-10 is the author worth knowing for them (founder, CTO, hiring manager, builder in their field)?
  angle, one of:
    answer      a specific fix for the problem in the post, from their skills
    question    one sharp question about the author's approach
    experience  a fact from their profile that adds to the post
    pointer     a useful pointer (a technique or a tool's feature), without a link
    interest    interest in the role: ONLY for a real job opening that matches their skills
  reply: 1 to 3 short sentences, plain and natural, about something specific in the post.
    - no hashtags, links, emails, phone numbers or @mentions
    - never open with praise ("Great post", "Love this", "Congrats", "Amazing")
    - no "DM me", no selling, no asking for a job (except the interest angle, politely)
    - never claim anything the profile does not say: no invented years, companies, numbers, tools or projects
If they can't add anything real, give can_add 0 and an empty reply.

Answer with JSON only, no other text:
{{"results": [{{"id": "<post id>", "can_add": 0, "worth_knowing": 0, "angle": "question", "reply": "",
  "uses": "the profile fact the reply uses, or empty"}}]}}

Posts:
{posts}
"""

REWRITE_PROMPT = """You rewrite replies that a person wants to post on X, so they pass the checks listed with each one.

{untrusted_note}

Their profile (the only facts you may use about them): {profile}

Rules: 1 to 3 short sentences about something specific in the post; no hashtags, links, emails, phone numbers or
@mentions; never open with praise; no "DM me" or selling; never claim anything the profile does not say. If the reply
can't be fixed, return an empty reply.

Answer with JSON only: {{"results": [{{"id": "<post id>", "reply": ""}}]}}

Items:
{items}
"""

JUDGE_PROMPT = """You check replies a person wants to post on X. For EACH one: would a thoughtful person post it as it
is? Say no (ok false) when it is generic or vague, flattering, salesy, off-topic, sounds automated, or claims something
their profile does not say.

{untrusted_note}

Their profile: {profile}

Answer with JSON only: {{"results": [{{"id": "<post id>", "ok": true, "reason": "a few words"}}]}}

Items:
{items}
"""


def _post_block(post: dict) -> str:
    author = post.get("author") or {}
    head = f"id: {post['post_id']} | author: {author.get('name', '')} @{author.get('handle', '')}"
    a = post.get("analysis") or {}
    about = ", ".join(x for x in [a.get("hiring_class") or "", (a.get("author") or {}).get("person_role") or ""] if x)
    return f"{neutralize(head, 200)}{(' | ' + neutralize(about, 80)) if about else ''}\n" \
           f"{fence('post', post.get('text') or '', 1500)}"


def _item_block(post: dict, reply: str, problems: list[str] | None = None) -> str:
    out = f"{_post_block(post)}\n{fence('reply', reply, 600)}"
    if problems:
        out += "\nChecks it failed: " + neutralize("; ".join(problems), 400)
    return out


def _parse(raw: str | None) -> dict[str, dict]:
    from engine.radar.analyse import parse_answer
    return parse_answer(raw)


def _int(value, low: int = 0, high: int = 10) -> int:
    try:
        return max(low, min(high, int(float(value))))
    except (TypeError, ValueError):
        return low


def _clean(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().strip('"').strip()


# ── the gate (code) ─────────────────────────────────────────────


def terms(text: str) -> set[str]:
    """Meaningful lower-case words (no stop words, at least 3 letters)."""
    return {w.strip(".-/") for w in _WORD.findall((text or "").lower())
            if len(w.strip(".-/")) >= 3 and w.strip(".-/") not in STOP}


def sentences(text: str) -> int:
    return len([s for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s.strip()])


def comment_problems(reply: str, post: dict, profile_text: str, recent: list[str] | None = None,
                     angle: str = "", your_skills: list[str] | None = None) -> list[str]:
    """Why a reply can't be posted (empty = it passes the code checks)."""
    text = _clean(reply)
    post_text = post.get("text") or ""
    problems = output_problems(text, min_words=5, max_words=60)
    if not text:
        return ["empty"]
    if sentences(text) > 3:
        problems.append("more than 3 sentences")
    if _FLATTERY_OPEN.search(text):
        problems.append("opens with praise")
    if _GENERIC.search(text):
        problems.append("generic phrase")
    if _SELLING.search(text):
        problems.append("selling or asking to be contacted")
    if _HASHTAG.search(text):
        problems.append("hashtag")
    if _MENTION.search(text):
        problems.append("@mention")
    shared = terms(text) & terms(post_text)
    if len(shared) < MIN_SHARED_TERMS:
        problems.append(f"not specific to the post ({len(shared)} meaningful words shared, needs {MIN_SHARED_TERMS})")
    known = f"{post_text}\n{profile_text}".lower()
    invented = sorted({m.group(1).lower() for m in _TECH_RE.finditer(text)
                       if not re.search(r"(?<![\w.+#-])" + re.escape(m.group(1).lower()) + r"(?![\w+#-])", known)})
    if invented:
        problems.append(f"names {', '.join(invented[:3])}, which is in neither the post nor your profile")
    numbers = [n for n in _NUMBER.findall(text) if n not in known]
    if numbers:
        problems.append(f"numbers in neither the post nor your profile: {', '.join(numbers[:3])}")
    if angle == "interest":
        a = post.get("analysis") or {}
        asked = {s.lower() for s in (a.get("job") or {}).get("skills") or []}
        if a.get("hiring_class") != "confirmed_opening" or not asked & {s.lower() for s in your_skills or []}:
            problems.append("interest only on a confirmed opening that matches your skills")
    low = text.lower()
    for old in recent or []:
        if old and SequenceMatcher(None, low, old.lower()).ratio() >= SIMILAR:
            problems.append("too close to one of your recent replies")
            break
    return problems


# ── drafting: choose → write → gate → one rewrite → gate ────────


def draft_comments(posts: list[dict], profile: str, profile_text: str,
                   generate: Callable[[str], tuple[str | None, str]], recent: list[str] | None = None,
                   your_skills: list[str] | None = None, limit: int = 10, batch: int = 8, min_can_add: int = 6,
                   judge: Callable[[str], tuple[str | None, str]] | None = None) -> list[dict]:
    """
    Records for x_engagement: status 'drafted' (passed every check, waits for your approval) or 'skipped' (the
    problems say why). Posts the AI can't add anything to get no record, so they may be considered again.
    """
    by_id = {p["post_id"]: p for p in posts}
    picks: list[dict] = []
    for i in range(0, len(posts), max(1, batch)):
        chunk = posts[i:i + batch]
        try:
            raw, _ = generate(CHOOSE_PROMPT.format(untrusted_note=UNTRUSTED_NOTE, profile=profile,
                                                   posts="\n\n".join(_post_block(p) for p in chunk)))
        except Exception:
            continue
        shown = {p["post_id"] for p in chunk}
        for pid, r in _parse(raw).items():
            if pid not in shown:
                continue
            reply, can_add = _clean(r.get("reply")), _int(r.get("can_add"))
            if not reply or can_add < min_can_add:
                continue
            angle = str(r.get("angle") or "").strip().lower()
            picks.append({"post": by_id[pid], "reply": reply, "angle": angle if angle in ANGLES else "question",
                          "can_add": can_add, "worth_knowing": _int(r.get("worth_knowing")),
                          "uses": _clean(r.get("uses"))[:200]})
    picks.sort(key=lambda x: (-(x["can_add"] + x["worth_knowing"]), -x["can_add"]))
    chosen: list[dict] = []
    authors: set[str] = set()
    for pk in picks:
        handle = ((pk["post"].get("author") or {}).get("handle") or "").lower()
        if handle in authors:
            continue
        authors.add(handle)
        chosen.append(pk)
        if len(chosen) >= limit:
            break

    accepted = list(recent or [])

    def gate(items: list[dict]) -> None:
        for it in items:
            it["problems"] = comment_problems(it["reply"], it["post"], profile_text, accepted, it["angle"], your_skills)
        if judge is not None:
            ok = [it for it in items if not it["problems"]]
            for pid, verdict in _judge(ok, profile, judge).items():
                for it in ok:
                    if it["post"]["post_id"] == pid and verdict:
                        it["problems"].append(f"AI judge: {verdict}")
        for it in items:
            if not it["problems"]:
                accepted.append(it["reply"])

    gate(chosen)
    failed = [it for it in chosen if it["problems"]]
    if failed:
        for pid, text in _rewrite(failed, profile, generate).items():
            for it in failed:
                if it["post"]["post_id"] == pid:
                    it.update(first=it["reply"], first_problems=it["problems"], reply=text, rewritten=True)
        retry = [it for it in failed if it.get("rewritten")]
        gate(retry)
    return [record(it) for it in chosen]


def _judge(items: list[dict], profile: str, judge: Callable[[str], tuple[str | None, str]]) -> dict[str, str]:
    """post id → why the judge said no ('' = yes). A judge that can't answer says no to nothing."""
    if not items:
        return {}
    try:
        raw, _ = judge(JUDGE_PROMPT.format(untrusted_note=UNTRUSTED_NOTE, profile=profile,
                                           items="\n\n".join(_item_block(it["post"], it["reply"]) for it in items)))
    except Exception:
        return {}
    out = {}
    for pid, r in _parse(raw).items():
        ok = r.get("ok")
        if ok is False or str(ok).strip().lower() in ("false", "no", "0"):
            out[pid] = _clean(r.get("reason"))[:120] or "would not post it"
    return out


def _rewrite(items: list[dict], profile: str, generate: Callable[[str], tuple[str | None, str]]) -> dict[str, str]:
    try:
        raw, _ = generate(REWRITE_PROMPT.format(untrusted_note=UNTRUSTED_NOTE, profile=profile, items="\n\n".join(
            _item_block(it["post"], it["reply"], it["problems"]) for it in items)))
    except Exception:
        return {}
    return {pid: _clean(r.get("reply")) for pid, r in _parse(raw).items() if _clean(r.get("reply"))}


def record(it: dict) -> dict:
    post = it["post"]
    author = post.get("author") or {}
    rec = {"post_id": post["post_id"], "post_url": post.get("post_url") or "",
           "author": {"handle": author.get("handle") or "", "name": author.get("name") or ""},
           "author_lc": (author.get("handle") or "").lower(), "post_text": (post.get("text") or "")[:500],
           "post_created_at": post.get("created_at") or "", "post_first_seen": post.get("first_seen"),
           "text": it["reply"], "angle": it["angle"], "can_add": it["can_add"], "worth_knowing": it["worth_knowing"],
           "quality": it["can_add"] + it["worth_knowing"], "uses": it.get("uses", ""),
           "status": "skipped" if it["problems"] else "drafted", "problems": it["problems"],
           "rewritten": bool(it.get("rewritten")), "version": VERSION}
    if it.get("rewritten"):
        rec["first_try"] = {"text": it.get("first", ""), "problems": it.get("first_problems", [])}
    return rec


# ── pace and mode ───────────────────────────────────────────────


def wait_seconds(posted_last_24h: int, per_day: int, last_posted_at, gap_min_minutes: float,
                 now: datetime | None = None) -> float | None:
    """Seconds to wait before the next reply may be posted; None = not again today (the 24-hour cap is reached)."""
    if posted_last_24h >= per_day:
        return None
    last = _aware(last_posted_at)
    if last is None:
        return 0.0
    left = gap_min_minutes * 60 - ((now or datetime.now(UTC)) - last).total_seconds()
    return max(0.0, left)


def next_gap(gap_min_minutes: float, gap_max_minutes: float) -> float:
    """A random gap between two replies, in seconds."""
    low = max(1.0, gap_min_minutes)
    return random.uniform(low, max(low, gap_max_minutes)) * 60


def auto_allowed(mode: str, first_posted_at, forced_review_at, now: datetime | None = None) -> tuple[bool, str]:
    """(may replies be posted without your approval, why not)."""
    now = now or datetime.now(UTC)
    if (mode or "review").lower() != "auto":
        return False, "X_COMMENT_MODE is review"
    first, forced = _aware(first_posted_at), _aware(forced_review_at)
    if forced is not None and now - forced < timedelta(days=TRIAL_DAYS):
        return False, f"back to review for {TRIAL_DAYS} days after X showed a check on {forced:%d %b}"
    if first is None or now - first < timedelta(days=TRIAL_DAYS):
        return False, f"auto starts after {TRIAL_DAYS} days of replies you approved yourself"
    return True, ""


def profile_text(cfg) -> str:
    """Everything the gate accepts as yours: role, skills, target roles, experience, location."""
    parts = [getattr(cfg, "YOUR_ROLE", "") or "", getattr(cfg, "YOUR_SKILLS", "") or "",
             " ".join(getattr(cfg, "TARGET_ROLE_KEYWORDS", []) or []), getattr(cfg, "YOUR_LOCATION", "") or "",
             str(getattr(cfg, "MAX_TARGET_EXPERIENCE", "") or ""), getattr(cfg, "YOUR_EXPERIENCE", "") or "",
             getattr(cfg, "YOUR_PROJECTS", "") or ""]
    return json.dumps([p for p in parts if p])[:4000]


def profile_for_ai(cfg) -> str:
    """The profile the AI may use in a reply: the analysis summary plus your experience and projects (no contacts)."""
    from engine.radar.analyse import profile_summary
    extra = [f"experience: {cfg.YOUR_EXPERIENCE}" if getattr(cfg, "YOUR_EXPERIENCE", "") else "",
             f"projects: {cfg.YOUR_PROJECTS}" if getattr(cfg, "YOUR_PROJECTS", "") else ""]
    return profile_summary(cfg) + "".join(f"; {neutralize(x, 600)}" for x in extra if x)
