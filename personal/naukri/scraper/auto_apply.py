"""
personal/naukri/scraper/auto_apply.py
Automates the Naukri native "Apply" flow:
1. 1-Click Native Apply with uploaded resume.
2. Screening questionnaire & chatbot solver. Every answer comes from the active
   profile (root .env / profiles/<name>/profile.env) via Config.screening_profile():
   CTC, notice period, qualification, location, offers in hand, experience, contacts.
   Nothing personal is hardcoded here.
"""

import sys
import time
import random
import re
import json
from pathlib import Path
from playwright.sync_api import Page

from engine.core.config import data_path

from engine.core.log import get_logger

log = get_logger(__name__)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
IGNORE_DOMAINS = {
    "naukri.com", "infoedge.com", "example.com", "company.com", "domain.com", "w3.org"
}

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
        f"Alternate Email: {c.get('alternate_email') or 'same as primary'} | Alternate Mobile: {c.get('alternate_mobile') or 'same as primary'}",
        f"LinkedIn: {c.get('linkedin', '')} | GitHub: {c.get('github', '')} | Portfolio: {c.get('portfolio', '')}",
        f"Role: {c.get('role', '')} | Current Company: {c.get('current_company') or 'not disclosed'}",
        f"Total Experience: {c.get('exp', '')} | Relevant Experience: {c.get('relevant_exp', '')}",
        f"Current CTC: {c.get('current_ctc', '')} | Expected CTC: {c.get('expected_ctc', '')} (negotiable)",
        f"Notice Period: {notice}",
        f"Current Location: {c.get('current_location', '')} | Willing to relocate: {'Yes' if c.get('willing_to_relocate') else 'No'} | Open to WFO/Hybrid/Remote",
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


def _resolve_skill_experience(q_lower: str, c: dict) -> str | None:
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

    skill_yrs = _resolve_skill_experience(q_lower, c)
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


def extract_emails_from_text(text: str) -> list[str]:
    raw = EMAIL_REGEX.findall(text)
    clean = []
    for e in raw:
        d = e.split("@")[-1].lower()
        if d not in IGNORE_DOMAINS and len(e) < 60:
            clean.append(e.lower())
    return list(set(clean))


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

    skill_yrs = _resolve_skill_experience(q_lower, candidate)
    if skill_yrs is not None:
        return skill_yrs
    if any(h in q_lower for h in _DETERMINISTIC_HINTS):
        return _word_based_screening_answer(clean_q, candidate, job)

    try:
        from engine.ai.guardrails import UNTRUSTED_NOTE, fence, neutralize
        from engine.ai.llm_handler import generate_text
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


def _js_click_el(page: Page, element) -> None:
    """Click a Playwright element handle via JavaScript."""
    try:
        element.evaluate("""el => {
            try { el.click(); } catch (e) {}
            el.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, view: window}));
        }""")
    except Exception:
        pass


def _close_any_modal(page: Page) -> None:
    """Dismiss any overlay or popup via Escape key."""
    try:
        page.keyboard.press("Escape")
        time.sleep(0.3)
    except Exception:
        pass


def _solve_naukri_screening_form(page: Page, candidate: dict) -> list[str]:
    """
    Auto-detect and fill screening questionnaires and chatbot forms on Naukri:
    - Text inputs: CTC, Notice Period, Qualification, Experience, Location
    - Radio buttons: Work authorization, Relocation, Joining, Experience
    - Select dropdowns: Notice period, Education, Location
    """
    return page.evaluate(r"""c => {
        const logs = [];

        function setVal(el, val) {
            const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
            const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
            if (setter) setter.call(el, val);
            else el.value = val;
            el.dispatchEvent(new Event('input', { bubbles: true }));
            el.dispatchEvent(new Event('change', { bubbles: true }));
        }

        // 1. Text Inputs inside chatbot / questionnaire containers
        const inputs = document.querySelectorAll(
            '.chatbot_content input[type="text"], .chatbot_content input[type="number"], .chatbot_content textarea, ' +
            '.questContainer input[type="text"], .questContainer input[type="number"], .questContainer textarea, ' +
            'form[name="chatbotForm"] input, form[name="chatbotForm"] textarea, ' +
            '[class*="apply-dialog"] input, [class*="apply-dialog"] textarea, ' +
            '[class*="drawer"] input, [class*="drawer"] textarea, ' +
            '[role="dialog"] input, [role="dialog"] textarea'
        );

        for (const inp of inputs) {
            if (inp.disabled || inp.value.trim()) continue;

            // Find question label or container text
            let label = '';
            let p = inp.parentElement;
            for (let i = 0; i < 4 && p; i++) {
                const lbl = p.querySelector('label, [class*="label"], [class*="quest"], [class*="title"]');
                if (lbl && lbl !== inp && !lbl.querySelector('input')) {
                    label = lbl.innerText.toLowerCase();
                    break;
                }
                p = p.parentElement;
            }

            const name = (inp.name || '').toLowerCase();
            const placeholder = (inp.placeholder || '').toLowerCase();
            const ctx = `${label} ${name} ${placeholder}`;

            if (/first.*name|given.*name/i.test(ctx)) {
                const fname = c.first_name || '';
                setVal(inp, fname);
                logs.push(`Filled First Name: ${fname}`);
            } else if (/last.*name|family.*name|surname/i.test(ctx)) {
                const lname = c.last_name || '';
                setVal(inp, lname);
                logs.push(`Filled Last Name: ${lname}`);
            } else if (/full.*name|candidate.*name|^name$/i.test(ctx) || (ctx.includes('name') && !ctx.includes('company') && !ctx.includes('user') && !ctx.includes('skill') && !ctx.includes('college'))) {
                setVal(inp, c.name || '');
                logs.push(`Filled Full Name: ${c.name}`);
            } else if (/email|e-mail|mail/i.test(ctx)) {
                setVal(inp, c.email || '');
                logs.push(`Filled Email: ${c.email}`);
            } else if (/phone|mobile|tel|contact/i.test(ctx)) {
                const mob = /digit|number|10/i.test(ctx) ? (c.mobile_10 || '') : (c.mobile || '');
                setVal(inp, mob);
                logs.push(`Filled Phone: ${mob}`);
            } else if (/linkedin/i.test(ctx)) {
                setVal(inp, c.linkedin || '');
                logs.push(`Filled LinkedIn: ${c.linkedin}`);
            } else if (/github|\bgit\b/i.test(ctx)) {
                setVal(inp, c.github || '');
                logs.push(`Filled GitHub: ${c.github}`);
            } else if (/portfolio|website|link|url/i.test(ctx)) {
                setVal(inp, c.portfolio || c.github || c.linkedin || '');
                logs.push(`Filled Portfolio: ${c.portfolio}`);
            } else if (/(current|present).*(company|employer|organi[sz]ation)/i.test(ctx)) {
                setVal(inp, c.current_company || 'Available on request');
                logs.push(`Filled Current Company: ${c.current_company || '(not set)'}`);
            } else if (/relocat/i.test(ctx)) {
                setVal(inp, c.willing_to_relocate ? 'Yes' : 'No');
                logs.push(`Filled Relocation: ${c.willing_to_relocate ? 'Yes' : 'No'}`);
            } else if (/current.*(ctc|salary|package|compensation)|present.*(ctc|salary)/i.test(ctx)) {
                const val = /in.*lakh|lpa/i.test(ctx) ? (c.current_ctc_num || '') : (c.current_ctc || '');
                setVal(inp, val);
                logs.push(`Filled Current CTC: ${val}`);
            } else if (/expected.*(ctc|salary|package|compensation)|desired.*(ctc|salary)/i.test(ctx)) {
                const val = /in.*lakh|lpa/i.test(ctx) ? (c.expected_ctc_num || '') : (c.expected_ctc || '');
                setVal(inp, val);
                logs.push(`Filled Expected CTC: ${val}`);
            } else if (/ctc|salary|compensation/i.test(ctx)) {
                setVal(inp, c.expected_ctc || '');
                logs.push(`Filled Salary: ${c.expected_ctc}`);
            } else if (/notice|how.*soon|joining|when.*join|immediate.*join|start.*date|availability/i.test(ctx)) {
                const val = /in.*days|number/i.test(ctx) ? (c.notice_days || '0') : (c.immediate_joiner ? 'Immediate' : (c.notice_period || ''));
                setVal(inp, val);
                logs.push(`Filled Notice Period: ${val}`);
            } else if (/(how.*many|how.*much|years?|yrs?|experience.*in|experience.*with|exp.*in)/i.test(ctx) && !/total.*exp|overall.*exp|relevant.*exp/i.test(ctx)) {
                const lowCtx = ctx.toLowerCase();
                const isCore = (c.skills_list || []).some(sk => {
                    const k = String(sk).toLowerCase().trim();
                    if (!k) return false;
                    if (k.length <= 4) return new RegExp('\\b' + k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '\\b').test(lowCtx);
                    return lowCtx.includes(k);
                });
                const yrVal = isCore ? String(c.exp_years || '0') : String(c.other_skill_years || '1');
                setVal(inp, yrVal);
                logs.push(`Filled Skill Experience: ${yrVal} for [${label || name}]`);
            } else if (/relevant.*(exp|year)/i.test(ctx)) {
                setVal(inp, String(c.relevant_exp_years || ''));
                logs.push(`Filled Relevant Experience: ${c.relevant_exp_years}`);
            } else if (/year|total.*exp|experience/i.test(ctx)) {
                setVal(inp, String(c.exp_years || ''));
                logs.push(`Filled Total Experience: ${c.exp_years}`);
            } else if (/qualification|degree|education|highest.*study|college/i.test(ctx)) {
                setVal(inp, c.highest_qualification || '');
                logs.push(`Filled Qualification: ${c.highest_qualification}`);
            } else if (/current.*location|city|where.*located|based in/i.test(ctx)) {
                setVal(inp, c.current_location || '');
                logs.push(`Filled Location: ${c.current_location}`);
            } else if (/offer.*hand|any.*offer|competing.*offer/i.test(ctx)) {
                setVal(inp, String(c.offers_in_hand || '0'));
                logs.push(`Filled Offers in Hand: ${c.offers_in_hand}`);
            } else if (/project|achievement|describe|explain|why|interest|role|about/i.test(ctx)) {
                setVal(inp, c.value_proposition || `${c.role} with ${c.exp} of hands-on experience.`);
                logs.push(`Filled Project/Profile text for [${label || name}]`);
            } else if (/skill|tool|technolog|stack|framework/i.test(ctx)) {
                setVal(inp, c.skills || '');
                logs.push(`Filled Skills for [${label || name}]`);
            } else if (/ex-employee|ex.*employee|former.*employee|past.*employee|ex-any|worked.*before|previously.*employed/i.test(ctx)) {
                setVal(inp, 'No');
                logs.push(`Filled Ex-employee: No`);
            } else if (/having.*pf|have.*pf|pf.*deduction|provident.*fund|\bpf\b|epf|uan/i.test(ctx)) {
                setVal(inp, c.has_pf ? 'Yes' : 'No');
                logs.push(`Filled PF status: ${c.has_pf ? 'Yes' : 'No'}`);
            } else if (inp.type === 'number' || /pin.?code|zip|postal|digit|aadhaar|pan\b|date|dob/i.test(ctx)) {
                // Unknown numeric/ID field: leave blank rather than typing a wrong value
                logs.push(`Left blank (no profile data) for [${label || name}]`);
            } else {
                setVal(inp, 'Yes');
                logs.push(`Filled default 'Yes' for [${label || name}]`);
            }
        }

        // 2. Radio Groups
        const radioGroups = {};
        for (const r of document.querySelectorAll('.chatbot_content input[type="radio"], .questContainer input[type="radio"], [class*="drawer"] input[type="radio"], [role="dialog"] input[type="radio"], [class*="chatbot"] input[type="radio"]')) {
            if (!radioGroups[r.name]) radioGroups[r.name] = [];
            radioGroups[r.name].push(r);
        }
        for (const rname in radioGroups) {
            const group = radioGroups[rname];
            if (group.some(r => r.checked)) continue;

            // Find question text
            let qText = '';
            let p = group[0].parentElement;
            for (let i = 0; i < 4 && p; i++) {
                const heading = p.querySelector('label, [class*="quest"], [class*="title"]');
                if (heading && !heading.querySelector('input[type="radio"]')) {
                    qText = heading.innerText.toLowerCase();
                    break;
                }
                p = p.parentElement;
            }

            // Decide choice:
            // 30 Days / Immediate / Yes / No
            let target = 'yes';
            if (/previously|applied.*before|interviewed.*before|interviewed.*in|applied.*in|cooling|cool.*off|last.*6.*month/i.test(qText)) {
                target = 'no';
            } else if (/ex-employee|ex.*employee|former.*employee|past.*employee|ex-any|worked.*before|previously.*employed/i.test(qText)) {
                target = 'no';
            } else if (/bond|service.*agreement/i.test(qText)) {
                target = 'no';
            } else if (/having.*pf|have.*pf|pf.*deduction|provident.*fund|\bpf\b|epf|uan/i.test(qText)) {
                target = c.has_pf ? 'yes' : 'no';
            } else if (/notice|joining|when.*join|immediate.*join/i.test(qText)) {
                target = 'notice';
            } else if (/relocat/i.test(qText)) {
                target = c.willing_to_relocate ? 'yes' : 'no';
            }

            let chosen = null;
            if (target === 'notice' && c.immediate_joiner) {
                chosen = group.find(r => (((r.closest('label') || r.parentElement)?.innerText) || '').toLowerCase().includes('immediate')) || null;
            }
            for (const r of (chosen ? [] : group)) {
                const lbl = (r.closest('label') || r.parentElement)?.innerText.toLowerCase() || '';
                if (target === 'no' && (lbl.includes('no') || lbl.includes('never') || lbl.includes('not applied') || lbl.includes('first time'))) {
                    chosen = r;
                    break;
                } else if (target === 'notice' && (c.immediate_joiner
                        ? (lbl.includes('immediate') || /\b0\b|15 days or less|less than 15|within 15/.test(lbl))
                        : (lbl.includes(String(c.notice_days)) || (c.notice_days === '30' && lbl.includes('1 month'))))) {
                    chosen = r;
                    break;
                } else if (target === 'yes' && lbl.includes('yes')) {
                    chosen = r;
                    break;
                }
            }
            if (!chosen && target !== 'no') {
                chosen = group.find(r => /\byes\b/.test(((r.closest('label') || r.parentElement)?.innerText || '').toLowerCase())) || null;
            }
            if (!chosen) chosen = group[0];

            try { (chosen.closest('label') || chosen).click(); } catch (e) {}
            chosen.checked = true;
            chosen.dispatchEvent(new Event('change', { bubbles: true }));
            logs.push(`Selected radio '${target}' for [${qText.substring(0, 30)}...]`);
        }

        // 3. Dropdowns
        for (const sel of document.querySelectorAll('.chatbot_content select, .questContainer select, [class*="drawer"] select, [role="dialog"] select, [class*="chatbot"] select')) {
            if (sel.value && sel.selectedIndex > 0) continue;
            let chosenIndex = -1;
            for (let i = 1; i < sel.options.length; i++) {
                const optText = (sel.options[i].text || '').toLowerCase();
                const locParts = String(c.current_location || '').toLowerCase()
                    .split(/[,()\/]+/).map(x => x.trim()).filter(x => x.length > 3 && x !== 'india');
                if (locParts.some(x => x.includes('delhi'))) locParts.push('delhi');
                const noticeHit = c.immediate_joiner ? /immediate|^0|15 days or less/.test(optText)
                                                     : (c.notice_days && optText.includes(String(c.notice_days)));
                const eduRe = /b\.?tech|bachelor|b\.?e\b|engineering/;
                const eduHit = eduRe.test(optText) && eduRe.test(String(c.highest_qualification || '').toLowerCase());
                if (noticeHit || eduHit || locParts.some(x => optText.includes(x)) || optText.trim() === 'yes') {
                    chosenIndex = i;
                    break;
                }
            }
            if (chosenIndex === -1 && sel.options.length > 1) chosenIndex = 1;
            if (chosenIndex > 0) {
                sel.selectedIndex = chosenIndex;
                sel.dispatchEvent(new Event('change', { bubbles: true }));
                logs.push(`Selected dropdown '${sel.options[chosenIndex].text.trim()}'`);
            }
        }

        return logs;
    }""", candidate)


# Specific Naukri quota wording. Generic "limit exceeded" / "daily limit" also appear in job
# descriptions (rate limits, SLAs...), so they must NOT count on their own.
_LIMIT_RE = re.compile(
    r"(?:daily|application|apply|form[\s-]*fill)\s*(?:quota|limit)\s*(?:is\s*|has\s*(?:been\s*)?)?"
    r"(?:reached|exceeded|expired|exhausted|over)"
    r"|(?:your|daily)\s+quota\s+(?:is\s+|has\s+)?(?:expired|exhausted|exceeded|over)"
    r"|(?:reached|exceeded)\s+(?:your|the)\s+(?:daily|maximum)\s+(?:application|apply)?\s*(?:limit|quota)?"
    r"|maximum\s+application\s+limit",
    re.IGNORECASE,
)

# Candidate elements for Naukri's limit notice (apply banners, chatbot, toasts, error boxes).
_LIMIT_MSG_SELECTORS = (
    ".chatbot_Drawer .botMsg, .botMsg, .apply-message, [class*='apply-message'], "
    "[class*='bot-message'], [class*='server-err'], [class*='err-msg'], .err-msg, .toast, "
    "[class*='toast'], [class*='limit-exceeded'], [class*='limitExceeded'], "
    "[class*='quota-exhausted'], [class*='daily-limit'], [role='alert'], [class*='alert']"
)


def _check_naukri_limit_reached(page: Page) -> tuple[bool, str]:
    """
    Detect Naukri's daily application / form-fill limit notice.
    Only short, visible message elements (< 300 chars) with specific quota wording count,
    so job descriptions mentioning "rate limit exceeded" etc. are never a false positive.
    """
    try:
        for el in page.query_selector_all(_LIMIT_MSG_SELECTORS):
            try:
                if not el.is_visible():
                    continue
                txt = (el.inner_text() or "").strip()
                if txt and len(txt) < 300 and _LIMIT_RE.search(txt):
                    return True, f"Naukri limit notice: {txt[:150]}"
            except Exception:
                continue
    except Exception:
        pass

    # Short standalone text nodes anywhere (Naukri sometimes renders the notice in a plain div/p/span)
    try:
        hit = page.evaluate(r"""(src) => {
            const re = new RegExp(src, 'i');
            for (const el of document.querySelectorAll('div, p, span')) {
                if (el.children.length > 2) continue;          // skip containers
                const t = (el.innerText || '').trim();
                if (!t || t.length > 300) continue;
                const r = el.getBoundingClientRect();
                if (r.width === 0 || r.height === 0) continue;  // not visible
                if (el.closest("[class*='job-desc'], [class*='JDC'], [class*='dang-inner-html'], .job-desc")) continue;
                if (re.test(t)) return t.slice(0, 150);
            }
            return '';
        }""", _LIMIT_RE.pattern)
        if hit:
            return True, f"Naukri limit notice: {hit}"
    except Exception:
        pass

    return False, ""


def auto_apply_to_job(page: Page, job: dict, candidate: dict, **_ignored) -> dict:
    """
    Apply to a Naukri job:
    1. Checks if already applied or external ATS.
    2. Clicks Apply.
    3. Handles screening chatbot / questionnaire from the profile (+ shared AI chain for open questions).
    4. Confirms application.
    """
    result = {
        "job_id":      job.get("job_id", ""),
        "title":       job.get("title", ""),
        "company":     job.get("company", ""),
        "apply_url":   job.get("apply_url", ""),
        "status":      "failed",
        "message":     "",
        "is_external": False,
    }

    try:
        url = job.get("apply_url", "")
        if not url:
            result["message"] = "No apply URL"
            return result

        page.goto(url, wait_until="domcontentloaded", timeout=35000)
        time.sleep(random.uniform(2.0, 3.0))

        # Check if daily application limit is reached on page
        is_limited, limit_reason = _check_naukri_limit_reached(page)
        if is_limited:
            result["status"]  = "limit_reached"
            result["message"] = limit_reason
            return result

        # Extract full job description and recruiter contact details from page
        try:
            desc_el = page.query_selector(
                ".styles_job-desc-container__txpYf, .dang-inner-html, [class*='job-desc'], .job-desc"
            )
            full_desc = desc_el.inner_text().strip() if desc_el else ""
            result["description"] = full_desc

            body_text = page.inner_text("body")
            result["emails"] = extract_emails_from_text(body_text)
        except Exception:
            pass

        # Check if already applied
        is_already_applied = False
        for b in page.query_selector_all("button, [class*='already-applied'], [class*='applied-button'], [class*='applied-status'], [class*='applied-tag']"):
            txt = b.inner_text().strip().lower()
            if txt in ("applied", "already applied") or txt.startswith("applied on") or "already applied" in txt:
                is_already_applied = True
                break
        if not is_already_applied:
            already_el = page.query_selector(
                "[class*='already-applied'], "
                "[class*='applied-status'], "
                "[class*='applied-tag'], "
                "div:has-text('You have already applied'), "
                "div:has-text('You applied on'), "
                "div:has-text('Applied on'), "
                "span:has-text('Applied on'), "
                "span:has-text('Already Applied'), "
                "span:has-text('Applied')"
            )
            if already_el:
                is_already_applied = True

        if is_already_applied:
            result["status"]  = "already_applied"
            result["message"] = "Already applied to this job"
            return result

        # Check if expired / closed
        closed = page.query_selector(
            "div:has-text('This job is no longer active'), "
            "div:has-text('Job has expired'), "
            "span:has-text('Job Expired')"
        )
        if closed:
            result["status"]  = "closed"
            result["message"] = "Job has expired / no longer active"
            return result

        # Check for External ATS button
        external_btn = page.query_selector(
            "button:has-text('Apply on company site'), "
            "a:has-text('Apply on company site'), "
            "[class*='company-site-button']"
        )
        if external_btn:
            result["status"]      = "external_ats"
            result["is_external"] = True
            result["message"]     = "External ATS (Company site apply)"
            return result

        # Find Native Apply button (must strictly be a BUTTON element, never a container)
        apply_btn = page.query_selector("button#apply-button:not([disabled]), button.apply-button:not([disabled])")
        if not apply_btn:
            for b in page.query_selector_all("button:not([disabled])"):
                txt = b.inner_text().strip().lower()
                if "applied" in txt or "save" in txt:
                    continue
                if "apply" in txt:
                    apply_btn = b
                    break

        if not apply_btn:
            result["message"] = "Apply button not found on page"
            return result

        # Scroll into view and click
        apply_btn.scroll_into_view_if_needed()
        time.sleep(0.5)
        try:
            apply_btn.click(timeout=3000)
        except Exception:
            _js_click_el(page, apply_btn)
        time.sleep(random.uniform(2.5, 3.5))

        # 1. Check FIRST if daily application / quota / form fill limit is reached
        is_limited, limit_reason = _check_naukri_limit_reached(page)
        if is_limited:
            result["status"]  = "limit_reached"
            result["message"] = limit_reason
            return result

        # 2. Check if 1-Click Success occurred immediately
        # (Naukri replaces the apply button with <span class="already-applied">Applied</span>)
        for el in page.query_selector_all(".already-applied, [class*='already-applied']"):
            txt = el.inner_text().strip().lower()
            if txt in ("applied", "already applied"):
                result["status"]  = "applied"
                result["message"] = "Applied successfully via 1-click apply"
                return result

        success_msg = page.query_selector(
            "[class*='success-msg'], "
            "div:has-text('Successfully applied'), "
            "div:has-text('Application sent'), "
            "div:has-text('Applied successfully')"
        )
        if not success_msg:
            msg_banner = page.query_selector(".apply-message")
            if msg_banner and msg_banner.is_visible():
                b_txt = msg_banner.inner_text().strip().lower()
                if any(ok in b_txt for ok in ("successfully", "application sent", "applied")) and not any(
                    bad in b_txt for bad in ("limit", "quota", "expired", "exceeded", "error", "fail")
                ):
                    success_msg = msg_banner
        if success_msg:
            result["status"]  = "applied"
            result["message"] = "Applied successfully via 1-click apply"
            return result

        # Check if Screening Questionnaire or Chatbot opened
        chatbot = page.query_selector(
            ".chatbot_Drawer, .chatbot_content, .chatbot_MessageContainer, "
            ".questContainer, form[name='chatbotForm'], [class*='apply-dialog']"
        )

        chatbot_solved = False
        if chatbot:
            log.info("[Naukri Apply] 📝 Screening questionnaire detected — solving answers...")
            for turn in range(8):
                drawer = page.query_selector(".chatbot_Drawer, .chatbot_content, .questContainer, form[name='chatbotForm']")
                if not drawer or not drawer.is_visible():
                    if turn > 0:
                        chatbot_solved = True
                    break

                # Check if limit reached during screening form
                is_limited, limit_reason = _check_naukri_limit_reached(page)
                if is_limited:
                    result["status"]  = "limit_reached"
                    result["message"] = limit_reason
                    _close_any_modal(page)
                    return result

                # Check what question was asked by the chatbot
                bot_msgs = page.query_selector_all(".chatbot_Drawer .botMsg, .botMsg, [class*='quest-text'], [class*='question-text']")
                latest_q = bot_msgs[-1].inner_text().strip() if bot_msgs else ""

                # Check if completion message
                if any(w in latest_q.lower() for w in ["successfully applied", "application sent", "applied successfully", "thank you for applying"]):
                    chatbot_solved = True
                    break

                # 1. Answer Radio options if present
                radios = page.query_selector_all(".chatbot_Drawer .ssrc__label, .chatbot_Drawer label, .questContainer input[type='radio']")
                if radios:
                    chosen = None
                    q_bot_lower = latest_q.lower()
                    if any(w in q_bot_lower for w in ["previously", "applied before", "interviewed", "last 6 months", "cooling", "bond", "service agreement", "ex-employee", "ex employee", "former employee", "past employee", "ex-any", "worked here before", "worked before"]):
                        chosen = page.query_selector(
                            ".chatbot_Drawer .ssrc__label:has-text('No'), .chatbot_Drawer label:has-text('No')"
                        )
                    elif any(w in q_bot_lower for w in ["having pf", "have pf", "provident fund", "pf deduction", "epf", "uan"]):
                        yn = "Yes" if candidate.get("has_pf") else "No"
                        chosen = page.query_selector(
                            f".chatbot_Drawer .ssrc__label:has-text('{yn}'), .chatbot_Drawer label:has-text('{yn}')"
                        )
                    elif any(w in q_bot_lower for w in ["notice", "days", "joining"]):
                        if candidate.get("immediate_joiner"):
                            pats = ["immediate", "15 days or less", "0 day", "less than 15", "within 15", "15 days"]
                        else:
                            nd = str(candidate.get("notice_days", ""))
                            month = {"30": "1 month", "60": "2 month", "90": "3 month"}.get(nd, "")
                            pats = [p for p in (nd, month) if p]
                        for pat in pats:
                            chosen = next((r for r in radios if pat in r.inner_text().lower()), None)
                            if chosen:
                                break
                    else:
                        skill_yrs = _resolve_skill_experience(q_bot_lower, candidate)
                        if skill_yrs is not None:
                            try:
                                whole = int(float(skill_yrs))
                            except ValueError:
                                whole = 0
                            pats = [skill_yrs, f"{whole}-{whole + 1}", f"{whole} to {whole + 1}",
                                    f"{whole}+", f"{max(whole - 1, 0)}-{whole}", str(whole)]
                            for pat in pats:
                                chosen = next((r for r in radios if pat in r.inner_text().lower()), None)
                                if chosen:
                                    break
                    if not chosen:
                        chosen = page.query_selector(".chatbot_Drawer .ssrc__label:has-text('Yes'), .chatbot_Drawer label:has-text('Yes')")
                    if not chosen and radios:
                        chosen = radios[0]
                    if chosen:
                        try:
                            chosen.click(timeout=1500)
                        except Exception:
                            _js_click_el(page, chosen)
                        time.sleep(0.8)

                # 2. Answer text inputs inside chatbot from profile (+ shared AI chain for open questions)
                text_input = page.query_selector(
                    ".chatbot_Drawer .textArea[contenteditable='true'], "
                    ".chatbot_Drawer input[type='text'], .chatbot_Drawer textarea, "
                    ".questContainer input[type='text'], .questContainer textarea"
                )
                if text_input and text_input.is_visible():
                    try:
                        ai_answer = generate_ai_screening_answer(
                            question=latest_q,
                            candidate=candidate,
                            job=job,
                        )
                        log.info(f"[Naukri Apply] 🤖 Screening Answer: \"{ai_answer}\"")
                        text_input.click()
                        time.sleep(0.3)
                        page.keyboard.type(ai_answer, delay=15)
                        time.sleep(0.8)
                    except Exception as err:
                        log.warning(f"[Naukri Apply] ⚠️ Error typing answer: {err}")

                # Also run general form solver for static inputs if any
                form_logs = _solve_naukri_screening_form(page, candidate)
                for fl in form_logs:
                    log.info(f"[Naukri Apply] 📝 {fl}")

                # 3. Click Send / Save button
                send_btn = page.query_selector(
                    ".chatbot_Drawer .sendMsg, .chatbot_Drawer .send, "
                    ".chatbot_Drawer button:has-text('Save'), .chatbot_Drawer button:has-text('Submit'), "
                    ".chatbot_content button:has-text('Submit'), .chatbot_content button:has-text('Save and Apply'), "
                    ".chatbot_content button:has-text('Next'), form[name='chatbotForm'] button[type='submit']"
                )
                if send_btn:
                    try:
                        send_btn.click(timeout=2000)
                    except Exception:
                        _js_click_el(page, send_btn)
                    time.sleep(random.uniform(2.5, 3.5))

                # Check if limit exceeded after sending answer
                is_limited, limit_reason = _check_naukri_limit_reached(page)
                if is_limited:
                    result["status"]  = "limit_reached"
                    result["message"] = limit_reason
                    _close_any_modal(page)
                    return result

                # Check if succeeded
                confirmed = False
                for b in page.query_selector_all(".already-applied, [class*='already-applied']"):
                    if "applied" in b.inner_text().strip().lower():
                        confirmed = True
                        break
                if not confirmed:
                    confirmed = page.query_selector(
                        ".apply-message, div:has-text('Successfully applied'), "
                        "div:has-text('Application sent')"
                    )
                if confirmed:
                    chatbot_solved = True
                    break

        # Final verification
        post_applied = False
        for b in page.query_selector_all(".already-applied, [class*='already-applied']"):
            if "applied" in b.inner_text().strip().lower():
                post_applied = True
                break

        if not post_applied:
            post_applied = page.query_selector(
                "div:has-text('Successfully applied'), "
                "div:has-text('Application sent')"
            )

        # Check if an unclicked Apply button is still present
        apply_btn_still_there = page.query_selector("button#apply-button:not([disabled]), button.apply-button:not([disabled])")
        if not apply_btn_still_there:
            for b in page.query_selector_all("button:not([disabled])"):
                txt = b.inner_text().strip().lower()
                if "applied" in txt or "save" in txt:
                    continue
                if "apply" in txt:
                    apply_btn_still_there = b
                    break

        # Check if daily limit reached before marking failure
        is_limited, limit_reason = _check_naukri_limit_reached(page)
        if is_limited:
            result["status"]  = "limit_reached"
            result["message"] = limit_reason
            return result

        if post_applied or success_msg:
            result["status"]  = "applied"
            result["message"] = "Successfully applied via Naukri"
        elif chatbot_solved:
            result["status"]  = "applied"
            result["message"] = "Application submitted via screening chatbot"
        elif not apply_btn_still_there:
            result["status"]  = "applied"
            result["message"] = "Application submitted"
        else:
            result["status"]  = "failed"
            result["message"] = "Application incomplete — screening questions required manual response"

    except Exception as e:
        is_limited, limit_reason = _check_naukri_limit_reached(page)
        if is_limited:
            result["status"]  = "limit_reached"
            result["message"] = limit_reason
            return result
        result["status"]  = "failed"
        result["message"] = str(e)[:200]
        _close_any_modal(page)

    return result
