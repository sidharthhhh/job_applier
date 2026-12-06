"""
engine/ai/spam_check.py
Spam-trigger words (the AI is told never to use them), a draft's spam score, and cleaners for AI-written
bodies and subjects (shouting caps are lowered; technical acronyms such as AWS or SQL are kept).
"""

import re

from engine.core.config import Config


SPAM_WORDS = [
    "guaranteed", "free", "urgent", "act now",
    "click here", "apply now", "don't miss", "limited time",
    "exclusive", "amazing", "incredible", "best ever",
    "100%", "no experience", "earn money", "work from home",
    "congratulations", "winner", "selected", "offer expires",
]


# Technical, business, product, and analytics acronyms that should NOT be flagged as spam caps
TECH_ACRONYMS = {
    # DevOps / Cloud / SRE / Tech
    "SRE", "IAC", "CICD", "K8S", "EKS", "GKE", "AKS", "ECS", "ECR", "EC2",
    "AWS", "GCP", "AZURE", "OCI", "VPC", "VPN", "DNS", "CDN", "SSL", "TLS",
    "SSH", "HTTP", "HTTPS", "GRPC", "TCP", "UDP", "YAML", "JSON", "TOML",
    "RBAC", "IAM", "CIDR", "NAT", "ALB", "NLB", "ELB", "ASG", "WAF", "KMS",
    "SSM", "SQS", "SNS", "RDS", "ELK", "EFK", "APM", "OTEL", "RCA", "SLA",
    "SLO", "SLI", "MTTR", "MTTD", "VM", "VMS", "OS", "CLI", "SDK", "DB",
    "SQL", "NOSQL", "ORM", "SMTP", "IMAP", "SOC", "SOC2", "ISO", "PCI",
    "CKA", "CKAD", "CKS", "SAA", "RHCE", "PM2", "API", "APIS", "REST",
    # Business / Product / Data / Analytics / Operations
    "BA", "PO", "PM", "APM", "BI", "KPI", "KPIS", "OKR", "OKRS", "ROI",
    "GMV", "ODR", "CSAT", "NPS", "CRM", "ERP", "BRD", "FRD", "PRD", "UAT",
    "SOP", "TAT", "MIS", "GTM", "B2B", "B2C", "SAAS", "BPO", "MBA", "BTECH",
    "UAE", "JIRA", "SQL", "ETL", "UI", "UX", "QA", "MVP",
    # General / AI / Business
    "AI", "ML", "DL", "LLM", "LLMS", "NLP", "RAG", "MLOPS", "DEVSECOPS",
    "GPU", "GPUS", "CUDA", "SOTA", "PWC", "IBM", "TCS", "SAP", "AMD",
    "IIT", "NIT", "USA", "NYC", "HR", "CEO", "CTO", "VP", "IT",
}


def _allowed_acronyms() -> set[str]:
    if not Config.PROFILE_ACRONYMS:
        return TECH_ACRONYMS
    return TECH_ACRONYMS | set(Config.PROFILE_ACRONYMS)


def check_spam_score(text: str) -> dict:
    """
    Spam score checker.
    Returns score (0=clean, higher=spammier) and triggered words.
    """
    text_lower = text.lower()
    triggered = [w for w in SPAM_WORDS if w in text_lower]

    allowed = _allowed_acronyms()
    raw_caps = re.findall(r"\b[A-Z]{4,}\b", text)
    caps_words = [w for w in raw_caps if w.upper() not in allowed]

    exclamations = text.count("!")
    links = len(re.findall(r"http[s]?://", text))

    score = (
        len(triggered) * 3
        + len(caps_words) * 2
        + exclamations * 2
        + links * 5
    )
    return {
        "score": score,
        "triggered_spam_words": triggered,
        "caps_words": caps_words,
        "exclamations": exclamations,
        "links": links,
        "is_clean": score == 0,
    }


def _clean_caps_match(match: re.Match) -> str:
    word = match.group(1)
    return word if word.upper() in _allowed_acronyms() else word.title()


def clean_email_body(body: str) -> str:
    """Post-process AI output to strip markdown formatting and spam signals."""
    body = re.sub(r"\*\*(.+?)\*\*", r"\1", body)
    body = body.replace("`", "")
    body = body.replace("!", ".")
    body = re.sub(r"http[s]?://\S+", "", body)
    body = re.sub(r"\b([A-Z]{3,})\b", _clean_caps_match, body)
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    return body


def clean_subject(subject: str) -> str:
    """Remove markdown, spam signals, and prefixes from subject line."""
    subject = re.sub(r"\*\*(.+?)\*\*", r"\1", subject)
    subject = subject.strip().strip('"\'`*')
    subject = re.sub(r"^(?:subject|re)\s*[:\-]\s*", "", subject, flags=re.IGNORECASE)
    subject = subject.replace("!", "")
    subject = re.sub(r"\b([A-Z]{3,})\b", _clean_caps_match, subject)
    return subject.strip()
