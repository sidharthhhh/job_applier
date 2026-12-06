"""
engine/ai/form_answers.py
Answer job-application form questions (Wellfound and other ATS forms) from the ACTIVE candidate profile.

  1. Rules    — contact details, social links (from the profile), salary, notice period, experience,
                work authorization / sponsorship, relocation, consent, EEO (always "prefer not to say").
  2. AI       — every remaining question in ONE request per form; option questions must use an offered option.
  3. Fallback — a sensible generic answer; a text box never gets a bare "Yes", and an unknown yes/no question
                is left unanswered rather than guessed (claiming skills or rights you don't have is worse
                than skipping a job).

Question dicts (built by the page script):
  {"qid", "kind": text|textarea|number|email|tel|url|radio|select|checkbox|checkboxes,
   "question", "options": [...], "required": bool, "maxlength": int|None}
Answers: {qid: {"value": str | list[str] | bool, "source": rule|ai|fallback|missing}}
Form text is untrusted (fenced for the AI); AI answers pass the guardrails before anything is typed.
"""

from __future__ import annotations

import json
import re

from engine.ai.guardrails import UNTRUSTED_NOTE, fence, neutralize, output_problems

OPTION_KINDS = {"radio", "select"}
TEXT_KINDS = {"text", "textarea", "number", "email", "tel", "url"}


def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def _num(text) -> float | None:
    m = re.search(r"\d+(?:\.\d+)?", str(text or ""))
    return float(m.group(0)) if m else None


# ── Options ─────────────────────────────────────────────────
def find_option(options: list[str], pattern: str) -> str | None:
    for opt in options:
        if re.search(pattern, _norm(opt)):
            return opt
    return None


def yes_option(options):
    return find_option(options, r"^(yes|y|true|i am|i do|i have|i agree|i can|i will|absolutely)\b")


def no_option(options):
    return find_option(options, r"^(no|n|false|i am not|i do not|i don't|i have not|i cannot|not)\b")


def is_yes_no(options) -> bool:
    return bool(options) and yes_option(options) is not None and no_option(options) is not None


def match_option(answer, options: list[str]) -> str | None:
    """AI answer → one of the offered options (exact, then unique containment)."""
    a = _norm(answer)
    if not a:
        return None
    for opt in options:
        if _norm(opt) == a:
            return opt
    def within(small: str, big: str) -> bool:          # whole words only: "no" must not match "not sure"
        return bool(small) and re.search(r"(?<![a-z0-9])" + re.escape(small) + r"(?![a-z0-9])", big) is not None

    hits = [o for o in options if within(a, _norm(o)) or within(_norm(o), a)]
    return hits[0] if len(hits) == 1 else None


# ── Social links ────────────────────────────────────────────
SOCIAL_PATTERNS = [                     # specific platforms before the generic "website / portfolio"
    ("linkedin", r"linked\s*in"),
    ("github", r"git\s*hub"),
    ("gitlab", r"git\s*lab"),
    ("twitter", r"twitter|\bx\.com\b|\bx (?:profile|handle|account|url)\b|\(formerly twitter\)"),
    ("leetcode", r"leet\s*code"),
    ("hackerrank", r"hacker\s*rank"),
    ("stackoverflow", r"stack\s*overflow"),
    ("kaggle", r"kaggle"),
    ("dribbble", r"dribbble"),
    ("behance", r"behance"),
    ("youtube", r"youtube"),
    ("blog", r"\bblog\b|\bmedium\b|substack|dev\.to|hashnode"),
    ("resume", r"(?:resume|\bcv\b).*(?:link|url)|(?:link|url).*(?:resume|\bcv\b)"),
    ("portfolio", r"portfolio|personal (?:web)?site|\bwebsite\b|personal page|homepage"),
]
ALL_LINKS_RE = (r"(?:other|any|additional|relevant)\s+(?:links?|urls?|profiles?)|social\s*(?:media)?\s*(?:links?|profiles?|handles?)"
                r"|online (?:presence|profiles?)|links? to (?:your )?(?:work|projects?)|where can we (?:see|find) your work")


def social_answer(q: str, p: dict) -> tuple[str, str] | None:
    """(value, source) for a link question, or None if it isn't one."""
    links = p.get("socials") or {}
    if re.search(ALL_LINKS_RE, q):
        lines = [f"{name.title()}: {url}" for name, url in links.items() if name != "resume"]
        return ("\n".join(lines), "rule") if lines else ("", "missing")
    for platform, pattern in SOCIAL_PATTERNS:
        if re.search(pattern, q):
            if links.get(platform):
                return links[platform], "rule"
            if platform == "portfolio":                  # no portfolio site: GitHub / LinkedIn show the work
                alt = links.get("github") or links.get("linkedin")
                return (alt, "rule") if alt else ("", "missing")
            return "", "missing"
    return None


# ── Profile facts ───────────────────────────────────────────
COUNTRIES = {
    # bare "us" is NOT a country here ("work with us"); only explicit forms count
    "united states": "United States", "usa": "United States", "u.s.": "United States", "u.s.a.": "United States",
    "the us": "United States", "in us": "United States",
    "america": "United States", "united kingdom": "United Kingdom", "uk": "United Kingdom", "u.k.": "United Kingdom",
    "britain": "United Kingdom", "canada": "Canada", "germany": "Germany", "european union": "EU", "eu": "EU",
    "europe": "EU", "australia": "Australia", "singapore": "Singapore", "uae": "UAE", "united arab emirates": "UAE",
    "dubai": "UAE", "india": "India", "netherlands": "Netherlands", "france": "France", "ireland": "Ireland",
    "israel": "Israel", "japan": "Japan", "spain": "Spain", "poland": "Poland", "brazil": "Brazil", "mexico": "Mexico",
}


def mentioned_country(q: str) -> str | None:
    for key, name in sorted(COUNTRIES.items(), key=lambda kv: -len(kv[0])):
        if re.search(r"(?<![a-z])" + re.escape(key) + r"(?![a-z])", q):
            return name
    return None


def authorized_in(country: str | None, p: dict) -> bool:
    if not country:
        return True          # no country named: remote role / contractor from own country
    allowed = {COUNTRIES.get(_norm(c), c) for c in p.get("work_authorized_countries") or []}
    return country in allowed


_GENERIC_SKILL_WORDS = {"software", "the", "this", "a", "an", "industry", "professional", "relevant", "total", "work",
                        "working", "field", "role", "similar", "related", "engineering", "development", "it",
                        "experience", "exp", "years", "year", "overall", "your", "full-time", "hands-on"}


def years_for(q: str, p: dict) -> float:
    """Years the candidate can truthfully claim for what the question asks about."""
    total = _num(p.get("exp_years")) or 0.0
    for skill in p.get("skills_list") or []:
        s = _norm(skill)
        if s and (re.search(r"(?<![a-z0-9])" + re.escape(s) + r"(?![a-z0-9])", q)):
            return total
    # "years of experience with Rust": check every "in/with/of/using …" phrase; the first one naming a
    # real (non-generic) thing that isn't a profile skill gets OTHER_SKILL_YEARS
    # lookahead so overlapping phrases are all seen ("years of experience" + "experience with rust")
    for m in re.finditer(r"(?=(?:experience|years?)\s+(?:in|with|of|using|on)\s+([a-z0-9+#./\-]{1,30}))", q):
        if _norm(m.group(1)).rstrip("?.,") not in _GENERIC_SKILL_WORDS:
            return _num(p.get("other_skill_years")) or 1.0
    return total


def _range_contains(option: str, value: float) -> bool:
    o = _norm(option)
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", o)]
    if not nums:
        return False
    if re.search(r"less than|under|below|<", o):
        return value < nums[0]
    if re.search(r"\+|more than|over|above|or more|>", o) and len(nums) == 1:
        return value >= nums[0]
    if len(nums) >= 2:
        return nums[0] <= value <= nums[1]
    return value == nums[0]


def _days(text: str) -> float | None:
    t = _norm(text)
    if re.search(r"immediate|asap|right away|now\b|0 days?", t):
        return 0.0
    n = _num(t)
    if n is None:
        return None
    return n * (30 if "month" in t else 7 if "week" in t else 1)


# ── 1. Rules ────────────────────────────────────────────────
EEO_RE = (r"\bgender\b|\bethnicit|\brace\b|\bracial\b|\bveteran status\b|protected veteran|\bdisabilit"
          r"|sexual orientation|\bpronouns?\b|\bhispanic\b|\blatino\b")
CONSENT_RE = (r"consent|\bagree\b|terms|privacy|acknowledge|certify|confirm (?:that )?(?:the )?(?:information|details)"
              r"|accurate and complete|i understand")


def rule_answer(q: dict, p: dict, job: dict) -> tuple[object, str] | None:
    kind, options = q["kind"], q.get("options") or []
    text = _norm(q.get("question")) + " " + _norm(q.get("placeholder"))

    # EEO: never answered on the candidate's behalf beyond "prefer not to say"
    if re.search(EEO_RE, text):
        if kind in OPTION_KINDS:
            opt = find_option(options, r"prefer not|decline|don't wish|do not wish|not to (?:say|disclose|answer)|rather not")
            return (opt, "rule") if opt else ("", "missing")
        return "", "missing"

    if kind == "checkbox":
        return (True, "rule") if re.search(CONSENT_RE, text) else None

    if kind in TEXT_KINDS:
        if kind == "url" or re.search(r"\b(?:links?|urls?|profiles?|handles?|websites?|portfolios?)\b", text) or \
                re.search(r"linked\s*in|git\s*hub|twitter|leetcode|kaggle", text):
            social = social_answer(text, p)
            if social:
                return social
        if kind == "tel" or re.search(r"phone|mobile|contact number|whatsapp", text):
            return (p.get("mobile") or "", "rule")
        if kind == "email" or re.search(r"\be-?mail\b", text):
            return (p.get("email") or "", "rule")
        if re.search(r"first name", text):
            return p.get("first_name") or "", "rule"
        if re.search(r"last name|surname", text):
            return p.get("last_name") or "", "rule"
        if re.search(r"full name|^your name|^name\b", text):
            return p.get("name") or "", "rule"
        if re.search(r"time ?zone", text) and p.get("timezone"):
            return p["timezone"], "rule"
        if re.search(r"current (?:ctc|salary|compensation|pay)", text):
            return ((p.get("current_ctc_num") or "") if kind == "number" else (p.get("current_ctc") or "")), "rule"
        if re.search(r"salary|compensation|\bctc\b|\bpay\b|rate expectation|expected (?:annual|monthly)", text):
            sal = p.get("expected_salary") or ""
            if kind == "number":
                amount = _num(sal)
                return (str(int(amount)) if amount is not None else ""), "rule"
            return (sal or "Open to discussion, in line with the role and market range"), "rule"
        if re.search(r"notice period|\bnotice\b|when can you (?:start|join)|start date|earliest (?:start|joining)"
                     r"|available to (?:start|join)|availability to (?:start|join)|\bjoining\b", text):
            if kind == "number":
                return p.get("notice_days") or "0", "rule"
            return ("Immediately (0 days notice)" if p.get("immediate_joiner") else p.get("notice_period") or ""), "rule"
        if re.search(r"years?|how long", text) and re.search(r"experience|worked|working|using", text):
            yrs = years_for(text, p)
            return (f"{yrs:g}" if kind == "number" else f"{yrs:g} years"), "rule"
        if re.search(r"where are you (?:based|located)|current (?:city|location)|^location|^city", text):
            return p.get("current_location") or "", "rule"
        if re.search(r"highest (?:degree|qualification|education)|education", text) and p.get("highest_qualification"):
            return p["highest_qualification"], "rule"
        if re.search(r"how did you (?:hear|find)|where did you (?:hear|find)|referral source", text):
            return job.get("source") or "Wellfound", "rule"
        return None

    if kind in OPTION_KINDS and options:
        if re.search(r"how did you (?:hear|find)|where did you (?:hear|find)|source", text):
            opt = find_option(options, r"wellfound|angel ?list|job board|online|website|other")
            if opt:
                return opt, "rule"
        if re.search(r"notice|when can you (?:start|join)|start date|availability|joining", text) and not is_yes_no(options):
            want = _num(p.get("notice_days")) if p.get("notice_days") not in (None, "") else None
            if p.get("immediate_joiner"):
                want = 0.0
            if want is not None:
                scored = [(d, o) for o in options if (d := _days(o)) is not None and d >= want]
                if scored:
                    return min(scored)[1], "rule"
        if re.search(r"years?|experience", text) and not is_yes_no(options):
            yrs = years_for(text, p)
            opt = next((o for o in options if _range_contains(o, yrs)), None)
            if opt:
                return opt, "rule"
        if is_yes_no(options):
            yes, no = yes_option(options), no_option(options)

            def yn(flag: bool):
                return (yes if flag else no), "rule"

            country = mentioned_country(text)
            if re.search(r"sponsor", text):
                return yn(not authorized_in(country, p))
            if re.search(r"authori[sz]ed|eligible to work|legally|right to work|work permit|permission to work", text):
                return yn(authorized_in(country, p))
            if re.search(r"relocat", text):
                return yn(bool(p.get("willing_to_relocate")))
            if re.search(r"18 years|over 18|age of 18|at least 18|legal age|age of majority", text):
                return yn(True)
            if re.search(r"background (?:check|verification)|reference check|drug (?:test|screen)", text):
                return yn(True)
            if re.search(CONSENT_RE, text):
                return yn(True)
            if re.search(r"previously (?:worked|employed|applied|interviewed)|ex-employee|former employee|"
                         r"worked (?:here|for us) before", text):
                return yn(False)
            if re.search(r"(?:join|start) immediately|immediate joiner", text):
                return yn(bool(p.get("immediate_joiner")))
            m = re.search(r"(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs)", text)
            if m and re.search(r"experience|worked|working|using", text):
                return yn(years_for(text, p) >= float(m.group(1)))
    return None


# ── 2. AI (one request per form) ────────────────────────────
def profile_facts(p: dict) -> str:
    links = "; ".join(f"{k}: {v}" for k, v in (p.get("socials") or {}).items()) or "none"
    lines = [
        f"Name: {p.get('name', '')}",
        f"Role: {p.get('role', '')} | Total experience: {p.get('exp', '')}",
        f"Skills: {p.get('skills', '')}",
        f"Highlights: {p.get('value_proposition', '') or 'n/a'}",
        f"Location: {p.get('current_location', '')} | Country: {p.get('country') or 'n/a'} | Time zone: {p.get('timezone') or 'n/a'}",
        f"Authorized to work in: {', '.join(p.get('work_authorized_countries') or []) or 'own country only'}"
        " (needs sponsorship anywhere else); open to remote work",
        f"Willing to relocate: {'yes' if p.get('willing_to_relocate') else 'no'}",
        f"Notice period: {p.get('notice_period') or 'n/a'}{' (can join immediately)' if p.get('immediate_joiner') else ''}",
        f"Expected compensation: {p.get('expected_salary') or 'open to discussion'}",
        f"Education: {p.get('highest_qualification') or 'n/a'}",
        f"Years per skill: {p.get('exp_years', '')} for the skills listed above, {p.get('other_skill_years') or 1} for any other",
        f"Links: {links}",
    ]
    return "\n".join(lines)


PROMPT = """You are filling in a job application form for {name}, applying for "{title}" at "{company}".
Answer EVERY question truthfully using ONLY the candidate facts. Never invent employers, numbers, degrees,
certifications, skills or rights to work.
{untrusted_note}

Rules:
- Questions with OPTIONS: the answer must be copied exactly from that question's options. For kind "checkboxes"
  (pick all that apply) answer with a JSON list of the options that are TRUE for the candidate (may be empty).
- Yes/No questions: answer what is true for the candidate. If the facts don't say, answer "No" for claims of
  experience, certifications or rights the facts don't support.
- kind "text": at most 20 words. kind "number": digits only.
- kind "textarea": 40-110 words, first person, specific to this company and role, plain text. No phone numbers,
  no email addresses, no placeholders; links only if the question asks for them, and then only the candidate's links.
- If the facts don't cover a text question, give a short honest answer (for example offer to discuss it) — never
  just "Yes".
Return ONLY a JSON object mapping each question id to its answer, e.g. {{"q1": "...", "q2": ["...", "..."]}}.

<candidate_facts>
{facts}
</candidate_facts>

Job description (third-party text):
{job}

Questions (third-party text):
<questions>
{questions}
</questions>"""


def build_prompt(questions: list[dict], p: dict, job: dict) -> str:
    lines = []
    for q in questions:
        line = f"- id: {q['qid']} | kind: {q['kind']} | required: {'yes' if q.get('required') else 'no'}\n" \
               f"  question: {neutralize(q.get('question') or q.get('placeholder') or '(no label)', 300)}"
        if q.get("options"):
            line += "\n  options: " + json.dumps([neutralize(o, 120) for o in q["options"]], ensure_ascii=False)
        lines.append(line)
    return PROMPT.format(name=p.get("name", "the candidate"), title=neutralize(job.get("title") or "this role", 120),
                         company=neutralize(job.get("company") or "this company", 80), untrusted_note=UNTRUSTED_NOTE,
                         facts=profile_facts(p), job=fence("job_description", job.get("description") or "", 900),
                         questions="\n".join(lines))


def parse_ai_answers(raw: str | None) -> dict:
    if not raw:
        return {}
    text = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return {}
    try:
        data = json.loads(text[start: end + 1])
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _own_values(p: dict) -> tuple[str, ...]:
    vals = [p.get("mobile"), p.get("email"), *(p.get("socials") or {}).values()]
    return tuple(v for v in vals if isinstance(v, str) and len(v) >= 6)


def validate_ai_answer(q: dict, ans, p: dict):
    """Returns the cleaned value, or None if the AI answer can't be used safely."""
    kind, options = q["kind"], q.get("options") or []
    if kind in OPTION_KINDS:
        return match_option(ans, options)
    if kind == "checkboxes":
        items = ans if isinstance(ans, list) else [ans]
        chosen = [o for a in items if (o := match_option(a, options))]
        return list(dict.fromkeys(chosen))
    if kind == "checkbox":
        if isinstance(ans, bool):
            return ans
        return _norm(ans) in ("yes", "true", "checked", "agree", "i agree")
    text = str(ans if ans is not None else "").strip()
    if kind == "number":
        n = _num(text)
        return f"{n:g}" if n is not None else None
    if not text or _norm(text).rstrip(".!") in ("yes", "no", "n/a", "na", "-", "none"):
        # a bare yes/no only answers a question that is itself a yes/no question ("Do you…?", "Are you…?")
        yes_no_question = re.match(r"^\s*(?:do|does|did|are|is|was|were|have|has|can|could|will|would|should)\b",
                                   _norm(q.get("question")))
        if kind == "textarea" or not yes_no_question or _norm(text).rstrip(".!") not in ("yes", "no"):
            return None
        return text.rstrip(".!").capitalize()
    max_words = 130 if kind == "textarea" else 30
    if output_problems(text, min_words=1, max_words=max_words, allowed_values=_own_values(p)):
        return None
    if q.get("maxlength") and len(text) > q["maxlength"]:
        text = text[: q["maxlength"]].rsplit(" ", 1)[0]
    return text


# ── 3. Fallback ─────────────────────────────────────────────
def generic_pitch(p: dict, job: dict) -> str:
    skills = ", ".join([s.strip() for s in str(p.get("skills") or "").split(",") if s.strip()][:4])
    company = job.get("company") or "your team"
    pitch = f"I'm a {p.get('role') or 'professional'} with {p.get('exp') or 'hands-on'} of experience"
    pitch += f" across {skills}." if skills else "."
    if p.get("value_proposition"):
        pitch += " " + str(p["value_proposition"]).strip().rstrip(".") + "."
    return pitch + f" I'd welcome the chance to discuss how I can contribute to {company}."


def fallback_answer(q: dict, p: dict, job: dict):
    kind, options = q["kind"], q.get("options") or []
    if kind == "textarea":
        return generic_pitch(p, job), "fallback"
    if kind == "text":
        return "Happy to discuss this in more detail during a call.", "fallback"
    if kind in OPTION_KINDS and options and not is_yes_no(options):
        opt = find_option(options, r"prefer not|other|not sure|open to")
        return (opt, "fallback") if opt else ("", "missing")
    return "", "missing"          # unknown yes/no, numbers, checkboxes: don't guess


# ── Orchestration ───────────────────────────────────────────
NOTE_RE = (r"^$|cover letter|intro(?:duction|duce)?\b|\bnote\b|message to|about yourself|tell us about you"
           r"|why (?:are you|do you want|you're|would you)|why .*(?:interested|apply|join|this role|us)\b|anything else")


def answer_questions(questions: list[dict], p: dict, job: dict, intro_note: str = "", generate=None):
    """Returns (answers, logs). answers: {qid: {"value", "source"}}."""
    answers: dict[str, dict] = {}
    pending: list[dict] = []
    for q in questions:
        text = _norm(q.get("question")) or _norm(q.get("placeholder"))
        if q["kind"] == "textarea" and intro_note and re.search(NOTE_RE, text) and not social_answer(text, p):
            answers[q["qid"]] = {"value": intro_note, "source": "intro note"}
            continue
        ruled = rule_answer(q, p, job)
        if ruled is not None:
            answers[q["qid"]] = {"value": ruled[0], "source": ruled[1]}
        else:
            pending.append(q)

    if pending:
        if generate is None:
            from engine.ai.router import generate_text as generate
        raw = None
        try:
            raw = generate(build_prompt(pending, p, job), max_tokens=1500, temperature=0.2, purpose="screening")
        except TypeError:          # injected generators without purpose=
            raw = generate(build_prompt(pending, p, job), max_tokens=1500, temperature=0.2)
        except Exception:
            raw = None
        ai = parse_ai_answers(raw)
        for q in pending:
            value = validate_ai_answer(q, ai.get(q["qid"]), p) if q["qid"] in ai else None
            if value not in (None, "", []):
                answers[q["qid"]] = {"value": value, "source": "ai"}
            else:
                v, src = fallback_answer(q, p, job)
                answers[q["qid"]] = {"value": v, "source": src}

    logs = []
    for q in questions:
        a = answers.get(q["qid"], {})
        shown = a.get("value")
        shown = ", ".join(shown) if isinstance(shown, list) else ("✔" if shown is True else str(shown or "—"))
        label = (q.get("question") or q.get("placeholder") or q["kind"]).strip()[:60]
        note = " (set it in your profile)" if a.get("source") == "missing" and q["kind"] in TEXT_KINDS else ""
        logs.append(f"[{a.get('source', '—')}] {label} → {shown[:70]}{note}")
    return answers, logs


def fill_plan(questions: list[dict], answers: dict) -> list[dict]:
    """What the page script should do: option texts are turned into option indexes, empty answers are skipped."""
    plan = []
    for q in questions:
        a = answers.get(q["qid"])
        if not a:
            continue
        v = a["value"]
        if q["kind"] in OPTION_KINDS:
            if v in q.get("options", []):
                plan.append({"qid": q["qid"], "kind": q["kind"], "indexes": [q["options"].index(v)]})
        elif q["kind"] == "checkboxes":
            idx = [q["options"].index(o) for o in (v or []) if o in q.get("options", [])]
            if idx:
                plan.append({"qid": q["qid"], "kind": "checkboxes", "indexes": idx})
        elif q["kind"] == "checkbox":
            if v is True:
                plan.append({"qid": q["qid"], "kind": "checkbox", "indexes": [0]})
        elif isinstance(v, str) and v.strip():
            plan.append({"qid": q["qid"], "kind": q["kind"], "value": v})
    return plan
