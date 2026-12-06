"""Company Intel extractors & filters — pure, offline tests with sample HTML/JSON."""

from engine.research import extractors as ex
from engine.research.enrichers import relevant_jobs
from engine.research.sources import domain_companies, normalize_domain

HOME = """
<html><head>
<script type="application/ld+json">
{"@context":"https://schema.org","@type":"Organization","name":"Acme Cloud","foundingDate":"2021",
 "email":"mailto:hello@acme.dev",
 "sameAs":["https://www.linkedin.com/company/acme-cloud","https://twitter.com/acmecloud"],
 "founder":[{"@type":"Person","name":"Priya Sharma","sameAs":"https://www.linkedin.com/in/priya-sharma-123"}]}
</script></head><body>
<a href="/about">About us</a> <a href="/team">Our Team</a> <a href="https://acme.dev/careers">Careers</a>
<a href="https://blog.other.com/careers">External</a> <a href="mailto:careers@acme.dev?subject=Hi">Email us</a>
<a href="https://github.com/acme-cloud">GitHub</a> <a href="https://www.instagram.com/acme.cloud/">IG</a>
<a href="https://twitter.com/intent/tweet?text=x">share</a>
<img src="logo@2x.png"> <span>tracking 3f2a9c1d8e7b6a5f4c3d2e1f@sentry.io</span>
<p>Write to jobs [at] acme [dot] dev</p>
<p>We raised a $12M Series A led by Big VC. The round values the company at a valuation of $80 million.</p>
<a href="https://boards.greenhouse.io/acmecloud">Open roles</a>
</body></html>
"""

TEAM = """
<div class="person"><h3>Rahul Verma</h3><p>Co-founder &amp; CTO</p>
  <a href="https://www.linkedin.com/in/rahulverma/">LinkedIn</a> <a href="https://x.com/rahul_v">X</a></div>
<div class="person"><h3>Priya Sharma</h3><p>Co-Founder &amp; CEO</p></div>
<p>Acme was founded in 2021 by Priya Sharma and Rahul Verma.</p>
<h2>Meet The Team</h2>
"""


def test_emails_public_only_and_cleaned():
    emails = ex.extract_emails(HOME)
    assert "careers@acme.dev" in emails
    assert "jobs@acme.dev" in emails                    # [at]/[dot] obfuscation decoded
    assert not any(e.endswith(".png") for e in emails)   # image filenames are not emails
    assert not any("sentry" in e for e in emails)        # tracking addresses dropped


def test_email_classification():
    assert ex.classify_email("careers@acme.dev", "acme.dev") == "role"
    assert ex.classify_email("priya@acme.dev", "acme.dev") == "personal"
    assert ex.classify_email("someone@gmail.com", "acme.dev") == "external"


def test_company_socials():
    s = ex.extract_socials(HOME)
    assert s["linkedin"] == "https://www.linkedin.com/company/acme-cloud"
    assert s["x"] == "https://twitter.com/acmecloud"      # share/intent links ignored
    assert s["github"] == "https://github.com/acme-cloud"
    assert s["instagram"].startswith("https://www.instagram.com/acme.cloud")


def test_jsonld_organization():
    org = ex.extract_jsonld_org(HOME)
    assert org["name"] == "Acme Cloud" and org["founding_date"] == "2021"
    assert org["email"] == "hello@acme.dev"
    assert org["founders"][0]["name"] == "Priya Sharma"


def test_founders_from_team_page_with_links():
    founders = {f["name"]: f for f in ex.extract_founders(TEAM)}
    assert set(founders) == {"Rahul Verma", "Priya Sharma"}
    assert founders["Rahul Verma"]["links"]["linkedin"] == "https://www.linkedin.com/in/rahulverma"
    assert founders["Rahul Verma"]["links"]["x"] == "https://x.com/rahul_v"
    assert founders["Rahul Verma"]["title"] == "Co-founder & CTO"   # not bled into the next person's "CEO"
    assert founders["Priya Sharma"]["title"] == "Co-founder & CEO"


def test_ats_detection():
    assert ex.detect_ats(HOME) == {"greenhouse": "acmecloud"}
    assert ex.detect_ats('<a href="https://jobs.lever.co/acme/123">x</a>') == {"lever": "acme"}
    assert ex.detect_ats('<a href="https://jobs.ashbyhq.com/Acme">x</a>') == {"ashby": "Acme"}


def test_discover_same_site_pages_only():
    pages = ex.discover_pages("https://acme.dev/", HOME)
    assert "https://acme.dev/about" in pages["about"]
    assert "https://acme.dev/team" in pages["team"]
    assert pages["careers"] == ["https://acme.dev/careers"]   # external careers link excluded


def test_funding_and_valuation_mentions():
    f = ex.extract_funding(ex.html_to_text(HOME))
    assert f["rounds"][0]["amount"] == 12_000_000 and f["rounds"][0]["round"] == "Series A"
    assert f["valuation"]["amount"] == 80_000_000


def test_relevant_jobs_filter():
    jobs = [
        {"title": "DevOps Engineer", "min_experience": 2}, {"title": "Senior DevOps Engineer", "min_experience": None},
        {"title": "Backend Engineer", "min_experience": 6}, {"title": "Account Executive", "min_experience": None},
        {"title": "Platform Engineer I", "min_experience": None},
    ]
    kept = [j["title"] for j in relevant_jobs(jobs, ["devops", "backend", "platform"], 3)]
    assert kept == ["DevOps Engineer", "Platform Engineer I"]


def test_domain_normalisation_and_dedupe(tmp_path):
    assert normalize_domain("https://www.Acme.dev/about?x=1") == "acme.dev"
    f = tmp_path / "d.txt"
    f.write_text("acme.dev\n# comment\nhttps://www.acme.dev\nother.io, third.ai\n", encoding="utf-8")
    assert [c["domain"] for c in domain_companies([], str(f))] == ["acme.dev", "other.io", "third.ai"]


# ── Regressions found in the first live run (Stripe / PostHog / Supabase) ──
def test_json_escape_and_placeholder_emails_are_dropped():
    html = 'x "\u003esales@acme.dev" y <p>m.thornton@example.co.uk</p> hey@acme.dev'
    emails = ex.extract_emails(html)
    assert "sales@acme.dev" in emails and not any(e.startswith("u003e") for e in emails)
    assert not any("example" in e for e in emails)
    assert ex.classify_email("hey@acme.dev", "acme.dev") == "role"


def test_cron_jobs_link_is_not_a_careers_page():
    html = '<a href="/modules/cron">Cron jobs</a> <a href="/company/careers">Open roles</a> <a href="/jobs">Jobs</a>'
    careers = ex.discover_pages("https://acme.dev/", html)["careers"]
    assert "https://acme.dev/modules/cron" not in careers
    assert careers == ["https://acme.dev/company/careers", "https://acme.dev/jobs"]


def test_ui_words_are_not_names():
    assert not ex.extract_founders("<p>Linear Read Co-founder story</p>")


def test_demo_funding_numbers_ignored():
    text = "Stripe Atlas raising Funding US$50,000 Funded. Acme raised $2M seed round. Acme raised $2M seed round."
    rounds = ex.extract_funding(text)["rounds"]
    assert [(r["amount"], r["round"]) for r in rounds] == [(2_000_000, "Seed")]


def test_testimonial_pages_do_not_produce_founders():
    from engine.research import research

    testimonials = "".join(f"<p>{n}, Founder of Co{i}</p>" for i, n in enumerate(
        ["Guillermo Rauch", "Mike Krieger", "Solomon Hykes", "Kurt Mackey", "Lee Robinson"]))
    assert len(ex.extract_founders(testimonials)) > research.MAX_SITE_FOUNDERS   # page would be discarded


def test_sales_roles_with_tech_words_are_not_relevant():
    jobs = [{"title": "Account Executive, Amer Platform (Growth Velocity)", "min_experience": None},
            {"title": "Backend / API Engineer, Radar", "min_experience": None},
            {"title": "Cloud Partner Manager", "min_experience": None}]
    kept = [j["title"] for j in relevant_jobs(jobs, ["platform engineer", "backend", "cloud"], 3)]
    assert kept == ["Backend / API Engineer, Radar"]


def test_common_words_are_trimmed_from_names():
    names = {f["name"] for f in ex.extract_founders(
        "<p>Rohan Minocha Software Co-founder</p><p>Agencies New Founder</p><p>François Dubois, CEO</p>")}
    assert names == {"Rohan Minocha", "François Dubois"}


def test_yc_ranking_prefers_relevant_companies():
    from engine.research.sources import yc_companies

    class FakeClient:
        def get_json(self, url, **_):
            return [
                {"name": "Restaurant AI", "website": "https://a.io", "tags": ["B2B"], "regions": ["Remote"], "team_size": 4},
                {"name": "InfraCo", "website": "https://b.io", "tags": ["DevOps", "Kubernetes", "Observability"],
                 "regions": ["Remote"], "team_size": 30},
                {"name": "OneTag", "website": "https://c.io", "tags": ["DevOps"], "regions": ["India"], "team_size": 12},
                {"name": "Elsewhere", "website": "https://d.io", "tags": ["DevOps"], "regions": ["Europe"], "team_size": 9},
            ]

    got = yc_companies(FakeClient(), ["devops", "kubernetes", "observability"], ["Remote", "India"])
    assert [c["name"] for c in got] == ["InfraCo", "OneTag"]   # irrelevant + wrong region dropped, best first
