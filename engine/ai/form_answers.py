"""
engine/ai/form_answers.py
Answer job-application form questions (Wellfound and other ATS forms) from the ACTIVE candidate profile.

  1. Rules    — contact details, social links (from the profile), salary, notice period, experience,
                work authorization / sponsorship, relocation, consent, school / degree marks, and EEO
                (your GENDER / ETHNICITY / DISABILITY / VETERAN settings, else "prefer not to say").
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
from datetime import date, timedelta

from engine.ai.guardrails import UNTRUSTED_NOTE, fence, neutralize, output_problems

OPTION_KINDS = {"radio", "select"}
TEXT_KINDS = {"text", "textarea", "number", "email", "tel", "url"}
PROMPT_OPTION_LIMIT = 60          # a longer list (countries, cities) is narrowed before it goes to the AI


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
    if re.search(r"immediate|asap|right away|\bnow\b|(?<![\d.])0 days?", t):   # not the "0 days" in "30 days"
        return 0.0
    n = _num(t)
    if n is None:
        return None
    return n * (30 if "month" in t else 7 if "week" in t else 1)


def sponsorship_answer(text: str, authorized: bool) -> bool:
    """Yes/No for a sponsorship question. "Do you need sponsorship?" → not authorized; "authorized to work …
    WITHOUT sponsorship?" asks the opposite. Whichever the question asks first wins, so a hint after it
    ("answer No if you can work without sponsorship") never flips the answer."""
    need = re.search(r"(?:requir\w*|need\w*)\s+(?:[\w/-]+\s+){0,4}?sponsor|sponsor\w*\s+(?:is\s+|be\s+)?required", text)
    without = re.search(r"without\s+(?:[\w/-]+\s+){0,4}?sponsor", text)
    if without and (not need or without.start() <= need.start()):
        return authorized
    return not authorized


# ── 1. Rules ────────────────────────────────────────────────
EEO_RE = (r"\bgender\b|\bsex\b|\bethnicit|\brace\b|\bracial\b|\bveteran status\b|protected veteran|\bdisabilit"
          r"|sexual orientation|\bpronouns?\b|\bhispanic\b|\blatino\b")
_NO_ANSWER = r"prefer|wish|want|decline|disclose|rather not|\banswer\b"


def _whole(value: str) -> str:
    """A pattern for `value` as whole words: 'male' must not match 'female', 'asian' not 'caucasian'."""
    return r"(?<![a-z])" + r"\s+".join(re.escape(w) for w in _norm(value).split()) + r"(?![a-z])"


def _pick(options: list[str], pattern: str) -> str | None:
    """The first option matching `pattern` that isn't a "prefer not to answer" one."""
    return next((o for o in options if re.search(pattern, _norm(o)) and not re.search(_NO_ANSWER, _norm(o))), None)


def eeo_answer(q: dict, text: str, p: dict) -> tuple[object, str] | None:
    """Your own answer to a diversity question, from GENDER / ETHNICITY / DISABILITY / VETERAN, or None
    ("prefer not to say" is used then). Sexual orientation and pronouns are never answered."""
    kind, options = q["kind"], q.get("options") or []
    if re.search(r"sexual orientation|\bpronouns?\b|transgender|\blgbt", text):
        return None
    gender, ethnicity = _norm(p.get("gender")), _norm(p.get("ethnicity"))
    disabled, veteran = p.get("disabled"), p.get("veteran")
    if re.search(r"\bgender\b|\bsex\b", text) and gender:
        if kind in OPTION_KINDS:
            word = {"male": "male|man", "female": "female|woman"}.get(gender, re.escape(gender))
            opt = _pick(options, rf"(?<![a-z])(?:{word})(?![a-z])")
            return (opt, "rule") if opt else None
        return (p["gender"], "rule") if kind in TEXT_KINDS else None
    if re.search(r"\bhispanic\b|\blatin[oax]", text) and ethnicity and not re.search(r"ethnicit|\brace\b|racial", text):
        latin = bool(re.search(r"hispanic|latin", ethnicity))
        if kind in OPTION_KINDS:
            opt = yes_option(options) if latin else no_option(options)
            return (opt, "rule") if opt and not re.search(_NO_ANSWER, _norm(opt)) else None
        return ("Yes" if latin else "No", "rule") if kind in TEXT_KINDS else None
    if re.search(r"ethnicit|\brace\b|racial", text) and ethnicity:
        if kind in OPTION_KINDS:
            hits = [o for o in options if re.search(_whole(ethnicity), _norm(o)) and not re.search(_NO_ANSWER, _norm(o))]
            if len(hits) > 1 and _norm(p.get("country")) == "india":     # "East Asian" / "South Asian" → South Asian
                hits = [o for o in hits if re.search(r"south asian|indian", _norm(o))] or hits
            hits.sort(key=lambda o: len(_norm(o)))
            return (hits[0], "rule") if hits else None
        return (p["ethnicity"], "rule") if kind in TEXT_KINDS else None
    if re.search(r"disabilit", text) and disabled is not None:
        has = r"^yes\b|\bi have a disability|\bi am disabled"
        has_not = r"^no\b|do not have|don'?t have|not disabled|no disability|\bnone\b"
        if kind == "checkbox":                 # Workday-style: one box per answer
            if re.search(_NO_ANSWER, text):
                return False, "rule"
            return bool(re.search(has if disabled else has_not, text)), "rule"
        if kind in OPTION_KINDS:
            opt = _pick(options, has if disabled else has_not)
            return (opt, "rule") if opt else None
        return ("Yes" if disabled else "No", "rule") if kind in TEXT_KINDS else None
    if re.search(r"veteran", text) and veteran is False:
        not_vet = r"not a (?:protected )?veteran|^no\b|^i am not\b|not (?:a )?(?:protected )?veteran"
        if kind == "checkbox":
            return (bool(re.search(not_vet, text)) and not re.search(_NO_ANSWER, text)), "rule"
        if kind in OPTION_KINDS:
            opt = _pick(options, not_vet)
            return (opt, "rule") if opt else None
        return ("No", "rule") if kind in TEXT_KINDS else None
    return None


# School and degree marks (CLASS_10_RESULT, CLASS_12_RESULT, DEGREE_RESULT)
_SCORE_WORDS = r"percent|%|\bmarks?\b|\bscore\b|\bgrades?\b|\bc?gpa\b|\bresult\b|aggregate|\bdivision\b|\bcpi\b"
_CLASS_12 = (r"\b12 ?th\b|\btwelfth\b|\bxii(?: ?th)?\b|class (?:12|xii)\b|higher secondary|senior secondary|\bhs?sc\b|"
             r"\bintermediate\b|\bpuc\b|pre.?university|\bplus two\b|\+ ?2\b")
_CLASS_10 = (r"\b10 ?th\b|\btenth\b|\bx ?th\b|class (?:10|x)\b|\bssc\b|\bsslc\b|\bmatric|"
             r"(?<!higher )(?<!senior )secondary school")
_DEGREE_SCORE = (r"degree (?:result|grade|class|classification)|university (?:result|grade)|\bc?gpa\b|\bcpi\b|"
                 r"(?:degree|graduation|graduate|undergraduate|\bug\b|bachelor'?s?|b\.? ?tech|\bb\.? ?e\b|college|"
                 r"engineering|university) (?:percentage|score|marks|c?gpa|grades?|aggregate|result)")


def score_answer(q: dict, text: str, p: dict) -> tuple[object, str] | None:
    """10th / 12th / degree marks from the profile, shaped to the box: a number box gets the number, a list the
    range holding it. A percentage box never gets a CGPA number (only a text box, with "CGPA" written)."""
    kind, options = q["kind"], q.get("options") or []
    if not re.search(_SCORE_WORDS, text) or re.search(r"year|passing|board|school name|institut|why|explain", text):
        return None
    hits = []
    if re.search(_CLASS_12, text) and p.get("class_12_result"):
        hits.append(("12th", str(p["class_12_result"])))
    if re.search(_CLASS_10, text) and p.get("class_10_result"):
        hits.append(("10th", str(p["class_10_result"])))
    if not hits and not re.search(_CLASS_12 + "|" + _CLASS_10 + r"|high school|diploma|master|\bpg\b|post.?grad", text) \
            and re.search(_DEGREE_SCORE, text) and p.get("degree_result"):
        hits.append(("degree", str(p["degree_result"])))
    if not hits:
        return None
    if len(hits) > 1:
        return (", ".join(f"{k}: {v}" for k, v in reversed(hits)), "rule") if kind in ("text", "textarea") else None
    value = hits[0][1]
    n = _num(value)
    if re.search(r"percent|%", text) and n is not None and n <= 10 and "%" not in value:
        return (value, "rule") if kind in ("text", "textarea") else None     # a CGPA where a percentage is asked
    if kind == "number":
        return (f"{n:g}", "rule") if n is not None else None
    if kind in OPTION_KINDS:
        opt = next((o for o in options if n is not None and _range_contains(o, n)), None) or closest_option(value, options)
        return (opt, "rule") if opt else None
    if kind in ("text", "textarea"):
        limit = q.get("maxlength") or 0
        return (f"{n:g}" if limit and len(value) > limit and n is not None else value), "rule"
    return None
CONSENT_RE = (r"consent|\bagree\b|terms|privacy|acknowledge|certify|confirm (?:that )?(?:the )?(?:information|details)"
              r"|accurate and complete|i understand")


def rule_answer(q: dict, p: dict, job: dict) -> tuple[object, str] | None:
    kind, options = q["kind"], q.get("options") or []
    text = _norm(q.get("question")) + " " + _norm(q.get("placeholder"))

    # a bot trap labelled for people to skip ("Please leave this field blank"): never filled
    if re.search(r"leave (?:this |it )?(?:field |box |input )?(?:blank|empty)|do not (?:fill|enter|type)|"
                 r"don'?t (?:fill|enter|type) (?:this|anything)|if you are (?:a )?human", text):
        return "", "rule"

    # EEO: only what you set (GENDER, ETHNICITY, DISABILITY, VETERAN), else "prefer not to say"
    if re.search(EEO_RE, text):
        mine = eeo_answer(q, text, p)
        if mine is not None:
            return mine
        if kind in OPTION_KINDS:
            opt = find_option(options, r"prefer not|decline|don'?t (?:wish|want)|do not (?:wish|want)|"
                                       r"not to (?:say|disclose|answer)|rather not")
            return (opt, "rule") if opt else ("", "missing")
        return "", "missing"

    if kind == "checkbox":
        return (True, "rule") if re.search(CONSENT_RE, text) else None

    score = score_answer(q, text, p)
    if score is not None:
        return score

    if kind == "date":
        if re.search(r"start|join|available|availability|notice|earliest", text):
            days = _num(p.get("notice_days")) if p.get("notice_days") not in (None, "") else None
            if p.get("immediate_joiner"):
                days = 0.0
            if days is not None:
                return (date.today() + timedelta(days=int(days))).isoformat(), "rule"
        return "", "missing"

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
        if re.search(r"\b(?:university|college|school|institut(?:e|ion))\b", text) and p.get("university") \
                and not re.search(r"high school|secondary|perform|grade|result|why|describe", text):
            return p["university"], "rule"
        if re.search(r"discipline|field of study|\bmajor\b|speciali[sz]ation", text) and p.get("discipline"):
            return p["discipline"], "rule"
        if re.search(r"nationality|citizenship", text) and p.get("nationality"):
            return p["nationality"], "rule"
        if re.search(r"how did you (?:hear|find|learn|get to know)", text) and p.get("how_heard"):
            return p["how_heard"], "rule"
        if re.search(r"current (?:job |position |role )?title|(?:current|present|most recent) (?:designation|role|position)|"
                     r"current or (?:previous|most recent|last) (?:job )?title|^(?:job )?title\b", text) \
                and not re.search(r"why|about|tell|desired|apply", text) and p.get("role"):
            return str(p.get("current_title") or p["role"]).split("|")[0].strip(), "rule"
        if re.search(r"current (?:or (?:previous|most recent|last) )?(?:company|employer|organi[sz]ation)|"
                     r"present (?:company|employer)|(?:previous|most recent|last) employer|"
                     r"^(?:company|employer)(?: name)?\b", text) and not re.search(r"why|about|tell", text):
            # only your own: no current company set → left for you (a fresher answers it themselves)
            return (p["current_company"], "rule") if p.get("current_company") else ("", "missing")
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
        if re.search(r"postal|\bzip\b|pin ?code|post ?code", text) and p.get("postal_code"):
            return p["postal_code"], "rule"
        if re.search(r"address line ?1|street address|^address\b|home address|residential address", text) \
                and not re.search(r"e-?mail|ip address|web", text) and p.get("address_line"):
            return p["address_line"], "rule"
        if re.search(r"^(?:city|town)\b", text) and p.get("city"):
            return p["city"], "rule"
        if re.search(r"^(?:state|province|region)\b", text) and p.get("state"):
            return p["state"], "rule"
        if re.search(r"^(?:home ?town|native (?:place|city|town)|place of origin)\b", text) and p.get("city"):
            return p["city"], "rule"
        if re.search(r"^preferred (?:job |work )?locations?\b|location preference", text):
            preferred = str(p.get("preferred_locations") or "")
            if not preferred and p.get("willing_to_relocate") and job.get("location"):
                preferred = str(job["location"])          # open to relocating: the job's own place
            return (preferred or p.get("current_location") or ""), "rule"
        if re.search(r"where (?:are|do) you (?:currently |presently |now )?(?:based|located|live|living|reside)|"
                     r"current (?:city|location|residence)|^(?:your )?location\b|^city", text):
            return p.get("current_location") or "", "rule"
        if re.search(r"highest (?:degree|qualification|education)|education", text) and p.get("highest_qualification"):
            return p["highest_qualification"], "rule"
        if re.search(r"how did you (?:hear|find)|where did you (?:hear|find)|referral source", text):
            return job.get("source") or "Wellfound", "rule"
        return None

    if kind in OPTION_KINDS and options:
        if re.search(r"how did you (?:hear|find|learn|get to know)|where did you (?:hear|find)|source", text):
            opt = (closest_option(p.get("how_heard") or "", options)
                   or find_option(options, r"wellfound|angel ?list|job board|online|website|other"))
            if opt:
                return opt, "rule"
        if re.search(r"^(?:state|province|region)\b", text) and p.get("state"):
            opt = closest_option(p["state"], options)
            if opt:
                return opt, "rule"
        if re.search(r"phone (?:device )?type|type of (?:phone|number)|device type", text):
            opt = find_option(options, r"\bmobile\b|\bcell")
            if opt:
                return opt, "rule"
        if re.search(r"nationality|citizenship", text) and p.get("nationality"):
            opt = closest_option(p["nationality"], options)
            if opt:
                return opt, "rule"
        if re.search(r"\bcountry\b", text) and not re.search(r"code|dial|authori|sponsor|visa|relocat|outside|other than",
                                                              text) and p.get("country"):
            opt = closest_option(p["country"], options)
            if opt:
                return opt, "rule"
        if re.search(CONSENT_RE, text) or re.search(r"privacy (?:notice|policy)|have read", text):
            opt = find_option(options, r"^(?:i )?(?:acknowledge|confirm|agree|accept|consent|i have read|yes)\b")
            if opt:
                return opt, "rule"
        if re.search(r"^degree\b|degree (?:type|level)|highest (?:degree|qualification|level of education)", text) \
                and (p.get("degree") or p.get("highest_qualification")):
            opt = closest_option(p.get("degree") or "", options) or closest_option(p.get("highest_qualification") or "", options)
            if opt:
                return opt, "rule"
        if re.search(r"discipline|field of study|\bmajor\b|speciali[sz]ation", text) and p.get("discipline"):
            opt = closest_option(p["discipline"], options)
            if opt:
                return opt, "rule"
        if re.search(r"\btravel|meet in person|in[- ]person (?:meet|event|gathering)", text) and is_yes_no(options) \
                and p.get("willing_to_travel") is not None:
            return (yes_option(options) if p["willing_to_travel"] else no_option(options)), "rule"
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
                return yn(sponsorship_answer(text, authorized_in(country, p)))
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


def prompt_options(options: list[str], p: dict, limit: int = PROMPT_OPTION_LIMIT) -> list[str]:
    """A long option list (countries, cities, nationalities) cut to `limit`: the options naming the candidate's
    country or places, or "other" / "prefer not", then the first ones, in the list's own order."""
    if len(options) <= limit:
        return options
    places = [p.get("country"), *re.split(r"[,()]", str(p.get("current_location") or "")), *(p.get("location_nearby") or [])]
    facts = [_norm(f) for f in places if f and len(_norm(f)) >= 3] + ["other", "prefer not", "not listed", "none"]
    keep = [o for o in options if any(f in _norm(o) for f in facts)][:limit]
    chosen = set(keep + [o for o in options if o not in keep][: limit - len(keep)])
    return [o for o in options if o in chosen]


def build_prompt(questions: list[dict], p: dict, job: dict) -> str:
    lines = []
    for q in questions:
        line = f"- id: {q['qid']} | kind: {q['kind']} | required: {'yes' if q.get('required') else 'no'}\n" \
               f"  question: {neutralize(q.get('question') or q.get('placeholder') or '(no label)', 300)}"
        if q.get("options"):
            shown = prompt_options(q["options"], p)
            line += "\n  options: " + json.dumps([neutralize(o, 120) for o in shown], ensure_ascii=False)
            if len(shown) < len(q["options"]):
                line += f" (the {len(shown)} most likely of {len(q['options'])})"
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


# answers that say nothing: with strict answers (p["strict_answers"], --ats-apply) they count as unanswered, so the
# form waits for you instead of sending them
_VAGUE = re.compile(r"^(?:n/?a|na|none|nil|unknown|tbd|no comment|i don'?t know|not (?:specified|applicable|available|"
                    r"sure|known|provided|mentioned|disclosed)|to be (?:discussed|decided|confirmed)|"
                    r"(?:i(?:'d| would)? be |i am |i'm )?(?:happy|glad|open) to (?:discuss|share|provide|talk)\b.*|"
                    r"open to discussion\b.*|prefer not to (?:say|answer|disclose))[.!]?$", re.I)


def is_vague(value) -> bool:
    return isinstance(value, str) and bool(_VAGUE.match(value.strip()))


def strict_fallback(q: dict, p: dict, job: dict):
    """No usable answer, strict: the honest pitch only for a cover-letter / "why us" box; otherwise left for you
    (required) or left empty (optional)."""
    kind = q["kind"]
    if kind == "textarea" and re.search(NOTE_RE, _norm(q.get("question"))):
        return generic_pitch(p, job), "fallback"
    if kind in TEXT_KINDS or kind == "date":
        return "", "missing" if q.get("required") else "left blank"
    return fallback_answer(q, p, job)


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

# where a fact the form asked for comes from, so a blank answer can say which setting to fill in
SETTING_HINTS = [                     # facts first; links come from the profile's link settings (below)
    (r"current (?:ctc|salary|compensation|pay)", "CURRENT_CTC"),
    (r"salary|compensation|\bctc\b|\bpay\b|rate expectation", "EXPECTED_SALARY"),
    (r"\be-?mail\b", "SMTP_EMAIL"),
    (r"phone|mobile|contact number|whatsapp", "YOUR_MOBILE"),
    (r"notice|start date|when can you (?:start|join)|joining", "NOTICE_PERIOD"),
    (r"where (?:are|do) you (?:currently |presently |now )?(?:based|located|live)|current (?:city|location)|^location|^city",
     "CURRENT_LOCATION"),
    (_CLASS_12, "CLASS_12_RESULT"),
    (_CLASS_10, "CLASS_10_RESULT"),
    (r"c?gpa|degree (?:result|grade|percentage|marks)", "DEGREE_RESULT"),
    (r"education|degree|qualification", "HIGHEST_QUALIFICATION"),
    (r"time ?zone", "YOUR_TIMEZONE"),
]


def _link_setting(platform: str) -> str:
    try:
        from engine.core.config import Config
        return Config.SOCIAL_LINK_KEYS.get(platform) or f"YOUR_{platform.upper()}"
    except Exception:
        return f"YOUR_{platform.upper()}"


def setting_hint(text: str) -> str:
    """' (set KEY in your profile)' for a blank answer the profile could have given, else ''."""
    t = _norm(text)
    if re.search(EEO_RE, t):
        return ""                         # personal questions are left blank on purpose
    key = next((k for pattern, k in SETTING_HINTS if re.search(pattern, t)), "")
    if not key:
        key = next((_link_setting(name) for name, pattern in SOCIAL_PATTERNS if re.search(pattern, t)), "")
    return f" (set {key} in your profile)" if key else " (not in your profile)"


def wants_intro_note(q: dict, p: dict) -> bool:
    """A free-text box that the AI intro note answers (cover letter, "why us", note to the hiring team)."""
    text = _norm(q.get("question")) or _norm(q.get("placeholder"))
    return q["kind"] == "textarea" and re.search(NOTE_RE, text) is not None and not social_answer(text, p)


# AI answers to option questions are remembered for the rest of the run (many companies ask the same
# "work authorization" / "how did you hear" / "years with X" questions), unless the question is about this job.
REMEMBERED_KINDS = {"radio", "select", "checkboxes", "checkbox"}
_ABOUT_THIS_JOB = (r"\b(?:this|the) (?:role|position|job|opening|location|office|company|team)\b|\blisted\b"
                   r"|\babove\b|\bbelow\b|\bmentioned\b|\bstated\b|\badvertised\b|\bour\b")
MEMORY_LIMIT = 2000


def _memory_key(q: dict) -> tuple | None:
    text = _norm(q.get("question")) or _norm(q.get("placeholder"))
    if q["kind"] not in REMEMBERED_KINDS or not text or re.search(_ABOUT_THIS_JOB, text):
        return None
    return q["kind"], text, tuple(_norm(o) for o in q.get("options") or [])


def _words_hit(pattern: str, text: str) -> bool:
    """A saved answer's question words: every word appears in the question ('re:' starts a regex)."""
    if pattern.lower().startswith("re:"):
        try:
            return bool(re.search(pattern[3:].strip(), text, re.I))
        except re.error:
            return False
    words = re.findall(r"[a-z0-9+#/]+", pattern.lower())
    return bool(words) and all(re.search(r"(?<![a-z0-9])" + re.escape(w), text) for w in words)


def closest_option(value: str, options: list[str]) -> str | None:
    """The option that is the given answer: same text, then one starting with it, then one containing it."""
    v = _norm(value)
    if not v:
        return None
    for test in (lambda o: _norm(o) == v, lambda o: _norm(o).startswith(v), lambda o: v in _norm(o),
                 lambda o: _norm(o) in v and len(_norm(o)) > 2):
        hit = next((o for o in options if test(o)), None)
        if hit:
            return hit
    return None


def saved_answer(q: dict, p: dict):
    """Your own answer from form_answers.txt (the first line whose words are all in the question), or None."""
    saved = p.get("saved_answers") or []
    if not saved:
        return None
    text = _norm(q.get("question")) + " " + _norm(q.get("placeholder"))
    for pattern, answer in saved:
        if not _words_hit(pattern, text):
            continue
        if q["kind"] in OPTION_KINDS and q.get("options"):
            opt = closest_option(answer, q["options"])
            if opt:
                return opt
            continue                        # this answer isn't one of the options: try the next line
        if q["kind"] == "checkbox":
            return _norm(answer) in ("yes", "true", "1", "y", "agree", "✔")
        return answer
    return None


def answer_questions(questions: list[dict], p: dict, job: dict, intro_note: str = "", generate=None,
                     memory: dict | None = None):
    """Returns (answers, logs). answers: {qid: {"value", "source"}}.
    memory: a dict kept for the run; AI answers to option questions are reused from it (see REMEMBERED_KINDS).
    p["strict_answers"]: vague answers ("Not specified", "happy to discuss") count as unanswered (see _VAGUE)."""
    strict = bool(p.get("strict_answers"))
    answers: dict[str, dict] = {}
    pending: list[dict] = []
    for q in questions:
        mine = saved_answer(q, p)
        if mine not in (None, ""):
            answers[q["qid"]] = {"value": mine, "source": "saved"}
            continue
        if intro_note and wants_intro_note(q, p):
            answers[q["qid"]] = {"value": intro_note, "source": "intro note"}
            continue
        ruled = rule_answer(q, p, job)
        if ruled is not None:
            value, source = ruled
            # a rule that knows the question but has no value for it: blank, never guessed by the AI
            answers[q["qid"]] = {"value": value, "source": "missing" if value in (None, "") else source}
        else:
            pending.append(q)

    if pending and memory is not None:
        still = []
        for q in pending:
            key = _memory_key(q)
            value = validate_ai_answer(q, memory[key], p) if key and key in memory else None
            if strict and is_vague(value):
                value = None
            if value not in (None, "", []):
                answers[q["qid"]] = {"value": value, "source": "ai, remembered"}
            else:
                still.append(q)
        pending = still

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
            if strict and is_vague(value):
                value = None
            if value not in (None, "", []):
                answers[q["qid"]] = {"value": value, "source": "ai"}
                key = _memory_key(q)
                if memory is not None and key and len(memory) < MEMORY_LIMIT:
                    memory[key] = value
            else:
                v, src = strict_fallback(q, p, job) if strict else fallback_answer(q, p, job)
                answers[q["qid"]] = {"value": v, "source": src}

    logs = []
    for q in questions:
        a = answers.get(q["qid"], {})
        shown = a.get("value")
        shown = ", ".join(shown) if isinstance(shown, list) else ("✔" if shown is True else str(shown or "—"))
        label = (q.get("question") or q.get("placeholder") or q["kind"]).strip()[:60]
        note = ""
        if a.get("source") == "missing" and (q["kind"] in TEXT_KINDS or q["kind"] == "date"):
            note = setting_hint(f"{q.get('question') or ''} {q.get('placeholder') or ''}")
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
