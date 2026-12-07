"""
engine/ai/email_templates.py
Template emails and subjects for when no AI provider answers or an AI draft fails a check, and the candidate
track detection (DevOps/Cloud, data analyst, account manager…) that the AI writer shares.

Do NOT add a sign-off or name at the end of a template: SMTPHandler.attach_signature() strips closings and
appends the verified signature.
"""

import random

from engine.core.config import Config


def detect_profile_track(post_text: str = "") -> str:
    """
    Detect whether post is targeting:
    - 'data_analyst' (Data Analyst, Business Analyst, BI, Analytics, Python/SQL/PowerBI)
    - 'account_manager' (Key Account Manager, Account Manager, Customer Support/Success, E-Commerce, CRM)
    - 'general' (Standard profile / DevOps / other)
    """
    if not post_text:
        return "general"
    low = post_text.lower()
    da_keywords = (
        "data analyst", "data analysis", "business analyst", "business analysis",
        "business intelligence", "bi analyst", "analytics", "power bi", "powerbi",
        "sql", "python", "pandas", "numpy", "kpi dashboard", "tableau", "eda",
        "reporting analyst", "mis analyst", "dashboard", "data model"
    )
    da_score = sum(1 for kw in da_keywords if kw in low)

    kam_keywords = (
        "account manager", "key account", "customer support", "customer success",
        "customer service", "process advisor", "client relations", "crm", "sla",
        "csat", "e-commerce", "ecommerce", "marketplace", "flipkart", "shopsy",
        "vendor onboarding", "seller onboarding", "gmv", "odr"
    )
    kam_score = sum(1 for kw in kam_keywords if kw in low)

    if da_score > kam_score:
        return "data_analyst"
    elif kam_score > da_score:
        return "account_manager"
    return "general"


# Software Engineer + Cloud/DevOps style (spam-clean)
_FALLBACK_BODIES = [
    """Hi there,

I came across your post regarding the {role} opportunity and would like to express my strong interest.

As a Software Engineer with {experience} of hands-on experience and a deep focus on software development, cloud platforms (AWS/GCP), and DevOps, I build scalable backend services while automating CI/CD delivery and containerized infrastructure (Docker, Kubernetes, Terraform). My core strengths span {top_skills}, allowing me to write clean, resilient code and deploy it reliably to production.

I would welcome the opportunity to discuss how my combined software development and cloud/DevOps background can add immediate value to your team. Please find my updated resume attached for your review.""",
    """Hello,

Your post caught my attention — the blend of engineering challenges and modern delivery aligns closely with my work over the past {experience}.

I am a Software Engineer with practical expertise across {top_skills}, focused on bridging modern backend development (Python, Go, APIs) with cloud automation, Kubernetes orchestration, and proactive observability (Prometheus, Grafana). I take strong ownership of both application logic and the cloud infrastructure powering it.

My single-page resume is attached, and I would be glad to connect for a quick conversation.""",
    """Hi,

I saw your hiring post and wanted to reach out directly regarding the {role} position.

I am a Software Engineer with {experience} of hands-on experience across {top_skills}, with a strong commitment to scalable software engineering, cloud architecture, and DevOps practices. Whether architecting backend services, streamlining automated deployment pipelines, or troubleshooting production systems, I focus on delivering speed and stability.

I believe my engineering foundation and cloud/DevOps skill set align well with your team's goals. Please find my updated resume attached for your review.""",
    """Hi there,

I came across your opening for the {role} role and would love to be considered.

Over the past {experience}, I have combined software engineering with cloud and DevOps automation across {top_skills}. My work centers on building maintainable services, containerizing workloads, managing cloud infrastructure as code, and keeping production systems highly available and secure.

Please find my updated resume attached for review. I look forward to connecting and discussing how I can contribute to your engineering milestones.""",
]


# Track 1: Data Analyst & Business Analyst
_ANALYST_DA_BODIES = [
    """Hi there,

I came across your post regarding the Data / Business Analyst opportunity and would like to express my strong interest.

As a B.Tech graduate with 2+ years of hands-on experience across business operations and analytics, I specialize in translating complex operational and transactional datasets into actionable business intelligence. My core technical strengths include Python (Pandas, NumPy), SQL for multi-table queries and data modeling, Power BI (custom DAX measures and interactive KPI dashboards), and Advanced Excel (Power Query, XLOOKUP, Pivot Tables). In previous roles, I audited daily performance dashboards, conducted exploratory data analysis (EDA), and identified revenue leakages to drive commercial growth.

Please find my updated resume attached for your review. I would welcome the opportunity to discuss how my analytical rigor and problem-solving mindset can contribute to your team.""",
    """Hello,

Your post regarding the Data / Business Analytics role caught my attention — the requirements align directly with my background in data manipulation, KPI dashboarding, and business intelligence.

Over the past 2 years, I have leveraged Python, SQL, Power BI, and Advanced Excel to analyze daily marketplace metrics, build automated reporting pipelines, and surface actionable insights that optimize conversion and performance. Combining an engineering problem-solving foundation with commercial acumen, I focus on turning raw numbers into strategic clarity.

My single-page resume is attached, and I would be glad to connect for a brief conversation.""",
]


# Track 2: Key Account Manager & Customer Support / Operations
_ANALYST_KAM_BODIES = [
    """Hi there,

I came across your post regarding the Key Account Management / Client Operations opportunity and would like to express my strong interest.

With 2+ years of cross-functional experience directing key account portfolios across e-commerce marketplaces and managing enterprise client relationships, I have consistently driven measurable improvements in GMV growth, pricing optimization, Order Defect Rate (ODR) reduction, and SLA/CSAT excellence. I collaborate smoothly across Category, Finance, Supply Chain, and Support teams to eliminate operational bottlenecks and elevate customer satisfaction.

Please find my updated resume attached for your review. I would love the chance to connect and discuss how I can contribute to your team's operational and growth goals.""",
    """Hello,

Your hiring post caught my attention — the responsibilities outlined align closely with my 2+ years of experience across E-Commerce Key Account Management, Enterprise CRM, and Multi-Channel Customer Support.

In my recent roles managing seller and client portfolios, I audited daily sales performance, accelerated GMV growth through targeted promotions and pricing optimization, and maintained strict SLA compliance while sustaining top-tier CSAT scores. I take strong ownership of account health, partner onboarding, and cross-departmental coordination.

My resume is attached, and I look forward to the possibility of discussing how I can add value to your team.""",
]


_FALLBACK_SUBJECTS = [
    "Application: {role} — {name} ({skill1}, {skill2})",
    "Application: {role} at {company} — {name}",
    "{name} — {role} ({skill1}, {skill2} | {experience})",
    "{role} Role — {name} (Resume Attached)",
    "Application: {role} — {name} ({skill1}, {skill2}, {skill3})",
    "{name} — Software Engineer (Cloud & DevOps Focus)",
    "Application: {role} — {name} (Software Engineering & Cloud Background)",
    "Application: {role} — {name} ({experience} Exp)",
]


def _top_skills(limit: int = 8, post_text: str = "") -> list[str]:
    skills = [s.strip().rstrip(".") for s in Config.YOUR_SKILLS.split(",") if s.strip()]
    if not skills:
        return [Config.YOUR_ROLE] if Config.YOUR_ROLE else ["Domain Expertise"]
    if post_text:
        low = post_text.lower()
        matched = [s for s in skills if s.lower() in low]
        rest = [s for s in skills if s.lower() not in low]
        skills = matched + rest
    return skills[:limit]


def _clean_company_for_subject(company: str) -> str:
    """Return company only if it looks like a short organization name, not a recruiter headline."""
    c = (company or "").strip()
    if not c or len(c) > 35:
        return ""
    low = c.lower()
    if any(word in low for word in ("hiring", "recruiter", "talent", "hr ", "|", "engineer", "specialist", "lead")):
        return ""
    return c


def fallback_email_body(post_text: str = "") -> str:
    """Pick a random spam-clean fallback template tailored to the active profile & post."""
    if Config.PROFILE_NAME in ("sakshi", "analyst", "business_analyst"):
        track = detect_profile_track(post_text)
        if track == "account_manager":
            return random.choice(_ANALYST_KAM_BODIES)
        return random.choice(_ANALYST_DA_BODIES)

    template = random.choice(_FALLBACK_BODIES)
    value_line = f"{Config.YOUR_VALUE_PROPOSITION.strip()} " if Config.YOUR_VALUE_PROPOSITION.strip() else ""
    body = template.format(
        role=Config.YOUR_ROLE,
        experience=Config.YOUR_EXPERIENCE,
        top_skills=", ".join(_top_skills(8, post_text)),
        value_line=value_line,
    )
    return body


def ensure_availability_line(body: str) -> str:
    """Append an availability sentence if YOUR_NOTICE_PERIOD is set and the body doesn't already say it."""
    notice = (Config.active_notice_period() or "").strip()
    if not notice or not body:
        return body
    low = body.lower()
    already = ("immediate joiner", "join immediately", "start immediately", "start right away",
               "immediately available", "available to join", "notice period", notice.lower())
    if any(k in low for k in already):
        return body
    if "immediate" in notice.lower():
        sentence = "I am an immediate joiner and can start right away."
    else:
        sentence = f"Availability: {notice}."
    return body.rstrip() + "\n\n" + sentence


def _short_role() -> str:
    role = (Config.YOUR_ROLE or "Candidate").strip()
    if len(role) <= 38:
        return role
    for sep in ("|", "/", "—", "-"):
        if sep in role:
            head = role.split(sep, 1)[0].strip()
            if head:
                return head
    return role[:38].strip()


def fallback_subject(company: str = "", post_text: str = "") -> str:
    """Pick a random spam-clean fallback subject tailored to the active profile."""
    clean_co = _clean_company_for_subject(company)
    short_role = _short_role()

    if Config.PROFILE_NAME in ("sakshi", "analyst", "business_analyst"):
        cand_name = (Config.YOUR_NAME or "Candidate").strip()
        track = detect_profile_track(post_text)
        if track == "account_manager":
            kam_subjects = [
                f"Application: Key Account Manager — {cand_name}",
                f"Application: Customer Success / Operations — {cand_name}",
                f"Key Account Manager Role — {cand_name} (Resume Attached)",
            ]
            if clean_co:
                kam_subjects.append(f"Account Manager Role at {clean_co} — {cand_name}")
            return random.choice(kam_subjects)[:85]
        else:
            da_subjects = [
                f"Application: Data / Business Analyst — {cand_name} (SQL, Power BI)",
                f"Data Analyst Role — {cand_name} (Python, SQL, Power BI)",
                f"Application: Business Analyst — {cand_name}",
            ]
            if clean_co:
                da_subjects.append(f"Data Analyst Role at {clean_co} — {cand_name}")
            return random.choice(da_subjects)[:85]

    skills_list = _top_skills(3, post_text)
    has_two_skills = len(skills_list) >= 2
    short_role = _short_role()

    candidates = []
    for tmpl in _FALLBACK_SUBJECTS:
        if "{company}" in tmpl and not clean_co:
            continue
        if "{skill2}" in tmpl and not has_two_skills:
            continue
        candidates.append(tmpl)
    if not candidates:
        candidates = ["{role} Role — {name} (Resume Attached)"]

    short_skills = [s.split("(", 1)[0].strip() for s in skills_list if s.split("(", 1)[0].strip()]
    s1 = short_skills[0][:24] if len(short_skills) > 0 else short_role
    s2 = short_skills[1][:24] if len(short_skills) > 1 else Config.YOUR_EXPERIENCE
    s3 = short_skills[2][:24] if len(short_skills) > 2 else Config.YOUR_EXPERIENCE

    rendered = []
    for tmpl in candidates:
        cand = tmpl.format(
            name=Config.YOUR_NAME,
            role=short_role,
            experience=Config.YOUR_EXPERIENCE,
            company=clean_co or "your team",
            skill1=s1,
            skill2=s2,
            skill3=s3,
        )
        if len(cand) <= 85:
            rendered.append(cand)
    if not rendered:
        return f"{short_role} Role — {Config.YOUR_NAME}"[:85]
    return random.choice(rendered)
