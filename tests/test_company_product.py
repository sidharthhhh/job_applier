"""Company Intel: company & product information (offline — sample HTML, fake AI)."""

import json

from engine.research import extractors as ex
from engine.research.summarize import ai_summary, build_material

PRODUCT_PAGE = """
<html><head>
<title>Acme Cloud | Preview environments for every pull request</title>
<meta name="description" content="Acme spins up full-stack preview environments on Kubernetes for every PR.">
<meta property="og:site_name" content="Acme Cloud">
<meta name="keywords" content="preview environments, kubernetes, devops">
<script type="application/ld+json">
{"@context":"https://schema.org","@type":"SoftwareApplication","name":"Acme Previews",
 "applicationCategory":"DeveloperApplication","description":"Ephemeral environments per pull request",
 "offers":{"@type":"Offer","price":"29","priceCurrency":"USD"}}
</script></head><body>
<h2>Features</h2>
<h2>Ephemeral environments for every PR</h2>
<h3>Works with GitHub Actions &amp; GitLab CI</h3>
<h3>SOC 2 Type II</h3>
<h3>2024</h3>
<h2>Frequently Asked Questions</h2>
</body></html>
"""


def test_meta_tagline_and_description():
    m = ex.extract_meta(PRODUCT_PAGE)
    assert m["site_name"] == "Acme Cloud"
    assert m["tagline"].startswith("Acme Cloud | Preview environments")
    assert "Kubernetes" in m["description"]
    assert m["keywords"] == ["preview environments", "kubernetes", "devops"]


def test_structured_products():
    [p] = ex.extract_jsonld_products(PRODUCT_PAGE)
    assert p["name"] == "Acme Previews" and p["category"] == "DeveloperApplication"
    assert p["price"] == "USD 29" and p["source"] == "schema.org"


def test_feature_headings_skip_generic_and_numbers():
    assert ex.extract_features(PRODUCT_PAGE) == [
        "Ephemeral environments for every PR", "Works with GitHub Actions & GitLab CI", "SOC 2 Type II"]


def test_pricing_signals():
    p = ex.extract_pricing("Start for free. Team plan $20/user per month... Pro plan $49/month. "
                           "Enterprise: contact sales. Self-hosted open-source edition. 14-day trial.")
    assert p["free_tier"] and p["free_trial"] and p["open_source"] and p["contact_sales"]
    assert "Pro" in p["plans"] and "Team" in p["plans"]
    assert "$49/month" in p["price_points"]
    assert p["model"] == ["freemium", "open source", "subscription", "enterprise sales"]


def test_page_discovery_finds_product_pricing_docs():
    html = ('<a href="/product">Product</a><a href="/pricing">Pricing</a>'
            '<a href="https://acme.dev/docs/intro">Docs</a><a href="/customers">Customers</a>')
    pages = ex.discover_pages("https://acme.dev/", html)
    assert pages["product"] == ["https://acme.dev/product"]
    assert pages["pricing"] == ["https://acme.dev/pricing"]
    assert pages["docs"] == ["https://acme.dev/docs/intro"]
    assert pages["customers"] == ["https://acme.dev/customers"]


PROFILE = {
    "name": "Acme Cloud", "domain": "acme.dev",
    "company": {"tagline": "Preview environments for every PR", "meta_description": "Ephemeral envs on Kubernetes"},
    "yc": {"one_liner": "Preview environments", "description": "Acme gives every pull request its own environment."},
    "product": {"products": [{"name": "Acme Previews", "description": "Ephemeral environments"}],
                "features": ["Works with GitHub Actions"]},
    "github": {"top_repos": [{"name": "acme-cli", "stars": 1200, "language": "Go", "description": "CLI"}]},
}
PAGES = {"product": "Acme runs on Kubernetes and Terraform. " * 20, "pricing": "Free tier. Pro $49/month."}


def test_material_is_labelled_and_bounded():
    m = build_material(PROFILE, PAGES, limit=1500)
    for label in ("[Homepage]", "[YC profile]", "[Product] Acme Previews", "[Open-source repo] acme-cli", "[Product page]"):
        assert label in m
    assert len(m) <= 1500


def test_ai_summary_parses_and_cleans_model_output():
    reply = "```json\n" + json.dumps({
        "one_liner": "Preview environments for every pull request",
        "overview": "Acme builds ephemeral Kubernetes environments.",
        "products": [{"name": "Acme Previews", "description": "Per-PR envs", "key_features": ["GitHub Actions", "", "SOC 2"]},
                     {"description": "no name → dropped"}],
        "target_customers": "Platform teams", "use_cases": ["QA", "demos"], "business_model": "B2B SaaS",
        "pricing_model": "freemium", "industries": ["DevTools"], "tech_keywords": ["Kubernetes", "Terraform"],
        "candidate_fit": "A DevOps engineer could own the Kubernetes platform.",
        "unexpected_key": "ignored",
    }) + "\n```"
    seen = {}

    def fake_generate(prompt, max_tokens, temperature):
        seen["prompt"] = prompt
        return reply

    s = ai_summary(PROFILE, PAGES, "DevOps Engineer", "Kubernetes, Terraform", generate=fake_generate)
    assert s["one_liner"].startswith("Preview environments")
    assert [p["name"] for p in s["products"]] == ["Acme Previews"]
    assert s["products"][0]["key_features"] == ["GitHub Actions", "SOC 2"]
    assert "unexpected_key" not in s
    assert "DevOps Engineer" in seen["prompt"] and "ONLY the source material" in seen["prompt"]


def test_ai_summary_handles_bad_or_missing_output():
    assert ai_summary(PROFILE, PAGES, "x", "y", generate=lambda *a, **k: None) is None
    assert ai_summary(PROFILE, PAGES, "x", "y", generate=lambda *a, **k: "Sorry, I can't help.") is None
    thin = {"name": "X", "domain": "x.io"}
    assert ai_summary(thin, {}, "x", "y", generate=lambda *a, **k: "{}") is None   # too little material
