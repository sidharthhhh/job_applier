"""
engine/core/settings/candidate.py - Who you are: name, role, skills, contacts, and the facts job application
forms ask for (CTC, notice period, qualification, location...). All of it comes from the ACTIVE profile only:
a named profile never inherits another person's details from the root .env.
"""

import re as _re
from collections.abc import Callable

from engine.core.paths import resolve_data_path
from engine.core.settings.profile_env import ProfileEnv


def _yes_no(value) -> bool | None:
    """yes / no setting → True / False; None when not set (the question is then left to the AI or to you)."""
    v = str(value or "").strip().lower()
    return True if v in ("yes", "true", "1", "y") else False if v in ("no", "false", "0", "n") else None


class CandidateProfile:
    # provided by Config
    SMTP_EMAIL: str
    KUBERNETES_MODE: bool
    setting: Callable[..., str]
    profile_setting: Callable[..., str]
    PROFILE_NAME: str

    YOUR_NAME: str = "Candidate"
    YOUR_ROLE: str = "Software / Tech Professional"
    YOUR_SKILLS: str = ""
    YOUR_EXPERIENCE: str = "2 years"
    YOUR_EDUCATION: str = ""
    YOUR_LOCATION: str = ""
    YOUR_VALUE_PROPOSITION: str = ""
    YOUR_PROJECTS: str = ""            # "Name: what you built & impact; Name2: ..." (used in AI outreach)
    YOUR_AI_WORKFLOW: str = ""         # how you use AI tools at work (outreach emails); "none" to leave it out
    YOUR_NOTICE_PERIOD: str = ""

    # ─── SCREENING / JOB-FORM ANSWERS (Naukri & other apply forms) ───
    YOUR_ALTERNATE_MOBILE: str = ""
    YOUR_ALTERNATE_EMAIL: str = ""
    CURRENT_CTC: str = ""
    EXPECTED_CTC: str = ""
    NOTICE_PERIOD: str = ""
    HIGHEST_QUALIFICATION: str = ""
    CURRENT_COMPANY: str = ""
    GRADUATION_YEAR: str = ""
    CURRENT_LOCATION: str = ""
    OFFERS_IN_HAND: str = "0"
    RELEVANT_EXPERIENCE: str = ""
    HAS_PF: bool = True
    WILLING_TO_RELOCATE: bool = True
    OTHER_SKILL_YEARS: str = "1"

    PROFILE_ACRONYMS: list[str] = []
    YOUR_MOBILE: str = ""
    YOUR_LINKEDIN: str = ""
    YOUR_GITHUB: str = ""
    YOUR_PORTFOLIO: str = ""
    RESUME_PATH: str = "assets/resume.pdf"

    @classmethod
    def _load_candidate(cls, s: ProfileEnv) -> None:
        # ─── CANDIDATE PROFILE ──────────────────────────────
        cls.YOUR_NAME = s.personal("YOUR_NAME", "Candidate").strip()
        cls.YOUR_ROLE = s.personal("YOUR_ROLE", "Professional").strip()
        cls.YOUR_SKILLS = s.personal("YOUR_SKILLS", "").strip()
        cls.YOUR_EXPERIENCE = s.personal("YOUR_EXPERIENCE", "2 years").strip()
        cls.YOUR_EDUCATION = s.personal("YOUR_EDUCATION", "").strip()
        cls.YOUR_LOCATION = s.personal("YOUR_LOCATION", "").strip()
        cls.YOUR_VALUE_PROPOSITION = s.personal("YOUR_VALUE_PROPOSITION", "").strip()
        cls.YOUR_PROJECTS = s.personal("YOUR_PROJECTS", "").strip()
        cls.YOUR_AI_WORKFLOW = s.personal("YOUR_AI_WORKFLOW", "").strip()
        cls.YOUR_NOTICE_PERIOD = s.personal("YOUR_NOTICE_PERIOD", "").strip()

        # ─── SCREENING / JOB-FORM ANSWERS ───────────────────
        cls.YOUR_ALTERNATE_MOBILE = s.personal("YOUR_ALTERNATE_MOBILE", "").strip()
        cls.YOUR_ALTERNATE_EMAIL = s.personal("YOUR_ALTERNATE_EMAIL", "").strip()
        cls.CURRENT_CTC = s.personal("CURRENT_CTC", "").strip()
        cls.EXPECTED_CTC = s.personal("EXPECTED_CTC", "").strip()
        cls.NOTICE_PERIOD = (s.personal("NOTICE_PERIOD", "") or cls.YOUR_NOTICE_PERIOD).strip()
        cls.HIGHEST_QUALIFICATION = (s.personal("HIGHEST_QUALIFICATION", "") or cls.YOUR_EDUCATION).strip()
        cls.GRADUATION_YEAR = s.personal("GRADUATION_YEAR", "").strip()
        cls.CURRENT_COMPANY = s.personal("CURRENT_COMPANY", "").strip()
        cls.CURRENT_LOCATION = (s.personal("CURRENT_LOCATION", "") or cls.YOUR_LOCATION).strip()
        cls.OFFERS_IN_HAND = s.personal("OFFERS_IN_HAND", "0").strip() or "0"
        cls.RELEVANT_EXPERIENCE = (s.personal("RELEVANT_EXPERIENCE", "") or cls.YOUR_EXPERIENCE).strip()
        cls.HAS_PF = s.personal("HAS_PF", "true").strip().lower() in ("true", "1", "yes")
        cls.WILLING_TO_RELOCATE = s.personal("WILLING_TO_RELOCATE", "true").strip().lower() in ("true", "1", "yes")
        cls.OTHER_SKILL_YEARS = s.personal("OTHER_SKILL_YEARS", "1").strip() or "1"

        raw_acronyms = s.personal("PROFILE_ACRONYMS", "")
        cls.PROFILE_ACRONYMS = [
            a.strip().upper() for a in raw_acronyms.split(",") if a.strip()
        ]

        cls.YOUR_MOBILE = s.personal("YOUR_MOBILE", "").strip()
        cls.YOUR_LINKEDIN = s.personal("YOUR_LINKEDIN", "").strip()
        cls.YOUR_GITHUB = s.personal("YOUR_GITHUB", "").strip()
        cls.YOUR_PORTFOLIO = s.personal("YOUR_PORTFOLIO", "").strip()
        cls.RESUME_PATH = resolve_data_path(s.personal("RESUME_PATH", "assets/resume.pdf"))

    @classmethod
    def screening_profile(cls) -> dict:
        """
        Candidate facts used to answer job-application screening forms (Naukri etc.).
        Built only from the active profile — never from hardcoded personal defaults.
        """

        def _num(text: str, default: str = "") -> str:
            m = _re.search(r"\d+(?:\.\d+)?", text or "")
            return m.group(0) if m else default

        notice = cls.NOTICE_PERIOD or ""
        n_low = notice.lower()
        if _num(notice):
            days = float(_num(notice)) * (30 if "month" in n_low else 1)
            notice_days = str(int(days))
        elif "immediate" in n_low:
            notice_days = "0"
        else:
            notice_days = ""
        immediate = notice_days == "0"

        name_parts = cls.YOUR_NAME.split()
        skills_list = [s.strip() for s in _re.split(r",|\(|\)", cls.YOUR_SKILLS) if s.strip()]
        # Role words (e.g. "DevOps", "Cloud", "Platform", "MLOps") count as core skills too,
        # plus optional CORE_SKILLS for anything not literally in YOUR_SKILLS.
        generic = {"engineer", "engineering", "developer", "specialist", "and", "the", "of", "with", "senior", "junior"}
        role_words = [w for w in _re.split(r"[^A-Za-z0-9+#.]+", cls.YOUR_ROLE) if len(w) >= 2 and w.lower() not in generic]
        extra = [s.strip() for s in cls.setting("CORE_SKILLS", "").split(",") if s.strip()]
        skills_list = list(dict.fromkeys(skills_list + role_words + extra))
        return {
            "name": cls.YOUR_NAME,
            "first_name": name_parts[0] if name_parts else "",
            "last_name": name_parts[-1] if len(name_parts) > 1 else "",
            "email": cls.SMTP_EMAIL,
            "alternate_email": cls.YOUR_ALTERNATE_EMAIL,
            "mobile": cls.YOUR_MOBILE,
            "phone": cls.YOUR_MOBILE,
            "mobile_10": _re.sub(r"\D", "", cls.YOUR_MOBILE)[-10:],
            "alternate_mobile": cls.YOUR_ALTERNATE_MOBILE,
            "alternate_phone": cls.YOUR_ALTERNATE_MOBILE,
            "role": cls.YOUR_ROLE,
            "skills": cls.YOUR_SKILLS,
            "skills_list": skills_list,
            "value_proposition": cls.YOUR_VALUE_PROPOSITION,
            "exp": cls.YOUR_EXPERIENCE,
            "experience": cls.YOUR_EXPERIENCE,
            "exp_years": _num(cls.YOUR_EXPERIENCE, "0"),
            "relevant_exp": cls.RELEVANT_EXPERIENCE,
            "relevant_exp_years": _num(cls.RELEVANT_EXPERIENCE, _num(cls.YOUR_EXPERIENCE, "0")),
            "other_skill_years": cls.OTHER_SKILL_YEARS,
            "linkedin": cls.YOUR_LINKEDIN,
            "github": cls.YOUR_GITHUB,
            "portfolio": cls.YOUR_PORTFOLIO,
            "current_ctc": cls.CURRENT_CTC,
            "current_ctc_num": _num(cls.CURRENT_CTC),
            "expected_ctc": cls.EXPECTED_CTC,
            "expected_ctc_num": _num(cls.EXPECTED_CTC),
            "notice_period": notice,
            "notice_days": notice_days,
            "immediate_joiner": immediate,
            "highest_qualification": cls.HIGHEST_QUALIFICATION,
            "current_company": cls.CURRENT_COMPANY,
            "graduation_year": cls.GRADUATION_YEAR,
            "current_location": cls.CURRENT_LOCATION,
            "location": cls.CURRENT_LOCATION,
            # tried only in a location list that has neither your city nor your state (e.g. "Delhi NCR")
            "preferred_locations": cls.profile_setting("PREFERRED_LOCATIONS") or "",
            "location_nearby": [x.strip() for x in str(cls.profile_setting("LOCATION_NEARBY") or "").split(",")
                                if x.strip()],
            "offers_in_hand": cls.OFFERS_IN_HAND,
            "has_pf": cls.HAS_PF,
            "willing_to_relocate": cls.WILLING_TO_RELOCATE,
            # application-form extras (Wellfound & other ATS forms)
            "socials": cls.social_links(),
            "country": cls.candidate_country(),
            "work_authorized_countries": cls.work_authorized_countries(),
            "expected_salary": cls.profile_setting("EXPECTED_SALARY") or cls.EXPECTED_CTC,
            "timezone": cls.profile_setting("YOUR_TIMEZONE")
                        or ("IST (UTC+5:30)" if cls.candidate_country() == "India" else ""),
            "resume_path": cls.RESUME_PATH,        # for a form's resume / CV upload box
            # education & other facts application forms ask (all optional)
            "university": cls.profile_setting("UNIVERSITY") or "",
            "degree": cls.profile_setting("DEGREE") or "",
            "discipline": cls.profile_setting("DISCIPLINE") or "",
            "degree_result": cls.profile_setting("DEGREE_RESULT") or "",
            "class_10_result": cls.profile_setting("CLASS_10_RESULT") or "",
            "class_12_result": cls.profile_setting("CLASS_12_RESULT") or "",
            # diversity questions: answered only when set, else "prefer not to say"
            "gender": cls.profile_setting("GENDER") or "",
            "ethnicity": cls.profile_setting("ETHNICITY") or "",
            "disabled": _yes_no(cls.profile_setting("DISABILITY")),
            "veteran": _yes_no(cls.profile_setting("VETERAN")),
            "nationality": cls.profile_setting("NATIONALITY")
                           or ("Indian" if cls.candidate_country() == "India" else ""),
            "how_heard": cls.profile_setting("HOW_HEARD") or "",
            # postal address (Workday and other career sites ask it; all optional)
            "address_line": cls.profile_setting("ADDRESS_LINE") or "",
            "city": cls.profile_setting("CITY") or str(cls.CURRENT_LOCATION or "").split(",")[0].strip(),
            "state": cls.profile_setting("STATE") or "",
            "postal_code": cls.profile_setting("POSTAL_CODE") or "",
            "willing_to_travel": _yes_no(cls.profile_setting("WILLING_TO_TRAVEL")),
            "saved_answers": cls.saved_answers(),
        }

    @classmethod
    def saved_answers_file(cls) -> str:
        """FORM_ANSWERS_FILE, else profiles/<profile>/form_answers.txt."""
        import os

        from engine.core.config import PROFILES_DIR

        own = (cls.profile_setting("FORM_ANSWERS_FILE") or "").strip()
        return resolve_data_path(own) if own else os.path.join(PROFILES_DIR, cls.PROFILE_NAME, "form_answers.txt")

    @classmethod
    def saved_answers(cls) -> list[tuple[str, str]]:
        """Your own answers to form questions: one 'question words | answer' per line, used before any AI."""
        import os

        path = cls.saved_answers_file()
        if not os.path.isfile(path):
            return []
        out = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "|" not in line:
                    continue
                # " | " separates (so a regex may use | for "or"); a bare "|" works when there are no spaces
                words, answer = (x.strip() for x in (line.split(" | ", 1) if " | " in line else line.split("|", 1)))
                if words and answer:
                    out.append((words, answer.replace("\\n", "\n")))
        return out

    # ── Links & facts for application forms ─────────────────────
    # platform → profile key. All optional; only the ACTIVE profile's own values are used (never root .env).
    SOCIAL_LINK_KEYS = {
        "linkedin": "YOUR_LINKEDIN", "github": "YOUR_GITHUB", "portfolio": "YOUR_PORTFOLIO",
        "gitlab": "YOUR_GITLAB", "twitter": "YOUR_TWITTER", "leetcode": "YOUR_LEETCODE",
        "hackerrank": "YOUR_HACKERRANK", "stackoverflow": "YOUR_STACKOVERFLOW", "kaggle": "YOUR_KAGGLE",
        "blog": "YOUR_BLOG", "dribbble": "YOUR_DRIBBBLE", "behance": "YOUR_BEHANCE", "youtube": "YOUR_YOUTUBE",
        "resume": "YOUR_RESUME_URL",
    }

    @classmethod
    def social_links(cls) -> dict[str, str]:
        """{platform: url} for every link set in the active profile (+ YOUR_OTHER_LINKS="Name=url, Name2=url")."""
        links: dict[str, str] = {}
        for platform, key in cls.SOCIAL_LINK_KEYS.items():
            val = (getattr(cls, key, "") if key in ("YOUR_LINKEDIN", "YOUR_GITHUB", "YOUR_PORTFOLIO") else "") \
                or cls.profile_setting(key)
            if val and val.strip():
                links[platform] = val.strip()
        for pair in cls.profile_setting("YOUR_OTHER_LINKS").split(","):
            name, _, url = pair.partition("=")
            if name.strip() and url.strip():
                links[name.strip().lower()] = url.strip()
        return links

    _INDIA_HINTS = ("india", "delhi", "ncr", "haryana", "mumbai", "bengaluru", "bangalore", "hyderabad", "pune",
                    "chennai", "kolkata", "noida", "gurgaon", "gurugram", "ahmedabad", "jaipur", "chandigarh")

    @classmethod
    def candidate_country(cls) -> str:
        """YOUR_COUNTRY, else inferred (an Indian city/state in the location, or a +91 mobile number)."""
        explicit = cls.profile_setting("YOUR_COUNTRY")
        if explicit:
            return explicit.strip()
        where = f"{cls.CURRENT_LOCATION} {cls.YOUR_LOCATION}".lower()
        if any(h in where for h in cls._INDIA_HINTS) or cls.YOUR_MOBILE.replace(" ", "").startswith("+91"):
            return "India"
        return ""

    @classmethod
    def work_authorized_countries(cls) -> list[str]:
        """WORK_AUTHORIZED_COUNTRIES="India, UAE", else just the candidate's own country."""
        raw = cls.profile_setting("WORK_AUTHORIZED_COUNTRIES")
        if raw:
            return [c.strip() for c in raw.split(",") if c.strip()]
        return [cls.candidate_country()] if cls.candidate_country() else []

    @classmethod
    def missing_screening_fields(cls) -> list[str]:
        """Screening facts that must be set before auto-applying on job portals."""
        required = {
            "YOUR_NAME": cls.YOUR_NAME if cls.YOUR_NAME != "Candidate" else "",
            "YOUR_MOBILE": cls.YOUR_MOBILE,
            "SMTP_EMAIL": cls.SMTP_EMAIL,
            "CURRENT_CTC": cls.CURRENT_CTC,
            "EXPECTED_CTC": cls.EXPECTED_CTC,
            "NOTICE_PERIOD": cls.NOTICE_PERIOD,
            "HIGHEST_QUALIFICATION": cls.HIGHEST_QUALIFICATION,
            "CURRENT_LOCATION": cls.CURRENT_LOCATION,
        }
        return [k for k, v in required.items() if not str(v or "").strip()]

    @classmethod
    def active_notice_period(cls) -> str:
        """Availability text (e.g. 'Immediate joiner') — only used when --kubernetes is passed."""
        return cls.YOUR_NOTICE_PERIOD if cls.KUBERNETES_MODE else ""
