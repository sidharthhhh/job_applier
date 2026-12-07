"""--city: robots.txt rules, YC / Wikidata / Getro sources, and the city decision in the pipeline."""

from __future__ import annotations

import json

from engine.research import main as ci_main
from engine.research.places import Matcher, find_metro
from engine.research.polite_client import PoliteClient
from engine.research.sources import (
    getro_companies,
    getro_company_urls,
    parse_getro_company,
    wikidata_city_companies,
    yc_in_city,
)


class Resp:
    def __init__(self, status=200, text="", ctype="text/plain"):
        self.status_code, self.text, self.headers = status, text, {"content-type": ctype}
        self.url = "https://x.test/"

    def close(self):
        pass


class FakeSession:
    def __init__(self, routes):
        self.routes, self.hits = routes, []

    def get(self, url, **kw):
        self.hits.append(url)
        r = self.routes.get(url)
        if isinstance(r, Exception):
            raise r
        return r or Resp(404)


def client_with(routes) -> PoliteClient:
    c = PoliteClient("test-agent", 5, 0.0)
    c._local.session = FakeSession(routes)
    return c


# ── robots.txt (RFC 9309) ───────────────────────────────────
def test_robots_missing_means_allowed():
    assert client_with({}).allowed("https://x.test/a")


def test_robots_disallow_and_crawl_delay():
    c = client_with({"https://x.test/robots.txt": Resp(text="User-agent: *\nDisallow: /private\nCrawl-delay: 2\n")})
    assert c.allowed("https://x.test/ok") and not c.allowed("https://x.test/private/x")
    assert c._crawl_delay["x.test"] == 2.0


def test_robots_server_error_unreachable_or_wall_means_stay_away():
    for r in (Resp(500), Resp(403), Resp(429), OSError("down")):
        import requests
        r = requests.ConnectionError("down") if isinstance(r, OSError) else r
        assert not client_with({"https://x.test/robots.txt": r}).allowed("https://x.test/a")


def test_a_refusing_page_blocks_the_whole_host():
    c = client_with({"https://x.test/p": Resp(403, ctype="text/html")})
    assert c.get_page("https://x.test/p") is None
    assert "x.test" in c.blocked and not c.allowed("https://x.test/other")


# ── sources ─────────────────────────────────────────────────
BLR = Matcher(find_metro("Bengaluru"))


def test_yc_in_city_keeps_city_and_state_only():
    cos = [{"yc": {"locations": "Bengaluru, KA, India; San Francisco, CA, USA"}}, {"yc": {"locations": ["KA, India"]}},
           {"yc": {"locations": "Mumbai, MH, India"}}, {"yc": {"locations": ""}}]
    assert yc_in_city(cos, BLR) == cos[:2]


def page(company: dict) -> str:
    data = {"props": {"pageProps": {"company": company}}}
    return f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'


def test_parse_getro_company():
    got = parse_getro_company(page({"name": "Ace", "websiteUrl": "http://ace.co", "activeJobsCount": 2, "stage": "seed",
                                    "locations": [{"name": "Bengaluru, Karnataka, India"}]}))
    assert got["name"] == "Ace" and got["locations"] == ["Bengaluru, Karnataka, India"] and got["open_jobs"] == 2
    assert parse_getro_company("<html>404</html>") is None
    assert parse_getro_company(page({})) is None


SITEMAP = ("<urlset><url><loc>https://b.test</loc></url><url><loc>https://b.test/companies/a-1</loc></url>"
           "<url><loc>https://b.test/companies/a-1/jobs/9</loc></url><url><loc>https://b.test/companies/b</loc></url></urlset>")


class GetroClient:
    blocked: set = set()

    def __init__(self):
        self.pages = {"https://b.test/companies/a-1": page({"name": "A", "websiteUrl": "http://a.io",
                                                              "locations": [{"name": "Bengaluru, India"}]}),
                      "https://b.test/companies/b": page({"name": "B", "websiteUrl": "http://b.io",
                                                          "locations": [{"name": "Pune, India"}]})}
        self.fetched = []

    def allowed(self, url):
        return True

    def get_xml(self, url, **kw):
        return SITEMAP

    def get_page(self, url):
        self.fetched.append(url)
        return (url, self.pages[url]) if url in self.pages else None


class Cache:
    def __init__(self):
        self.d = {}

    def find_one(self, q):
        return self.d.get(q["_id"])

    def replace_one(self, q, doc, upsert=False):
        self.d[q["_id"]] = doc


def test_getro_urls_skip_job_pages():
    assert getro_company_urls(GetroClient(), "b.test") == ["https://b.test/companies/a-1", "https://b.test/companies/b"]


def test_getro_companies_city_filter_budget_and_cache():
    c, cache, stats = GetroClient(), Cache(), {}
    out = getro_companies(c, ["b.test"], cache, 1, BLR, stats)
    assert len(c.fetched) == 1 and stats["pages_read"] == 1 and [x["name"] for x in out] == ["A"]
    out = getro_companies(c, ["b.test"], cache, 5, BLR, stats)         # A comes from the cache, only B is fetched
    assert len(c.fetched) == 2 and [x["name"] for x in out] == ["A"] and out[0]["board_info"]["vc_locations"]
    getro_companies(c, ["b.test"], cache, 5, None)
    assert len(c.fetched) == 2                                         # everything cached now


class WikidataClient:
    def __init__(self):
        self.queries = []

    def get_json(self, url, params=None, **kw):
        self.queries.append(params["query"])
        if "P1566" in params["query"]:
            return {"results": {"bindings": [{"city": {"value": "http://www.wikidata.org/entity/Q1355"}}]}}
        row = lambda n, s: {"co": {"value": "http://www.wikidata.org/entity/Q9"}, "coLabel": {"value": n},  # noqa: E731
                            "site": {"value": s}, "hqLabel": {"value": "Bengaluru"}, "inception": {"value": "2020-01-01T00:00:00Z"}}
        return {"results": {"bindings": [row("Acme", "https://acme.io"), row("Q123", "https://nolabel.io"),
                                         row("Acme again", "https://www.acme.io")]}}


def test_wikidata_city_companies():
    c = WikidataClient()
    out = wikidata_city_companies(c, find_metro("Bengaluru"), [1277333])
    assert [x["name"] for x in out] == ["Acme"]                        # unlabelled and duplicate-domain rows dropped
    assert out[0]["board_info"]["wikidata_hq"] == "Bengaluru, India" and "wd:Q1355" in c.queries[1]
    assert wikidata_city_companies(c, find_metro("Bengaluru"), []) == []


# ── pipeline helpers ────────────────────────────────────────
def test_rank_by_city_drops_elsewhere_unless_jobs_mode(monkeypatch):
    cos = [{"name": "far", "yc": {"locations": "Mumbai, MH, India"}}, {"name": "unk"},
           {"name": "here", "yc": {"locations": "Bengaluru, KA, India"}}]
    assert [c["name"] for c in ci_main.rank_by_city([dict(c) for c in cos], BLR)] == ["here", "unk"]
    monkeypatch.setattr(ci_main.Config, "CITY_MODE", "jobs")
    assert [c["name"] for c in ci_main.rank_by_city([dict(c) for c in cos], BLR)] == ["here", "unk", "far"]


def test_export_columns_for_a_city_run(tmp_path, monkeypatch):
    monkeypatch.setattr(ci_main, "EXPORT_DIR", tmp_path)
    monkeypatch.setattr(ci_main.Config, "CITY_MODE", "any")
    p = {"name": "Here", "domain": "here.io", "yc": {"locations": "Bengaluru, KA, India"}, "emails": [],
         "relevant_jobs": [{"title": "SRE", "url": "u", "location": "Bengaluru"}], "jobs": []}
    far = {"name": "Far", "domain": "far.io", "yc": {"locations": "Mumbai, MH, India"}, "emails": [], "relevant_jobs": [], "jobs": []}
    for x in (p, far):
        x["city_matches"] = {BLR.metro.key: ci_main.decide_city(x, BLR)}
    csv_path, _ = ci_main.export_city([p, far], [], "yc_bengaluru", BLR)
    text = csv_path.read_text(encoding="utf-8-sig")
    assert "Here" in text and "Far" not in text and "city_match" in text and "based in Bengaluru" in text
