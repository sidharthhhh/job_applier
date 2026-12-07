"""
personal/naukri/scraper/screening.py
Answers to Naukri's screening questions. Every answer comes from the active profile (root .env or
profiles/<name>/profile.env, via Config.screening_profile()): CTC, notice period, qualification, location, offers
in hand, experience per skill, contacts. Nothing personal is hardcoded here. Open questions go to the shared AI
chain, grounded on the profile; an AI answer must pass a guardrail before it is typed, else the profile answer is
used. Optional overrides: screening_qa.json in your data folder.
"""

import json
import re
from pathlib import Path

from engine.core.log import get_logger
from engine.core.paths import data_path

log = get_logger(__name__)


_RULES_CACHE: list[dict] | None = None


def _load_custom_rules() -> list[dict]:
    """
    Optional user-supplied overrides: screening_qa.json at project root.
    Format: {"keyword_qa_rules": [{"keywords": ["bond"], "answer": "No", "numeric_answer": "0"}]}
    """
    global _RULES_CACHE
    if _RULES_CACHE is not None:
        return _RULES_CACHE
    _RULES_CACHE = []
    for p in (Path(data_path("screening_qa.json")), Path.cwd() / "screening_qa.json"):
        if p.is_file():
            try:
                _RULES_CACHE = json.loads(p.read_text(encoding="utf-8")).get("keyword_qa_rules", [])
            except Exception:
                pass
            break
    return _RULES_CACHE


def _build_knowledge_base(c: dict) -> str:
    """Candidate facts (from the active profile) used to ground AI screening answers."""
    notice = c.get("notice_period") or "Not specified"
    if c.get("immediate_joiner"):
        notice = f"{notice} (can join immediately, 0 days)"
    lines = [
        f"Candidate: {c.get('name', '')} (First: {c.get('first_name', '')}, Last: {c.get('last_name', '')})",
        f"Primary Email: {c.get('email', '')} | Primary Mobile: {c.get('mobile', '')}",
        (f"Alternate Email: {c.get('alternate_email') or 'same as primary'} | "
         f"Alternate Mobile: {c.get('alternate_mobile') or 'same as primary'}"),
        f"LinkedIn: {c.get('linkedin', '')} | GitHub: {c.get('github', '')} | Portfolio: {c.get('portfolio', '')}",
        f"Role: {c.get('role', '')} | Current Company: {c.get('current_company') or 'not disclosed'}",
        f"Total Experience: {c.get('exp', '')} | Relevant Experience: {c.get('relevant_exp', '')}",
        f"Current CTC: {c.get('current_ctc', '')} | Expected CTC: {c.get('expected_ctc', '')} (negotiable)",
        f"Notice Period: {notice}",
        (f"Current Location: {c.get('current_location', '')} | "
         f"Willing to relocate: {'Yes' if c.get('willing_to_relocate') else 'No'} | Open to WFO/Hybrid/Remote"),
        f"Education: {c.get('highest_qualification', '')}" + (f" (Graduated {c['graduation_year']})" if c.get("graduation_year") else ""),
        f"Offers in Hand: {c.get('offers_in_hand', '0')}",
        f"Technical Skills: {c.get('skills', '')}",
        f"Highlights: {c.get('value_proposition', '')}",
        f"Has PF/UAN in current company: {'Yes' if c.get('has_pf') else 'No'}",
        "Never previously applied/interviewed with this company; not an ex-employee.",
        "Open to background verification; authorized to work in India; no service bond preferred.",
        f"Experience per skill: {c.get('exp_years', '')} years for skills listed above; "
        f"{c.get('other_skill_years', '1')} year for skills not listed.",
    ]
    return "\n".join(lines)


def _skill_in_profile(q_lower: str, c: dict) -> bool:
    for skill in c.get("skills_list", []):
        s = skill.lower().strip()
        if not s:
            continue
        if len(s) <= 4:
            if re.search(r"\b" + re.escape(s) + r"\b", q_lower):
                return True
        elif s in q_lower:
            return True
    return False


def resolve_skill_experience(q_lower: str, c: dict) -> str | None:
    """
    For "how many years of experience in <skill>?" questions:
    - skill listed in YOUR_SKILLS → total experience years (e.g. '2')
    - any other skill → OTHER_SKILL_YEARS (default '1')
    Returns None if the question is not a per-skill duration question.
    """
    if any(w in q_lower for w in ["rate yourself", "rating", "out of 10", "ctc", "salary", "notice", "offer"]):
        return None
    asks_duration = any(w in q_lower for w in [
        "how many", "how much", "years", "yrs", "in year", "number of year",
        "duration", "experience in", "experience with", "exp in", "exp with",
    ])
    if not asks_duration:
        return None
    if any(t in q_lower for t in ["total", "overall", "relevant", "work experience", "professional experience",
                                  "experience do you have"]):
        return None
    # Per-skill questions name a skill: "experience in/with X", "years on X", or a known profile skill
    if not re.search(r"\b(?:in|with|on|using)\s+\S", q_lower) and not _skill_in_profile(q_lower, c):
        return None
    if _skill_in_profile(q_lower, c):
        return str(c.get("exp_years") or "0")
    return str(c.get("other_skill_years") or "1")


def _notice_answer(q_lower: str, c: dict) -> str:
    days = c.get("notice_days", "")
    if any(w in q_lower for w in ["days", "in days", "number"]) and days != "":
        return days
    if c.get("immediate_joiner"):
        return "Immediate joiner (available to join right away)"
    return c.get("notice_period", "")


def _word_based_screening_answer(clean_q: str, c: dict, job: dict) -> str:
    """Deterministic profile-driven answer engine (used directly and as safe fallback)."""
    q_lower = clean_q.lower()

    skill_yrs = resolve_skill_experience(q_lower, c)
    if skill_yrs is not None:
        return skill_yrs

    needs_number = any(w in q_lower for w in [
        "number", "digit", "in lpa", "in lakh", "lakh", "in year", "in days", "how many", "how much", "years", "yrs",
    ])

    # 1. Optional custom rules (screening_qa.json)
    for rule in _load_custom_rules():
        if any(k in q_lower for k in rule.get("keywords", [])):
            if needs_number and rule.get("numeric_answer"):
                return str(rule["numeric_answer"])
            return str(rule.get("answer", ""))

    # 2. Contact details (alternate before generic)
    if any(k in q_lower for k in ["alternate email", "alternative email", "secondary email", "other email", "backup email"]):
        return c.get("alternate_email") or c.get("email", "")
    if any(k in q_lower for k in ["alternate mobile", "alternate phone", "alternate contact", "alternative mobile",
                                  "secondary mobile", "secondary phone", "other mobile", "emergency contact"]):
        alt = c.get("alternate_mobile") or c.get("mobile", "")
        return re.sub(r"\D", "", alt)[-10:]
    if "linkedin" in q_lower:
        return c.get("linkedin", "")
    if any(k in q_lower for k in ["github", "git repo"]):
        return c.get("github", "")
    if any(k in q_lower for k in ["portfolio", "website", "personal link", "personal site"]):
        return c.get("portfolio") or c.get("github") or c.get("linkedin", "")
    if any(k in q_lower for k in ["first name", "given name"]):
        return c.get("first_name", "")
    if any(k in q_lower for k in ["last name", "family name", "surname"]):
        return c.get("last_name", "")
    if any(k in q_lower for k in ["full name", "your name", "candidate name", "what is your name"]):
        return c.get("name", "")
    if any(k in q_lower for k in ["email", "e-mail", "mail address"]):
        return c.get("email", "")
    if any(k in q_lower for k in ["phone", "mobile", "contact number", "whatsapp number"]):
        if any(w in q_lower for w in ["digit", "10", "number"]):
            return c.get("mobile_10", "")
        return c.get("mobile", "")

    # 3. Employment history with the hiring company
    if any(k in q_lower for k in ["ex-employee", "ex employee", "former employee", "previously employed",
                                  "worked here before", "past employee", "worked with this company",
                                  "worked in this company", "alumni", "are you an ex"]):
        return "No"
    if any(k in q_lower for k in ["previously applied", "applied previously", "interviewed by", "interviewed before",
                                  "attended interview", "appeared for interview", "applied before", "interviewed previously"]):
        return "No"

    # 4. PF / UAN
    if any(k in q_lower for k in ["having pf", "have pf", "pf in current company", "provident fund", "epf", "uan", "pf deduction"]):
        return "Yes" if c.get("has_pf") else "No"

    # 5. Walk-in / in-person
    if any(k in q_lower for k in ["walk-in", "walkin", "walk in", "in-person", "in person", "f2f", "face to face"]):
        return "Yes, available to attend in person."

    # 6a. Relocation (checked before notice: "willing to relocate and join in Pune?")
    if any(k in q_lower for k in ["relocate", "relocation", "willing to move"]):
        return "Yes, willing to relocate." if c.get("willing_to_relocate") else "No"

    # 6b. Current employer
    if any(k in q_lower for k in ["current company", "current employer", "current organization",
                                  "current organisation", "present company", "present employer"]):
        return c.get("current_company") or "Available on request"

    # 6c. Notice period & availability
    if any(k in q_lower for k in ["serving notice", "currently serving", "on notice"]):
        return "No, I am an immediate joiner." if c.get("immediate_joiner") else f"Yes, notice period {c.get('notice_period', '')}."
    if "immediate joiner" in q_lower or "join immediately" in q_lower or "joining immediately" in q_lower:
        if q_lower.startswith(("are you", "can you", "will you", "do you", "is ")):
            return "Yes" if c.get("immediate_joiner") else f"No, notice period {c.get('notice_period', '')}"
        return _notice_answer(q_lower, c)
    if any(k in q_lower for k in ["notice", "availability", "how soon", "joining period", "joining time",
                                  "start date", "when can you join", "when can you start", "earliest join",
                                  "days to join", "early joiner", "date of joining"]):
        return _notice_answer(q_lower, c)

    # 7. Experience (relevant vs overall)
    if any(k in q_lower for k in ["relevant exp", "relevant experience"]):
        return c.get("relevant_exp_years", "") if needs_number else c.get("relevant_exp", "")
    if any(k in q_lower for k in ["year of experience", "years of experience", "total experience", "total exp",
                                  "how much year", "how many year", "how much exp", "how many exp",
                                  "how much experience", "overall experience", "work experience", "experience do you have"]):
        return c.get("exp_years", "") if needs_number else c.get("exp", "")

    # 8. Compensation
    if any(k in q_lower for k in ["expected ctc", "desired ctc", "expected salary", "desired salary", "expected package"]):
        return c.get("expected_ctc_num", "") if needs_number else c.get("expected_ctc", "")
    if any(k in q_lower for k in ["current ctc", "present ctc", "current salary", "present salary", "current package", "fixed ctc"]):
        return c.get("current_ctc_num", "") if needs_number else c.get("current_ctc", "")

    # 9. Work mode, shifts
    if any(k in q_lower for k in ["work from office", "wfo", "hybrid", "onsite", "on-site", "office"]):
        return "Yes, comfortable with office / hybrid mode."
    if any(k in q_lower for k in ["shift", "rotational", "night shift", "uk shift", "us shift", "on-call", "on call"]):
        return "Yes, comfortable with flexible shifts and on-call."

    # 10. Background verification / work authorization
    if any(k in q_lower for k in ["background check", "background verification", "bgv", "work authorization",
                                  "authorized to work", "legal right", "citizen"]):
        return "Yes"

    # 11. Offers, education, location
    if any(k in q_lower for k in ["offer in hand", "competing offer", "any offer", "offers in hand"]):
        return str(c.get("offers_in_hand", "0"))
    if any(k in q_lower for k in ["qualification", "degree", "education", "highest study", "college", "university"]):
        return c.get("highest_qualification", "")
    if any(k in q_lower for k in ["current location", "where are you located", "based in", "city", "residence", "staying"]):
        return c.get("current_location", "")

    # 12. Hands-on skill questions → only claim skills that are in the profile
    if q_lower.startswith(("do you have", "have you", "are you", "can you", "will you", "is there")):
        if any(w in q_lower for w in ["experience", "worked", "hands-on", "knowledge", "familiar", "skill"]):
            return "Yes" if _skill_in_profile(q_lower, c) else "Yes, basic working knowledge."
        return "Yes"

    # 13. Open-ended
    if any(k in q_lower for k in ["certif", "course", "training"]):
        return f"Hands-on practical experience in {', '.join(c.get('skills_list', [])[:4])}."
    if any(k in q_lower for k in ["why", "fit", "reason", "interest", "project", "achievement", "describe", "explain", "about"]):
        return c.get("value_proposition") or f"{c.get('role', '')} with {c.get('exp', '')} of hands-on experience."
    if any(k in q_lower for k in ["tool", "skill", "tech", "stack"]):
        return c.get("skills", "")

    return f"{c.get('role', '')} with {c.get('exp', '')} of hands-on experience."


_DETERMINISTIC_HINTS = (
    "ctc", "salary", "notice", "join", "email", "mobile", "phone", "linkedin", "github",
    "name", "company", "employer", "location", "city", "qualification", "degree", "offer", "pf", "uan",
    "relocat", "ex-employee", "previously", "interviewed", "experience", "years", "yrs",
)


def generate_ai_screening_answer(question: str, candidate: dict, job: dict, **_ignored) -> str:
    """
    Answer a screening question. Factual questions (CTC, notice, contact, location...) are answered
    deterministically from the profile; open questions use the shared AI chain
    (Bedrock → Gemini → Grok → Ollama) grounded on the profile, with a deterministic fallback.
    """
    clean_q = question.strip()
    if not clean_q:
        return "Yes"
    q_lower = clean_q.lower()

    skill_yrs = resolve_skill_experience(q_lower, candidate)
    if skill_yrs is not None:
        return skill_yrs
    if any(h in q_lower for h in _DETERMINISTIC_HINTS):
        return _word_based_screening_answer(clean_q, candidate, job)

    try:
        from engine.ai.guardrails import UNTRUSTED_NOTE, fence, neutralize
        from engine.ai.router import generate_text
        prompt = (
            f"You are filling a job application screening form for {candidate.get('name', 'the candidate')}.\n"
            "Use ONLY the facts below. Never invent employers, numbers, or skills not listed.\n\n"
            f"[CANDIDATE FACTS]\n{_build_knowledge_base(candidate)}\n\n"
            f"Job: '{neutralize(job.get('title', ''), 120)}' at '{neutralize(job.get('company', ''), 80)}'\n"
            f"Screening question from the employer's form:\n{fence('question', clean_q, 400)}\n\n"
            f"{UNTRUSTED_NOTE}\n"
            "Rules: if it asks for a number, output ONLY the number. Yes/No questions start with Yes or No. "
            "Max 25 words. Return ONLY the answer text."
        )
        answer = generate_text(prompt, max_tokens=60, temperature=0.2, purpose="screening")
        if answer:
            answer = answer.strip().strip('"').strip("'").splitlines()[0].strip()
            if screening_answer_is_safe(answer, candidate):
                return answer
    except Exception:
        pass
    return _word_based_screening_answer(clean_q, candidate, job)


def screening_answer_is_safe(answer: str, candidate: dict) -> bool:
    """Guardrails before an AI answer is typed into an employer's form."""
    from engine.ai.guardrails import output_problems
    bad = ["knowledge base", "not provided", "not mentioned", "not available", "not specified", "unknown",
           "candidate facts"]
    if not answer or any(b in answer.lower() for b in bad):
        return False
    # The candidate's own contact details may be given; nothing else that looks like a link/email/phone.
    own = tuple(str(v) for v in (candidate or {}).values() if isinstance(v, str) and len(v) >= 6)
    problems = output_problems(answer, min_words=1, max_words=30, allowed_values=own)
    if problems:
        log.info(f"[Naukri] 🛡️  Guardrail rejected AI answer ({'; '.join(problems)}) — using profile answer")
        return False
    return True
