"""City matching for Company Intel --city (engine/research/places.py).

The gazetteer here is built from a handful of real GeoNames rows (CC BY 4.0, geonames.org) and real India Post
PIN rows, so no test downloads anything.
"""

from __future__ import annotations

import io
import json
import os
import time
import zipfile

import pytest

from engine.research import places
from engine.research.places import (
    Gazetteer,
    Matcher,
    build_gazetteer,
    classify_job,
    company_city,
    ensure_gazetteer,
    find_metro,
    hq_texts,
    load_metros,
    norm,
    prior,
    workplace_mix,
    workplace_of,
)

# geonameid, name, asciiname, alternate names, lat, lon, country, admin1, population
CITIES = [
    (1277333, "Bengaluru", "Bengaluru", "Bangalore,Bengalooru", 12.97194, 77.59369, "IN", "19", 8495492),
    (1262321, "Mysuru", "Mysuru", "Mysore", 12.29791, 76.63925, "IN", "19", 920550),
    (1269934, "Hosur", "Hosur", "", 12.73647, 77.83264, "IN", "25", 116275),
    (1269843, "Hyderabad", "Hyderabad", "", 17.38405, 78.45636, "IN", "40", 6993262),
    (1176734, "Hyderabad", "Hyderabad", "", 25.39689, 68.37718, "PK", "05", 1921275),
    (1273294, "Delhi", "Delhi", "", 28.65195, 77.23149, "IN", "07", 11034555),
    (1261481, "New Delhi", "New Delhi", "", 28.62137, 77.2148, "IN", "07", 317797),
    (1270642, "Gurugram", "Gurugram", "Gurgaon", 28.4601, 77.02635, "IN", "10", 886519),
    (7279746, "Noida", "Noida", "", 28.58, 77.33, "IN", "36", 293908),
    (1275339, "Mumbai", "Mumbai", "Bombay", 19.07283, 72.88261, "IN", "16", 12691836),
    (1254661, "Thāne", "Thane", "", 19.19704, 72.96355, "IN", "16", 1841488),
    (1259229, "Pune", "Pune", "Poona", 18.51957, 73.85535, "IN", "16", 3124458),
    (2950159, "Berlin", "Berlin", "", 52.52437, 13.41053, "DE", "16", 3426354),
    (2852458, "Potsdam", "Potsdam", "", 52.39886, 13.06566, "DE", "11", 184754),
    (2643743, "London", "London", "", 51.50853, -0.12574, "GB", "ENG", 8961989),
    (2653941, "Cambridge", "Cambridge", "", 52.2, 0.11667, "GB", "ENG", 145674),
    (4931972, "Cambridge", "Cambridge", "", 42.3751, -71.10561, "US", "MA", 110402),
    (5391959, "San Francisco", "San Francisco", "SF", 37.77493, -122.41942, "US", "CA", 827526),
    (5368361, "Los Angeles", "Los Angeles", "", 34.05223, -118.24368, "US", "CA", 3820914),
    (5106834, "Albany", "Albany", "", 42.65258, -73.75623, "US", "NY", 97856),
    (5134086, "Rochester", "Rochester", "", 43.15478, -77.61556, "US", "NY", 209802),
    (2643123, "Manchester", "Manchester", "", 53.48095, -2.23743, "GB", "ENG", 568996),
]
ADMIN1 = """IN.19\tKarnataka\tKarnataka\t1267701
IN.25\tTamil Nadu\tTamil Nadu\t1255053
IN.40\tTelangana\tTelangana\t1254788
IN.07\tDelhi\tDelhi\t1273293
IN.10\tHaryana\tHaryana\t1270260
IN.36\tUttar Pradesh\tUttar Pradesh\t1253626
IN.16\tMaharashtra\tMaharashtra\t1264418
PK.05\tSindh\tSindh\t1164807
DE.16\tState of Berlin\tState of Berlin\t2950157
DE.11\tBrandenburg\tBrandenburg\t2945356
GB.ENG\tEngland\tEngland\t6269131
US.MA\tMassachusetts\tMassachusetts\t6254926
US.CA\tCalifornia\tCalifornia\t5332921
US.NY	New York	New York	5128638
"""
# country, PIN, place, state, state code, district, …, lat, lon (India Post via GeoNames)
POSTAL = [
    ("560103", "Bellandur", "Karnataka", "Bengaluru", 13.2257, 77.575),
    ("560060", "Kengeri", "Karnataka", "Bangalore Rural", 13.2257, 77.575),
    ("560064", "Yelahanka", "Karnataka", "Bengaluru", 13.2257, 77.575),
    ("635109", "Hosur East", "Tamil Nadu", "Krishnagiri", 12.6133, 77.9667),
]


def _zip(name: str, text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name, text)
    return buf.getvalue()


def cities_zip() -> bytes:
    rows = []
    for gid, name, ascii_name, alts, lat, lon, cc, a1, pop in CITIES:
        f = [str(gid), name, ascii_name, alts, str(lat), str(lon), "P", "PPL", cc, "", a1, "", "", "", str(pop),
             "", "0", "Asia/Kolkata", "2026-01-01"]
        rows.append("\t".join(f))
    return _zip("cities15000.txt", "\n".join(rows) + "\n")


def postal_zip() -> bytes:
    rows = ["\t".join(["IN", pin, place, state, "19", district, "583", "", "", str(lat), str(lon), "1"])
            for pin, place, state, district, lat, lon in POSTAL]
    return _zip("IN.txt", "\n".join(rows) + "\n")


@pytest.fixture(scope="module")
def gaz(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("geo") / "geonames.sqlite")
    build_gazetteer(path, cities_zip(), ADMIN1, postal_zip())
    return Gazetteer(path)


@pytest.fixture(scope="module")
def blr(gaz):
    return Matcher(find_metro("Bengaluru", gaz), gaz)


# ── basics ──────────────────────────────────────────────────
def test_norm_folds_accents_and_punctuation():
    assert norm("Bengalūru-VTP, India") == "bengaluru vtp india"
    assert norm(None) == ""


@pytest.mark.parametrize("value,mode", [("Remote", "remote"), ("fully_remote", "remote"), ("HYBRID", "hybrid"),
                                        ("on-site", "onsite"), ("In Office", "onsite"), ("", None), ("flexible", None)])
def test_workplace_of(value, mode):
    assert workplace_of(value) == mode


def test_metro_file_is_valid_and_aliases_are_unique():
    raw = json.loads(places.METROS_FILE.read_text(encoding="utf-8"))
    metros = load_metros()
    assert len(metros) == len(raw["metros"]) >= 15
    owner: dict[str, str] = {}
    for key, m in metros.items():
        assert m.curated and m.geonames and m.radius_km > 0 and len(m.country) == 2
        for alias in m.aliases:
            assert owner.setdefault(alias, key) == key, f"{alias!r} is in {owner[alias]} and {key}"


def test_gazetteer_lookups(gaz):
    assert {p.country for p in gaz.candidates("Hyderabad")} == {"IN", "PK"}
    assert gaz.best("Hyderabad").country == "IN"                       # bigger
    assert gaz.best("Hyderabad", "PK").country == "PK"
    assert gaz.best("Bangalore").name == "Bengaluru"                   # alternate name
    assert gaz.best("Berlin", "US", strict=True) is None
    assert gaz.pin("560103")[2] == "Karnataka"
    assert gaz.localities("Kengeri")
    assert {p.name for p in gaz.near(52.52, 13.40, 30, "DE")} == {"Berlin", "Potsdam"}


# ── find_metro ──────────────────────────────────────────────
@pytest.mark.parametrize("query,key", [
    ("Bengaluru", "bengaluru"), ("bangalore", "bengaluru"), ("BLR", "bengaluru"), ("Whitefield", "bengaluru"),
    ("Gurgaon", "delhi-ncr"), ("Noida", "delhi-ncr"), ("New Delhi", "delhi-ncr"), ("Bombay", "mumbai"),
    ("Bengaluru, India", "bengaluru"),
])
def test_find_metro_curated(query, key):
    assert find_metro(query).key == key          # no gazetteer needed for the built-in cities


def test_find_metro_any_city(gaz):
    assert find_metro("Thane", gaz).key == "mumbai"        # a GeoNames suburb of a built-in metro
    cam = find_metro("Cambridge, GB", gaz)
    assert (cam.name, cam.country, cam.geonames, cam.curated) == ("Cambridge", "GB", (2653941,), False)
    assert find_metro("Berlin", gaz).curated and find_metro("Potsdam", gaz).key == "berlin"   # a suburb of a built-in metro
    assert find_metro("Cambridge, US", gaz).country == "US"
    assert find_metro("Cambridge", gaz).country == "GB"    # bigger
    assert find_metro("Atlantis", gaz) is None
    assert find_metro("Atlantis") is None
    assert find_metro("") is None


# ── where is a location string? ─────────────────────────────
@pytest.mark.parametrize("text,where", [
    ("Bengaluru, KA, India", "in"),
    ("Bangalore - WF", "in"),
    ("Hybrid in Bangalore, India", "in"),
    ("India, Bengaluru", "in"),
    ("Bengaluru-VTP, India", "in"),
    ("Bangalore Urban, Karnataka, India", "in"),
    ("Whitefield, Bengaluru", "in"),
    ("Electronic City", "in"),
    ("Koramangala", "in"),
    ("Remote - Bangalore", "in"),
    ("560103", "in"),
    ("Bellandur", "in"),
    ("Kengeri, Karnataka", "in"),
    ("Yelahanka", "in"),
    ("Hosur, Tamil Nadu", "elsewhere"),
    ("Hosur", "elsewhere"),
    ("635109", "elsewhere"),
    ("Mysuru", "elsewhere"),
    ("Mysore, Karnataka", "elsewhere"),
    ("Hyderabad, Pakistan", "elsewhere"),
    ("Hyderabad, Telangana, India", "elsewhere"),
    ("Pune, MH, India", "elsewhere"),
    ("San Francisco, CA", "elsewhere"),
    ("London, UK", "elsewhere"),
    ("Bangalore, Pakistan", "elsewhere"),
    ("Karnataka, India", "state"),
    ("KA, India", "state"),
    ("Maharashtra, India", "elsewhere"),
    ("India", "country"),
    ("Remote", "unknown"),
    ("", "unknown"),
])
def test_where_bengaluru(blr, text, where):
    assert blr.where(text) == where


def test_where_takes_the_best_of_several_locations(blr):
    assert blr.where("San Francisco, CA; Bengaluru, India") == "in"
    assert blr.where("Pune or Bengaluru") == "in"
    assert blr.where("Pune / Karnataka") == "state"


@pytest.mark.parametrize("text,where", [
    ("Gurugram, Haryana, India", "in"), ("Gurgaon", "in"), ("Noida, UP", "in"), ("New Delhi, DL, India", "in"),
    ("Delhi", "in"), ("NCR", "in"), ("HR, India", "state"), ("Pune", "elsewhere"), ("Bengaluru", "elsewhere"),
])
def test_where_delhi_ncr(gaz, text, where):
    assert Matcher(find_metro("Delhi NCR", gaz), gaz).where(text) == where


@pytest.mark.parametrize("text,where", [
    ("Berlin, Germany", "in"), ("Berlin", "in"), ("Potsdam", "in"), ("Berlin, NH, USA", "elsewhere"),
    ("London, UK", "elsewhere"), ("Germany", "country"),
])
def test_where_any_city(gaz, text, where):
    assert Matcher(find_metro("Berlin", gaz), gaz).where(text) == where


def test_without_a_gazetteer_the_built_in_names_still_work():
    m = Matcher(find_metro("Bengaluru"))
    assert m.where("Bangalore, India") == "in"
    assert m.where("560103") == "in"                       # the metro's PIN prefixes
    assert m.where("Karnataka") == "state"
    assert m.where("India") == "country"


# ── jobs ────────────────────────────────────────────────────
@pytest.mark.parametrize("job,label", [
    ({"location": "Bengaluru, India"}, "in_city_onsite"),
    ({"location": "Bengaluru", "workplace": "hybrid"}, "hybrid_in_city"),
    ({"location": "Hybrid - Bangalore"}, "hybrid_in_city"),
    ({"location": "Remote - India"}, "remote_in_country"),
    ({"location": "Remote (APAC)"}, "remote_in_country"),
    ({"location": "India", "workplace": "remote"}, "remote_in_country"),
    ({"location": "", "workplace": "remote", "country": "IN"}, "remote_in_country"),
    ({"location": "Remote - Worldwide"}, "remote_worldwide"),
    ({"location": "Anywhere", "remote": True}, "remote_worldwide"),
    ({"location": "Remote"}, "remote_unclear"),
    ({"location": "Remote - US"}, "elsewhere"),
    ({"location": "India"}, "country_only"),
    ({"location": "Pune, India"}, "elsewhere"),
    ({"location": "New York", "locations": ["New York", "Bengaluru"]}, "in_city_onsite"),
    ({"location": ""}, "unknown"),
])
def test_classify_job(blr, job, label):
    assert classify_job(job, blr) == label


def test_feed_country_only_applies_to_the_first_location(blr):
    job = {"location": "London", "locations": ["London", "Bengaluru"], "country": "GB"}
    assert classify_job(job, blr) == "in_city_onsite"


def test_workplace_mix(blr):
    jobs = [{"location": "Bengaluru"}, {"location": "Bengaluru"}, {"location": "Remote - India"}]
    assert workplace_mix(jobs, blr) == "2 on-site in Bengaluru, 1 remote, open to India"
    assert workplace_mix([{"workplace": "remote"}, {"remote": True}, {"workplace": "hybrid"}]) == "2 remote, 1 hybrid"


# ── companies ───────────────────────────────────────────────
def test_hq_texts_reads_every_source():
    company = {"yc": {"locations": "Bengaluru, KA, India; San Francisco, CA, USA"},
               "board_info": {"vc_locations": ["Mumbai, Maharashtra, India"], "wikidata_hq": "Pune, India"},
               "wikidata_hq": "Pune, India", "location": "Koramangala, Bengaluru"}
    assert hq_texts(company) == [("yc", "Bengaluru, KA, India"), ("yc", "San Francisco, CA, USA"),
                                 ("vc board", "Mumbai, Maharashtra, India"), ("wikidata", "Pune, India"),
                                 ("website", "Koramangala, Bengaluru")]


@pytest.mark.parametrize("company,expected", [
    ({"yc": {"locations": ["Bengaluru, KA, India"]}}, "in"),
    ({"board_info": {"vc_locations": ["Karnataka, India"]}}, "state"),
    ({"board_info": {"vc_locations": ["Mumbai, Maharashtra, India"]}}, "elsewhere"),
    ({"board_info": {"vc_locations": ["India"]}}, "unknown"),
    ({"listed_jobs": [{"location": "Bangalore"}]}, "in"),
    ({}, "unknown"),
])
def test_prior(blr, company, expected):
    assert prior(company, blr) == expected


def test_company_city_based_there(blr):
    p = {"yc": {"locations": "Bengaluru, KA, India"}, "jobs": [{"location": "Remote"}], "relevant_jobs": []}
    out = company_city(p, blr)
    assert out["match"] == "yes" and out["hq_sources"] == ["yc"] and out["hq"] == "Bengaluru, KA, India"
    assert out["evidence"] == "based in Bengaluru (yc)"
    assert company_city(p, blr, mode="hq")["match"] == "yes"
    assert company_city(p, blr, mode="jobs")["match"] == "no"


def test_company_city_hiring_there(blr):
    roles = [{"location": "Bengaluru, India", "title": "SRE"}, {"location": "Remote - India", "title": "DevOps"}]
    p = {"wikidata_hq": "San Francisco, CA", "jobs": [*roles, {"location": "New York"}], "relevant_jobs": roles}
    out = company_city(p, blr)
    assert out["match"] == "yes" and out["roles_in_city"] == 1
    assert out["evidence"] == "1 open role in Bengaluru; 1 of your roles open to you there"
    assert company_city(p, blr, mode="hq")["match"] == "no"
    assert company_city(p, blr, mode="jobs")["match"] == "yes"
    remote_only = {"jobs": roles[1:], "relevant_jobs": roles[1:]}
    assert company_city(remote_only, blr, mode="jobs")["match"] == "no"
    assert company_city(remote_only, blr, mode="jobs", include_remote=True)["match"] == "yes"


def test_company_city_state_only_is_likely(blr):
    out = company_city({"board_info": {"vc_locations": ["KA, India"]}}, blr)
    assert out["match"] == "likely" and out["evidence"] == "based in the state only (vc board)"
    assert company_city({"location": "Pune, India"}, blr)["match"] == "no"


# ── download / refresh ──────────────────────────────────────
def _fake_download(calls):
    def get(url):
        calls.append(url)
        if url == places.GEONAMES_CITIES_URL:
            return cities_zip()
        if url == places.GEONAMES_ADMIN1_URL:
            return ADMIN1.encode()
        return postal_zip()
    return get


def test_ensure_gazetteer_downloads_once_and_refreshes_monthly(tmp_path):
    path = str(tmp_path / "geo.sqlite")
    calls: list[str] = []
    g = ensure_gazetteer(path, download=_fake_download(calls))
    assert g is not None and g.best("Bangalore").name == "Bengaluru" and g.pin("560103")
    assert len(calls) == 3
    ensure_gazetteer(path, download=_fake_download(calls))
    assert len(calls) == 3                                  # still fresh: nothing downloaded
    old = time.time() - places.GAZETTEER_MAX_AGE - 60
    os.utime(path, (old, old))
    ensure_gazetteer(path, download=_fake_download(calls))
    assert len(calls) == 6


def test_failed_refresh_keeps_last_copy(tmp_path):
    path = str(tmp_path / "geo.sqlite")
    ensure_gazetteer(path, download=_fake_download([]))
    old = time.time() - places.GAZETTEER_MAX_AGE - 60
    os.utime(path, (old, old))
    g = ensure_gazetteer(path, download=lambda url: None)
    assert g is not None and g.best("Berlin").country == "DE"


def test_no_copy_and_no_network_means_no_gazetteer(tmp_path):
    def offline(url):
        raise OSError("offline")
    assert ensure_gazetteer(str(tmp_path / "geo.sqlite"), download=offline) is None
    assert ensure_gazetteer(str(tmp_path / "geo2.sqlite"), download=lambda url: b"<html>not a zip</html>") is None


# ── built-in metros outside India ───────────────────────────
@pytest.mark.parametrize("metro,text,where", [
    ("New York", "New York, NY", "in"), ("New York", "Brooklyn", "in"), ("New York", "NYC, United States", "in"),
    ("New York", "Rochester, New York", "elsewhere"), ("New York", "Albany, NY", "elsewhere"),
    ("San Francisco", "Palo Alto, CA", "in"), ("San Francisco", "Bay Area", "in"), ("San Francisco", "San Jose, Costa Rica", "elsewhere"),
    ("San Francisco", "Los Angeles, CA", "elsewhere"), ("San Francisco", "California, USA", "state"),
    ("Boston", "Cambridge, MA", "in"), ("Boston", "Cambridge, UK", "elsewhere"),
    ("London", "London, UK", "in"), ("London", "Shoreditch", "in"), ("London", "Manchester, UK", "elsewhere"),
    ("Berlin", "Berlin, Germany", "in"), ("Berlin", "Berlin, NH, USA", "elsewhere"),
    ("Singapore", "Singapore", "in"),
])
def test_where_other_countries(gaz, metro, text, where):
    assert Matcher(find_metro(metro, gaz), gaz).where(text) == where


def test_every_curated_metro_can_be_found_by_its_name():
    for key, m in load_metros().items():
        assert find_metro(m.name).key == key, key
