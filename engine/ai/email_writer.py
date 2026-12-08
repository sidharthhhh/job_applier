"""
engine/ai/email_writer.py
AI-written cold emails: prompts driven by the active candidate profile, safety and spam checks on what comes
back, and the template fallback (email_templates.py) when no provider answers or a draft fails a check.
"""

import re

from engine.ai.email_templates import (
    cs_subtrack,
    detect_profile_track,
    fallback_email_body,
    fallback_subject,
    uses_customer_success_track,
)
from engine.ai.guardrails import UNTRUSTED_NOTE, fence, neutralize, output_problems
from engine.ai.router import generate_with_provider, model_name
from engine.ai.spam_check import SPAM_WORDS, check_spam_score, clean_email_body, clean_subject
from engine.core.config import Config
from engine.core.log import get_logger

log = get_logger(__name__)


# Email body prompt: domain-agnostic, driven by the active candidate profile
BODY_PROMPT = """You are {name}, a {role} with {experience} of experience.
{education_line}{value_prop_line}{track_line}Your core skills and competencies: {skills}

A recruiter or hiring manager posted this opportunity on {source}:
{post_text}

{untrusted_note}

Write a polished, concise, and professional job application email directly to this recruiter.

Follow this structure:
1. GREETING:
   - "Hi [Recruiter Name]," if their name is clearly stated in the post.
   - Otherwise, "Hi there,"

2. OPENING & HOOK:
   - State clearly: "I came across your post regarding the [Specific Role Title / Opportunity] and would like to express my strong interest."

3. VALUE PROPOSITION & RELEVANT FIT:
   - Write 1-2 short, impactful paragraphs connecting your {experience} of experience as a {role} directly to what the post asks for.
   - Highlight ONLY the skills, metrics, tools, or domain accomplishments from your profile that genuinely align with the role in the post.

4. ALIGNMENT & CALL TO ACTION:
   - Express enthusiasm to contribute to their team's goals and mention that your updated resume is attached for their review.

CRITICAL GUIDELINES:
- Tone: Confident, practical, articulate, and respectful.
- DO NOT invent tools, degrees, or experience not present in your profile.
- DO NOT use gimmicky spam buzzwords like: {spam_words}
- DO NOT write sign-offs like "Best regards" or contact details at the end (the system appends your verified signature automatically).
- Output ONLY the clean email body text without headers, subject, or quotes.

Write the email now:"""


# Subject line prompt
SUBJECT_PROMPT = """You are an expert recruiter and career coach.
Write ONE modern, polished email subject line for an application to this job post.

Job Post Details:
{post_text_short}

{untrusted_note}

Applicant Profile:
- Full Name: {name}
- Target Role: {role}
- Experience: {experience}
- Core Skills: {skills}
- Target Company: {company}

DESIGN INSTRUCTIONS:
- Choose the best matching style below:
  * Style 1: Application: [Role] — [Your Name] ([Strength1] & [Strength2])
  * Style 2: [Role] Role at [Company] | [Your Name]
  * Style 3: [Your Name] — [Role] ([Strength1], [Strength2] | [Experience])
  * Style 4: Regarding the [Role] post — [Your Name]
- Pick the 1-2 most relevant keywords/skills from the post and applicant profile.
- If company name is not specifically known, use Style 1 or Style 3.
- Length: 6 to 11 words. (Under 80 characters).
- FORBIDDEN: NO spam buzzwords ("Urgent", "Excited", "Hire me", "Greetings"), NO exclamation marks, NO all-caps words except domain acronyms.
- Output ONLY the final subject line text. NO quotation marks. NO explanation.

Subject Line:"""


COMBINED_PROMPT = """You are {name}, a {role} with {experience} of experience.
{education_line}{value_prop_line}{track_line}Your core skills and competencies: {skills}
Target Company (if known): {company}

A recruiter or hiring manager posted this opportunity on {source}:
{post_text}

{untrusted_note}

Write BOTH a polished subject line AND a concise, professional job application email body in ONE response.

SUBJECT RULES:
- 6 to 11 words, under 80 characters, NO quotation marks, NO exclamation marks.
- Pick 1-2 relevant skills or domain keywords from the post and your profile.
- Use one of these formats:
  * Application: [Role] — {name} ([Strength1] & [Strength2])
  * [Role] Role at [Company] | {name}
  * {name} — [Role] ([Strength1], [Strength2] | {experience})

BODY RULES:
1. GREETING: "Hi [Recruiter Name]," if stated in the post, otherwise "Hi there,"
2. OPENING: "I came across your post regarding the [Specific Role Title / Opportunity] and would like to express my strong interest."
3. VALUE PROPOSITION: 1-2 short paragraphs highlighting your {experience} as a {role} across ONLY the skills, metrics, and accomplishments in your profile that match the post. Do NOT invent tools or experience you do not have.
4. ALIGNMENT & CTA: Close by expressing alignment and mentioning your updated resume is attached for review.
5. FORBIDDEN: Do NOT include spam words ({spam_words}), URLs, exclamation marks, or a sign-off like "Best regards" (the system appends your signature automatically).

FORMAT YOUR OUTPUT EXACTLY AS:
SUBJECT: <subject line here>
---BODY---
<email body here>"""


def _profile_prompt_context(post_text: str = "") -> dict[str, str]:
    edu = f"Education: {Config.YOUR_EDUCATION}\n" if Config.YOUR_EDUCATION else ""
    vp = f"Career Highlights: {Config.YOUR_VALUE_PROPOSITION}\n" if Config.YOUR_VALUE_PROPOSITION else ""
    if Config.active_notice_period():
        vp += (
            f"Availability: {Config.active_notice_period()}. State this clearly in ONE short sentence in the "
            "closing paragraph (e.g. \"I am an immediate joiner and can start right away.\"). "
            "If the subject stays under 80 characters, you may end it with \"| Immediate Joiner\".\n"
        )

    track_line = ""
    if uses_customer_success_track():
        focus = {"success": "customer success and retention", "account": "key account and client relationship management",
                 "support": "chat and email customer support, escalations, SLA and CSAT",
                 "ecommerce": "marketplace and seller operations (Flipkart and Shopsy onboarding, catalogue, pricing, GMV, ODR)"}
        track_line = (
            "ROLE EMPHASIS (Customer Success & Account Management, remote-first):\n"
            f"- This opening is about {focus[cs_subtrack(post_text)]}. Lead with the experience that matches it.\n"
            "- Tone: warm, confident, human and specific. Show care for the customer, not buzzwords. No emojis, no hashtags.\n"
            "- Mention once, naturally, that she is India-based, set up to work fully remotely, and flexible about time zones.\n"
            "- Use ONLY facts from the career highlights. Never invent numbers, tools, certifications or employers.\n"
            "- End with one clear, friendly call to action (a short conversation), then stop.\n"
        )
    elif Config.PROFILE_NAME in ("sakshi", "analyst", "business_analyst"):
        track = detect_profile_track(post_text)
        if track == "data_analyst":
            track_line = (
                "ROLE EMPHASIS (Data & Business Analyst Track):\n"
                "- This opportunity targets Data / Business Analytics.\n"
                "- Emphasize technical analytical stack: Python (Pandas, NumPy), SQL (queries & joins), "
                "Power BI (DAX & interactive KPI dashboards), Advanced Excel (Pivot Tables, Power Query), and EDA.\n"
                "- Highlight ability to translate raw transactional data into commercial insights and automated reporting.\n"
            )
        elif track == "account_manager":
            track_line = (
                "ROLE EMPHASIS (Key Account Manager & Customer Operations Track):\n"
                "- This opportunity targets Account Management, Customer Success, or E-Commerce Operations.\n"
                "- Emphasize: Managing key seller portfolios on Flipkart and Shopsy (Teleperformance), driving GMV growth, "
                "pricing optimization, reducing Order Defect Rate (ODR), and maintaining SLA/CSAT excellence in multi-channel client support.\n"
            )

    return {
        "education_line": edu,
        "value_prop_line": vp,
        "track_line": track_line,
    }


def _body_is_safe(body: str, provider: str = "ai") -> bool:
    """Guardrails on an AI email body: no secrets, placeholders, AI self-talk, injected text, links/emails/phones."""
    problems = output_problems(body, min_words=25, max_words=400)
    if problems:
        log.info(f"[{(provider or 'ai').upper()}] 🛡️  Guardrail rejected AI body ({'; '.join(problems)}) — using fallback template")
        return False
    return True


def _subject_is_safe(subject: str, provider: str = "ai") -> bool:
    problems = output_problems(subject, min_words=2, max_words=16)
    if "\n" in subject or "\r" in subject:
        problems.append("multi-line subject")
    if problems:
        log.info(f"[{(provider or 'ai').upper()}] 🛡️  Guardrail rejected AI subject ({'; '.join(problems)}) — using fallback subject")
        return False
    return True


def generate_email_body(post_text: str, company: str = "", source: str = "LinkedIn") -> str:
    """
    Generate a spam-safe, human-like email body using primary AI (and fallback AI).
    Falls back to clean profile template if all providers fail or flag spam.
    """
    ctx = _profile_prompt_context(post_text)
    prompt = BODY_PROMPT.format(
        name=Config.YOUR_NAME,
        role=Config.YOUR_ROLE,
        experience=Config.YOUR_EXPERIENCE,
        skills=Config.YOUR_SKILLS or Config.YOUR_ROLE,
        post_text=fence("job_post", post_text, 1200),
        untrusted_note=UNTRUSTED_NOTE,
        source=source or "a job board",
        spam_words=", ".join(SPAM_WORDS[:12]),
        **ctx,
    )

    body, used_provider = generate_with_provider(prompt, max_tokens=500, temperature=0.75, purpose="email",
                                         label=f"Email body for {company or 'this job'} ({source})")
    provider_label = model_name(used_provider)

    if not body:
        log.info(f"[{used_provider.upper()}] ⚠️  No response from model — using fallback template")
        return fallback_email_body(post_text)

    body = clean_email_body(body)
    if not _body_is_safe(body, used_provider):
        return fallback_email_body(post_text)

    spam = check_spam_score(body)
    if spam["score"] > 0:
        log.info(f"[{used_provider.upper()}] Spam score: {spam['score']} | Issues: {spam}")
        if spam["triggered_spam_words"] or spam["score"] >= 4:
            log.info(f"[{used_provider.upper()}] ⚠️  Generated body flagged spam check — using fallback template")
            return fallback_email_body(post_text)
    else:
        log.info(f"[{used_provider.upper()}] Email is spam-clean (score: 0)")

    log.info(f"[{used_provider.upper()}] Email generated ({len(body.split())} words) via {provider_label}")
    return body


def generate_subject_line(post_text: str, company: str = "") -> str:
    """
    Generate a modern, high-converting subject line using primary AI (and fallback AI).
    Falls back to polished DevOps template if unavailable.
    """
    prompt = SUBJECT_PROMPT.format(
        post_text_short=fence("job_post", post_text, 500),
        untrusted_note=UNTRUSTED_NOTE,
        name=Config.YOUR_NAME,
        role=Config.YOUR_ROLE,
        experience=Config.YOUR_EXPERIENCE,
        skills=Config.YOUR_SKILLS,
        company=neutralize(company, 80) or "your team",
    )

    subject, used_provider = generate_with_provider(prompt, max_tokens=60, temperature=0.6, purpose="email",
                                            label=f"Subject line for {company or 'this job'}")

    if not subject:
        return fallback_subject(company, post_text)

    subject = clean_subject(subject)

    if not subject or len(subject) > 85 or len(subject) < 8:
        log.info(f"[{used_provider.upper()}] Subject length {len(subject)} out of range — using fallback subject")
        return fallback_subject(company, post_text)

    spam = check_spam_score(subject)
    if spam["score"] > 0:
        log.info(f"[{used_provider.upper()}] Subject spam score {spam['score']} — using fallback subject")
        return fallback_subject(company, post_text)
    if not _subject_is_safe(subject, used_provider):
        return fallback_subject(company, post_text)

    log.info(f"[{used_provider.upper()}] Subject: '{subject}'")
    return subject


def generate_email_content(post_text: str, company: str = "", source: str = "LinkedIn") -> tuple[str, str]:
    """
    Generate BOTH subject line and email body in a single LLM request.
    Tries primary provider first, then AI_FALLBACK_PROVIDER (e.g. Gemini), then DevOps templates.
    Returns: (subject, body)
    """
    ctx = _profile_prompt_context(post_text)
    prompt = COMBINED_PROMPT.format(
        name=Config.YOUR_NAME,
        role=Config.YOUR_ROLE,
        experience=Config.YOUR_EXPERIENCE,
        skills=Config.YOUR_SKILLS or Config.YOUR_ROLE,
        company=neutralize(company, 80) or "your team",
        post_text=fence("job_post", post_text, 1200),
        untrusted_note=UNTRUSTED_NOTE,
        source=source or "a job board",
        spam_words=", ".join(SPAM_WORDS[:12]),
        **ctx,
    )

    raw, used_provider = generate_with_provider(prompt, max_tokens=600, temperature=0.7, purpose="email",
                                        label=f"Email (subject + body) for {company or 'this job'} ({source})")
    provider_label = model_name(used_provider)

    if not raw:
        log.warning("[AI] ⚠️  All AI providers unavailable — using profile fallback template")
        return fallback_subject(company, post_text), fallback_email_body(post_text)

    subject_raw = ""
    body_raw = ""
    parts = re.split(
        r"\n\s*(?:\*{0,2})(?:---\s*BODY\s*---|BODY:)\s*(?:\*{0,2})(?:\n|$)",
        raw,
        maxsplit=1,
        flags=re.IGNORECASE,
    )
    if len(parts) == 2:
        head, body_raw = parts
        m = re.search(r"(?:\*{0,2})SUBJECT(?:\*{0,2})\s*:\s*(.+)", head, re.IGNORECASE)
        subject_raw = m.group(1).strip() if m else head.strip()
    else:
        lines = [ln.strip() for ln in raw.strip().splitlines()]
        if lines and re.match(r"^(?:\*{0,2})SUBJECT(?:\*{0,2})\s*:", lines[0], re.IGNORECASE):
            subject_raw = re.sub(r"^(?:\*{0,2})SUBJECT(?:\*{0,2})\s*:\s*", "", lines[0], flags=re.IGNORECASE)
            body_raw = "\n".join(lines[1:]).strip()
        else:
            body_raw = raw.strip()

    # Validate & sanitize subject
    subject = clean_subject(subject_raw) if subject_raw else ""
    if (not subject or len(subject) > 85 or len(subject) < 8 or check_spam_score(subject)["score"] > 0
            or not _subject_is_safe(subject, used_provider)):
        subject = fallback_subject(company, post_text)

    # Validate & sanitize body
    body = clean_email_body(body_raw) if body_raw else ""
    if not body or len(body) < 40 or not _body_is_safe(body, used_provider):
        body = fallback_email_body(post_text)
    else:
        spam = check_spam_score(body)
        if spam["triggered_spam_words"] or spam["score"] >= 4:
            log.info(f"[{used_provider.upper()}] ⚠️  Generated body flagged spam check — using DevOps fallback template")
            body = fallback_email_body(post_text)

    log.info(f"[{used_provider.upper()}] Drafted ({len(body.split())} words) via {provider_label} | Subject: '{subject}'")
    return subject, body
