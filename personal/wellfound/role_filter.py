"""
personal/wellfound/role_filter.py
Decide whether a Wellfound job is one YOU want, from YOUR profile's answers only.

Nothing about any field (DevOps, sales, support, analytics…) is built in: every person's profile.env decides,
so the same rules work for a DevOps engineer, a software developer or a customer-success specialist.

Two checks:
  · role_match():     is this one of your roles? Used WHILE SCRAPING, so it's deliberately broad:
                      saving a few extra jobs is fine, missing yours is not.
  · is_desired_job(): should we APPLY? role_match() plus every answer in your profile. Strict.

role_match: a job is one of your roles when
  1. its title contains one of your search titles (WF_TITLE_KEYWORDS, or words derived from your role pages),
     as whole words, or you answered WF_ANY_TECH_JOB=yes and it's a software/tech title; and
  2. the role the title is for (read from its main part: "Implementation Engineer, Customer Support" → engineer)
     is a role you search for, i.e. a role word one of your search terms ends on (role pages, title keywords,
     YOUR_ROLE, TARGET_ROLE_KEYWORDS). A "devops engineer" search never takes "DevOps Recruiter"; an
     "operations analyst" search never takes "Security Operations Engineer".

is_desired_job adds your answers:
  3. the kind of post: co-founder, equity-only/unpaid, volunteer, internship, contract (WF_*_JOBS questions);
  4. no word from your exclusions (EXCLUDE_TITLE_KEYWORDS / WF_EXCLUDE_TITLE_KEYWORDS);
  5. no seniority word when you target <= 3 years (MAX_TARGET_EXPERIENCE), unless it's part of your own titles;
  6. its minimum experience fits MAX_TARGET_EXPERIENCE;
  7. it's remote when your location is "remote".
"""

from __future__ import annotations

import re

# Seniority words, applied only when YOUR MAX_TARGET_EXPERIENCE is <= 3 years.
SENIORITY = ("senior", "sr", "staff", "principal", "lead", "head", "director", "vp", "vice president",
             "manager", "architect", "chief", "distinguished", "fellow", "cto", "ceo")
_JUNIOR_RE = r"\b(junior|jr|associate|entry|new grad|graduate)\b"

# Plain-English words that NAME a role. This is grammar, not a preference: it lets the filter read which
# role a title is for ("Account Executive" → executive). Whether that role is wanted comes only from
# the person's own search terms.
ROLE_NOUNS = ("engineer", "developer", "programmer", "architect", "administrator", "analyst", "scientist",
              "researcher", "specialist", "manager", "designer", "consultant", "executive", "representative",
              "coordinator", "writer", "editor", "marketer", "recruiter", "accountant", "officer", "strategist",
              "tester", "technician", "intern", "trainee", "evangelist", "advocate", "expert", "generalist",
              "assistant", "owner", "partner", "leader", "founder", "cofounder", "operator", "instructor",
              "teacher", "tutor", "trainer", "counsel")
# Where a title's main part ends: "Implementation Engineer, Customer Support" / "Software Engineer - Agents (AI)"
_SEGMENT_SPLIT = re.compile(r"\s[-–—]\s|[–—]|[,(\[\]|:@·]")
# Alternatives inside the main part: "Data Engineer / Analyst", "Strategist & Project Manager"
_ALTERNATIVES = re.compile(r"/|&|\+|\band\b|\bor\b", re.I)
# Generic words dropped when deriving title keywords from slugs ("devops-engineer" → "devops")
_GENERIC = {"engineer", "developer", "dev", "specialist", "expert"}
# Slug bases too broad on their own — keep the full phrase ("software-engineer" → "software engineer")
_KEEP_FULL = {"software", "systems", "ai", "data", "cloud", "api", "applied", "full", "stack"}

# ── WF_ANY_TECH_JOB=yes: what a "software / tech job" title is ──
TECH_ROLES = ("engineer", "developer", "programmer", "architect")
_TECH_WORDS = re.compile(r"\b(sre|devops|devsecops|mlops|sdet|swe|sde)\b")
# Engineering that isn't software, and engineering-titled sales roles. Add more with WF_TECH_EXCEPT; a title
# you list yourself in WF_TITLE_KEYWORDS ("hardware engineer") always counts.
DEFAULT_TECH_EXCEPT = ("mechanical", "electrical", "electronics", "civil", "structural", "chemical", "hardware",
                       "manufacturing", "process", "industrial", "mechatronics", "aerospace", "spacecraft",
                       "satellite", "propulsion", "avionics", "rf", "analog", "pcb", "asic", "fpga", "hvac",
                       "thermal", "optical", "photonics", "semiconductor", "cellular", "biomedical",
                       "sales", "presales", "pre sales", "gtm", "go to market")
# Words that say nothing about WHAT a title's work is ("Engineer II", "Founding Engineer")
_LEVEL_WORDS = {"i", "ii", "iii", "iv", "v", "1", "2", "3", "4", "5", "junior", "jr", "senior", "sr", "staff", "lead",
                "principal", "founding", "mid", "level", "middle", "associate", "entry", "new", "grad", "the", "a", "an"}

# ── Kinds of post the profile answers yes/no to ──
# kind → (label, profile setting, default answer)
POST_KINDS = {
    "cofounder":   ("co-founder post", "WF_COFOUNDER_JOBS", False),
    "equity_only": ("equity-only / unpaid", "WF_EQUITY_ONLY_JOBS", False),
    "volunteer":   ("volunteer post", "WF_VOLUNTEER_JOBS", False),
    "internship":  ("internship", "WF_INTERNSHIPS", False),
    "contract":    ("contract job", "WF_CONTRACT_JOBS", True),
}
DEFAULT_ALLOW = {kind: default for kind, (_, _, default) in POST_KINDS.items()}
# Role words that are really a KIND of post, decided by the answers above rather than by your search
_KIND_ROLES = {"intern", "trainee", "founder", "cofounder"}
_COFOUNDER_RE = re.compile(r"\bco[\s-]?founders?\b|\bfounding partners?\b", re.I)
_EQUITY_TITLE_RE = re.compile(r"\bequity[\s-]*(only|based)\b|\bsweat equity\b|\bunpaid\b|\bno salary\b"
                              r"|\b(commission|compensation)[\s-]only\b", re.I)
_EQUITY_TEXT_RE = re.compile(r"\bequity[\s-]only\b|\b100\s?% equity|\bno salary\b|\bno cash compensation\b"
                             r"|\bsweat equity\b|\bcommission[\s-]only\b|\bunpaid (position|role|internship|opportunity)\b",
                             re.I)
_PERCENT_ONLY_RE = re.compile(r"^\s*[\d.]+\s*%\s*(?:[–-]\s*[\d.]+\s*%)?\s*$")   # "1.0% – 1.0%": equity, no salary
_VOLUNTEER_RE = re.compile(r"\bvolunteer(s|ing)?\b|\bpro[\s-]?bono\b", re.I)
_INTERN_RE = re.compile(r"\b(intern|interns|internships?|trainees?|apprentices?|apprenticeships?)\b", re.I)
_CONTRACT_RE = re.compile(r"\b(freelance|freelancer|contractor)\b", re.I)


def _norm(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9+#]+", " ", (text or "").lower()).strip() + " "


def title_keywords_from_slugs(slugs: list[str]) -> list[str]:
    """'site-reliability-engineer' → 'site reliability'; 'software-engineer' → 'software engineer'."""
    out: list[str] = []
    for slug in slugs:
        words = [w for w in slug.lower().split("-") if w]
        core = [w for w in words if w not in _GENERIC]
        phrase = " ".join(words) if (not core or (len(core) == 1 and core[0] in _KEEP_FULL)) else " ".join(core)
        if phrase and phrase not in out:
            out.append(phrase)
    return out


def _has(title_n: str, phrase: str) -> bool:
    return _norm(phrase) in title_n


def _singular(word: str) -> str:
    return word[:-1] if word.endswith("s") and word[:-1] in ROLE_NOUNS else word


def _last_role(text: str) -> str:
    """The role word a phrase ends on, English-style ('Specialist Solutions Architect' → 'architect'), or ''.
    A possessive is not the role: "Founder's Associate" is not a founder."""
    words = [_singular(w) for w in _norm(text).split()]
    roles = [w for i, w in enumerate(words) if w in ROLE_NOUNS and words[i + 1:i + 2] != ["s"]]
    return roles[-1] if roles else ""


def _main_part(title: str) -> tuple[str, list[str]]:
    """The first part of a title that names a role, and the role(s) it names (else the first part, [])."""
    parts = [p for p in _SEGMENT_SPLIT.split(title or "") if p.strip()]
    for part in parts:
        roles = [r for r in (_last_role(alt) for alt in _ALTERNATIVES.split(part)) if r]
        if roles:
            return part, list(dict.fromkeys(roles))
    return (parts[0] if parts else ""), []


def title_roles(title: str) -> list[str]:
    """
    The role(s) a job title is for, read from its main part (the first part that names a role):
      'Implementation Engineer, Customer Support' → ['engineer'];  'Software Engineer - AI Agents' → ['engineer']
      'Data Engineer / Analyst' → ['engineer', 'analyst'];          'DevOps' → [] (names no role word)
    """
    return _main_part(title)[1]


def ends_with_role(term: str) -> bool:
    """A job title rather than a skill: 'site reliability engineer' / 'support specialist' → True;
    'kubernetes' / 'executive presentation' → False."""
    words = _norm(term).split()
    return len(words) > 1 and _singular(words[-1]) in ROLE_NOUNS


def searched_roles(search_terms: list[str]) -> set[str]:
    """
    The roles a person searches for, from their own search terms: the role word each term ends on
    ('devops-engineer' → engineer, 'customer success manager' → manager). Skills and phrases that merely
    contain a role word ('executive presentation') don't count.
    """
    out: set[str] = set()
    for term in search_terms or []:
        words = [_singular(w) for w in _norm(term).split()]
        if words and words[-1] in ROLE_NOUNS:
            out.add(words[-1])
    return out


def is_tech_title(title: str, tech_except: list[str] | tuple[str, ...] | None = None) -> bool:
    """
    A software / tech job title, for WF_ANY_TECH_JOB=yes: its main part is for an engineer, developer,
    programmer or architect (or says SRE / DevOps / SDET…), and isn't non-software or sales engineering
    ('Mechanical Engineer', 'Sales Engineer', 'Engineer II, Thermal Design'; see DEFAULT_TECH_EXCEPT).
    tech_except: more words that don't count as tech, added to DEFAULT_TECH_EXCEPT.
    """
    main, roles = _main_part(title)
    text = main
    # A bare main part ("Engineer II") says nothing about the work: the next part does ("…, Thermal Design")
    if not [w for w in _norm(main).split() if _singular(w) not in ROLE_NOUNS and w not in _LEVEL_WORDS]:
        parts = [p for p in _SEGMENT_SPLIT.split(title or "") if p.strip()]
        if main in parts and parts.index(main) + 1 < len(parts):
            text += " " + parts[parts.index(main) + 1]
    m = _norm(text)
    if any(_has(m, w) for w in (*DEFAULT_TECH_EXCEPT, *(tech_except or ()))):
        return False
    return bool(set(roles) & set(TECH_ROLES)) or bool(_TECH_WORDS.search(_norm(main)))


def post_kinds(job: dict) -> list[str]:
    """
    What kind of post this is, from Wellfound's own job type, the title, pay and description:
    'cofounder', 'equity_only', 'volunteer', 'internship', 'contract' (none → an ordinary paid job).
    """
    title = job.get("title") or ""
    jtype = (job.get("job_type") or "").lower().replace("-", "").replace(" ", "")
    pay = job.get("compensation") or ""
    kinds: list[str] = []
    # "CTO / Co-Founder", "Technical Founder": a title FOR a founder is a co-founder post too
    if jtype == "cofounder" or _COFOUNDER_RE.search(title) or {"founder", "cofounder"} & set(title_roles(title)):
        kinds.append("cofounder")
    if (_EQUITY_TITLE_RE.search(title) or _PERCENT_ONLY_RE.match(pay)
            or _EQUITY_TEXT_RE.search(job.get("description") or "")):
        kinds.append("equity_only")
    if _VOLUNTEER_RE.search(title):
        kinds.append("volunteer")
    if jtype == "internship" or _INTERN_RE.search(title):
        kinds.append("internship")
    if jtype == "contract" or _CONTRACT_RE.search(title):
        kinds.append("contract")
    return kinds


def role_match(job: dict, *, title_keywords: list[str], search_terms: list[str] | None = None,
               any_tech: bool = False, tech_except: list[str] | None = None) -> tuple[bool, str]:
    """
    Is this one of your roles? The broad check used while scraping (kinds of post, seniority, experience
    and exclusions are left to is_desired_job, so changing an answer never needs a re-scrape).
    """
    title = job.get("title") or ""
    t = _norm(title)
    matched = [k for k in title_keywords if _has(t, k)]
    tech = any_tech and is_tech_title(title, tech_except)
    if not matched and not tech:
        return False, "title is not one of your roles"

    # The role the title is for must be one you search for ("DevOps Recruiter" for a devops-engineer search).
    # Interns and co-founders are kinds of post: your WF_INTERNSHIPS / WF_COFOUNDER_JOBS answers decide them.
    wanted = searched_roles(list(title_keywords) + list(search_terms or []))
    if wanted:
        wanted |= _KIND_ROLES | (set(TECH_ROLES) if any_tech else set())
        roles = title_roles(title)
        if roles and not any(r in wanted for r in roles):
            return False, f"not a role you search for: {roles[-1]}"

    return True, (f"title matches: {', '.join(matched[:3])}" if matched else "a tech job (WF_ANY_TECH_JOB=yes)")


def is_desired_job(job: dict, *, title_keywords: list[str], exclude: list[str] | None = None,
                   max_experience: float = 3.0, remote_only: bool = False,
                   search_terms: list[str] | None = None, any_tech: bool = False,
                   tech_except: list[str] | None = None, allow: dict | None = None) -> tuple[bool, str]:
    """
    Should we apply? role_match() plus all your answers.
    search_terms: everything else you search for (role pages, YOUR_ROLE titles, TARGET_ROLE_KEYWORDS).
    allow: your yes/no answers per kind of post (see POST_KINDS); unanswered → DEFAULT_ALLOW.
    """
    ok, why = role_match(job, title_keywords=title_keywords, search_terms=search_terms, any_tech=any_tech,
                         tech_except=tech_except)
    if not ok:
        return False, why
    title = job.get("title") or ""
    t = _norm(title)

    answers = {**DEFAULT_ALLOW, **(allow or {})}
    for kind in post_kinds(job):
        if not answers.get(kind, True):
            label, setting, _ = POST_KINDS[kind]
            return False, f"{label} ({setting}=no)"

    # Words that are part of YOUR desired roles are never excluded as seniority (e.g. a Customer Success
    # profile targets "customer success manager": "manager" may not block it).
    matched = [k for k in title_keywords if _has(t, k)]
    desired = [_norm(k) for k in title_keywords]
    matched_tokens = {tok for k in matched for tok in _norm(k).split()}

    def is_mine(word: str) -> bool:
        w = _norm(word)
        # part of one of your desired roles, or shares a word with the role this title matched
        return any(w in d for d in desired) or bool(set(w.split()) & matched_tokens)

    blocked = [w for w in (exclude or []) if _has(t, w)]
    if max_experience <= 3:
        blocked += [w for w in SENIORITY if _has(t, w) and not is_mine(w)]
    # An explicit junior marker ("Junior", "Associate") overrides seniority words only — never your exclusions
    if blocked and not (set(blocked) <= set(SENIORITY) and re.search(_JUNIOR_RE, title, re.I)):
        return False, f"excluded title word: {blocked[0]}"

    try:
        min_exp = float(job.get("min_exp") or 0)
    except (TypeError, ValueError):
        min_exp = 0.0
    if min_exp > max_experience:
        return False, f"needs {min_exp:g}+ years (you target <= {max_experience:g})"

    if remote_only:
        text = f"{title} {job.get('location') or ''}".lower()
        remote = job.get("remote") in (True, "True", "true", 1) or any(
            w in text for w in ("remote", "anywhere", "work from home", "wfh", "distributed"))
        if not remote:
            return False, "not remote"

    return True, why
