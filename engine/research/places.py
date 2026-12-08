"""
engine/research/places.py
Where is a company or a job? City matching for Company Intel --city, for any city worldwide.

A metro is a job market, not a city boundary: Bengaluru includes Whitefield and Electronic City (and is also
written Bangalore, Bengalooru or BLR); Delhi NCR includes Gurugram and Noida. The main Indian metros are curated in
data/metros.json (aliases, tech areas, PIN prefixes, states, radius). Any other city comes from GeoNames' list of
cities over 15,000 people (CC BY 4.0, geonames.org), downloaded once a month into cache/ with India's PIN codes,
and gets a 30 km radius.

A location string is matched in layers: the metro's own names, then a PIN code, then the GeoNames city it names
(distance from the metro centre, in the right state and country). A country named in the text always wins over a
name: "Hyderabad, Pakistan" is not Hyderabad, India.

Each job then gets one label relative to the metro (classify_job): on-site in the city, hybrid in the city, remote and
open to your country, remote worldwide, remote but unclear where, somewhere in your country, elsewhere, or unknown.
"""

from __future__ import annotations

import io
import json
import math
import os
import re
import sqlite3
import threading
import time
import unicodedata
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

GEONAMES_CITIES_URL = "https://download.geonames.org/export/dump/cities15000.zip"
GEONAMES_ADMIN1_URL = "https://download.geonames.org/export/dump/admin1CodesASCII.txt"
GEONAMES_POSTAL_IN_URL = "https://download.geonames.org/export/zip/IN.zip"
GAZETTEER_MAX_AGE = 30 * 86400            # refreshed monthly; a failed refresh keeps last month's copy
MAX_DOWNLOAD = 20_000_000
METROS_FILE = Path(__file__).with_name("data") / "metros.json"
DEFAULT_RADIUS_KM = 30.0

LABELS = {
    "in_city_onsite": "on-site in {city}",
    "hybrid_in_city": "hybrid in {city}",
    "remote_in_country": "remote, open to {country}",
    "remote_worldwide": "remote worldwide",
    "remote_unclear": "remote (unclear where)",
    "country_only": "somewhere in {country}",
    "elsewhere": "elsewhere",
    "unknown": "location unknown",
}
CITY_LABELS = ("in_city_onsite", "hybrid_in_city")


def norm(text) -> str:
    """'Bengalūru-VTP, India' → 'bengaluru vtp india' (accents folded, punctuation to spaces)."""
    t = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


# ── Countries, states, regions ──────────────────────────────
COUNTRIES = {
    "india": "IN", "bharat": "IN", "united states": "US", "united states of america": "US", "usa": "US", "us": "US",
    "america": "US", "united kingdom": "GB", "uk": "GB", "england": "GB", "great britain": "GB", "scotland": "GB",
    "germany": "DE", "canada": "CA", "singapore": "SG", "united arab emirates": "AE", "uae": "AE", "dubai": "AE",
    "netherlands": "NL", "the netherlands": "NL", "france": "FR", "ireland": "IE", "australia": "AU", "pakistan": "PK",
    "japan": "JP", "spain": "ES", "portugal": "PT", "poland": "PL", "israel": "IL", "brazil": "BR", "mexico": "MX",
    "sri lanka": "LK", "bangladesh": "BD", "nepal": "NP", "philippines": "PH", "indonesia": "ID", "vietnam": "VN",
    "south africa": "ZA", "switzerland": "CH", "sweden": "SE", "estonia": "EE", "argentina": "AR", "colombia": "CO",
    "nigeria": "NG", "kenya": "KE", "egypt": "EG", "saudi arabia": "SA", "qatar": "QA", "malaysia": "MY",
    "thailand": "TH", "china": "CN", "hong kong": "HK", "south korea": "KR", "korea": "KR", "new zealand": "NZ",
    "italy": "IT", "austria": "AT", "belgium": "BE", "denmark": "DK", "finland": "FI", "norway": "NO",
    "czech republic": "CZ", "czechia": "CZ", "romania": "RO", "ukraine": "UA", "turkey": "TR", "turkiye": "TR",
    "greece": "GR", "hungary": "HU", "lithuania": "LT", "latvia": "LV", "serbia": "RS", "croatia": "HR",
    "bulgaria": "BG", "chile": "CL", "peru": "PE", "uruguay": "UY", "costa rica": "CR", "taiwan": "TW",
    "ind": "IN", "gbr": "GB", "deu": "DE", "can": "CA", "sgp": "SG", "are": "AE", "aus": "AU", "nld": "NL", "fra": "FR",
}
ISO2 = set(COUNTRIES.values())
COUNTRY_NAMES = {"IN": "India", "US": "the United States", "GB": "the United Kingdom", "AE": "the UAE", "NL": "the Netherlands"}

IN_STATE_CODES = {
    "AN": "Andaman and Nicobar", "AP": "Andhra Pradesh", "AR": "Arunachal Pradesh", "AS": "Assam", "BR": "Bihar",
    "CG": "Chhattisgarh", "CT": "Chhattisgarh", "CH": "Chandigarh", "DL": "Delhi", "GA": "Goa", "GJ": "Gujarat",
    "HP": "Himachal Pradesh", "HR": "Haryana", "JH": "Jharkhand", "JK": "Jammu and Kashmir", "KA": "Karnataka",
    "KL": "Kerala", "LA": "Ladakh", "MH": "Maharashtra", "ML": "Meghalaya", "MN": "Manipur", "MP": "Madhya Pradesh",
    "MZ": "Mizoram", "NL": "Nagaland", "OD": "Odisha", "OR": "Odisha", "PB": "Punjab", "PY": "Puducherry",
    "RJ": "Rajasthan", "SK": "Sikkim", "TN": "Tamil Nadu", "TG": "Telangana", "TS": "Telangana", "TR": "Tripura",
    "UK": "Uttarakhand", "UT": "Uttarakhand", "UP": "Uttar Pradesh", "WB": "West Bengal",
}
IN_STATE_NAMES = {norm(n) for n in IN_STATE_CODES.values()} | {"orissa", "uttaranchal", "pondicherry", "karnatka"}
US_STATES = {"AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID", "IL", "IN", "IA", "KS", "KY",
             "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH",
             "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY"}
US_STATE_NAMES = {
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut", "delaware", "florida", "georgia",
    "hawaii", "idaho", "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana", "maine", "maryland",
    "massachusetts", "michigan", "minnesota", "mississippi", "missouri", "montana", "nebraska", "nevada", "ohio",
    "oklahoma", "oregon", "pennsylvania", "tennessee", "texas", "utah", "vermont", "virginia", "washington", "wisconsin",
    "wyoming", "new york", "new jersey", "new mexico", "new hampshire", "north carolina", "south carolina",
    "north dakota", "south dakota", "rhode island", "west virginia"}

_APAC = {"IN", "SG", "AU", "NZ", "JP", "KR", "CN", "HK", "TW", "PH", "ID", "VN", "TH", "MY", "LK", "BD", "NP", "PK"}
_EUROPE = {"DE", "FR", "NL", "IE", "ES", "PT", "PL", "IT", "AT", "BE", "DK", "FI", "NO", "SE", "CH", "CZ", "RO", "EE",
           "LT", "LV", "GR", "HU", "HR", "BG", "RS", "UA", "GB"}
_AMERICAS = {"US", "CA", "MX", "BR", "AR", "CO", "CL", "PE", "UY", "CR"}


def region_words(country: str) -> set[str]:
    """Region names in job ads that include this country ("Remote - APAC" is open to India)."""
    words: set[str] = set()
    if country in _APAC:
        words |= {"apac", "asia pacific", "apj"} | ({"asia"} if country not in ("AU", "NZ") else set())
    if country in {"IN", "LK", "BD", "NP", "PK"}:
        words.add("south asia")
    if country in _EUROPE:
        words |= {"europe", "emea"} | ({"eu"} if country not in ("GB", "CH", "NO", "RS", "UA") else set())
    if country in _AMERICAS:
        words |= {"americas"} | ({"north america"} if country in ("US", "CA", "MX") else {"latam", "latin america"})
    return words


_ALL_REGIONS = {w for c in _APAC | _EUROPE | _AMERICAS for w in region_words(c)}
_REMOTE = re.compile(r"\b(remote|work from home|wfh|telecommute|telecommuting|distributed)\b")
_HYBRID = re.compile(r"\bhybrid\b")
_ONSITE = re.compile(r"\b(on ?site|in office|office based|wfo)\b")
_WORLDWIDE = re.compile(r"\b(worldwide|world wide|anywhere|global|globally|international)\b")
_FILLER = re.compile(r"\b(remote|hybrid|on ?site|in office|office based|work from home|wfh|fully|only|based|first|"
                     r"friendly|in|from|within|office|offices|hq|headquarters|location|locations|position|role|"
                     r"worldwide|anywhere|global|globally|telecommute|distributed)\b")
_SEGMENTS = re.compile(r"\s*(?:;|\||/|\bor\b|•|·|\n|\s&\s|\sand\s)\s*", re.I)
_PARTS = re.compile(r",|\s[-–]\s|\(|\)|:")


def _country_of(text_norm: str) -> str | None:
    return COUNTRIES.get(text_norm)


def workplace_of(value) -> str | None:
    """A feed's own work-mode value → onsite | hybrid | remote (None when it doesn't say)."""
    v = norm(value).replace(" ", "")
    if v in ("remote", "fullyremote", "fully", "telecommute", "remoteonly"):
        return "remote"
    if v == "hybrid":
        return "hybrid"
    if v in ("onsite", "inoffice", "office", "inperson"):
        return "onsite"
    return None


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(a))


# ── GeoNames gazetteer (SQLite in cache/) ───────────────────
@dataclass(frozen=True)
class Place:
    id: int
    name: str
    country: str
    state: str
    lat: float
    lon: float
    population: int
    exact: bool = True


def gazetteer_file() -> str:
    from engine.core.paths import data_path
    return data_path("cache", "geonames.sqlite")


def _latin(text: str) -> bool:
    return all(ord(ch) < 0x250 or unicodedata.combining(ch) for ch in unicodedata.normalize("NFKD", text))


def build_gazetteer(path: str, cities_zip: bytes, admin1_text: str, postal_zip: bytes | None = None) -> None:
    """GeoNames cities15000 (+ India's PIN codes) → one small SQLite file. Written to a temp file, then swapped in."""
    admin1 = {}
    for line in admin1_text.splitlines():
        f = line.split("\t")
        if len(f) >= 3:
            admin1[f[0]] = f[2]
    places: list[tuple] = []
    names: list[tuple[str, int, int]] = []
    with zipfile.ZipFile(io.BytesIO(cities_zip)) as z:
        member = next(n for n in z.namelist() if n.endswith(".txt"))
        for line in io.TextIOWrapper(z.open(member), encoding="utf-8", errors="replace"):
            f = line.rstrip("\n").split("\t")
            if len(f) < 15 or not f[0].isdigit():
                continue
            gid = int(f[0])
            places.append((gid, f[1], f[8], admin1.get(f"{f[8]}.{f[10]}", ""), float(f[4]), float(f[5]),
                           int(f[14] or 0)))
            keys = {norm(f[1]): 1, norm(f[2]): 1}
            for alt in f[3].split(","):
                k = norm(alt)
                if len(k) >= 3 and k not in keys and _latin(alt):
                    keys[k] = 0
            names.extend((k, gid, exact) for k, exact in keys.items() if k)
    pins: dict[str, list] = {}
    localities: list[tuple] = []          # India's post-office place names (Kengeri, Koramangala…) with coordinates
    if postal_zip:
        with zipfile.ZipFile(io.BytesIO(postal_zip)) as z:
            postal = next((n for n in z.namelist() if n.endswith(".txt") and "readme" not in n.lower()), None)
            for line in io.TextIOWrapper(z.open(postal), encoding="utf-8", errors="replace") if postal else []:
                f = line.rstrip("\n").split("\t")
                if len(f) >= 11 and f[1].isdigit() and f[9] and f[10]:
                    acc = pins.setdefault(f[1], [0.0, 0.0, 0, f[3], f[5]])
                    acc[0] += float(f[9])
                    acc[1] += float(f[10])
                    acc[2] += 1
                    key = re.sub(r"\b(s o|b o|h o|so|bo|ho|g p o|gpo)\b", " ", norm(f[2]))
                    key = re.sub(r"\s+", " ", key).strip()
                    if len(key) >= 4:
                        localities.append((key, float(f[9]), float(f[10]), f[3]))
    tmp = path + ".part"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if os.path.exists(tmp):
        os.remove(tmp)
    conn = sqlite3.connect(tmp)
    try:
        conn.executescript("""
            CREATE TABLE places(id INTEGER PRIMARY KEY, name TEXT, country TEXT, state TEXT, lat REAL, lon REAL,
                                population INTEGER);
            CREATE TABLE names(key TEXT, id INTEGER, exact INTEGER);
            CREATE TABLE pins(pin TEXT PRIMARY KEY, lat REAL, lon REAL, state TEXT, district TEXT);
            CREATE TABLE localities(key TEXT, lat REAL, lon REAL, state TEXT);
            CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);""")
        conn.executemany("INSERT INTO places VALUES (?,?,?,?,?,?,?)", places)
        conn.executemany("INSERT INTO names VALUES (?,?,?)", names)
        conn.executemany("INSERT INTO pins VALUES (?,?,?,?,?)",
                         [(p, a[0] / a[2], a[1] / a[2], a[3], a[4]) for p, a in pins.items()])
        conn.executemany("INSERT INTO localities VALUES (?,?,?,?)", localities)
        conn.execute("CREATE INDEX names_key ON names(key)")
        conn.execute("CREATE INDEX localities_key ON localities(key)")
        conn.execute("INSERT INTO meta VALUES ('built_at', ?)", (str(int(time.time())),))
        conn.commit()
    finally:
        conn.close()
    os.replace(tmp, path)


class Gazetteer:
    """Read-only lookups (thread-safe: one connection behind a lock)."""

    def __init__(self, path: str):
        self._conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, check_same_thread=False)
        self._lock = threading.Lock()
        self._conn.execute("SELECT 1 FROM places LIMIT 1")

    def _rows(self, sql: str, args: tuple) -> list:
        with self._lock:
            return self._conn.execute(sql, args).fetchall()

    def candidates(self, name: str) -> list[Place]:
        rows = self._rows("SELECT p.id, p.name, p.country, p.state, p.lat, p.lon, p.population, MAX(n.exact) "
                          "FROM names n JOIN places p ON p.id = n.id WHERE n.key = ? GROUP BY p.id", (norm(name),))
        return [Place(r[0], r[1], r[2], r[3], r[4], r[5], r[6], bool(r[7])) for r in rows]

    def best(self, name: str, country: str | None = None, prefer: str | None = None, strict: bool = False) -> Place | None:
        """The city a name most likely means: exact names over alternate names, then the hinted country, then size."""
        found = self.candidates(name)
        if country:
            in_country = [p for p in found if p.country == country]
            if in_country or strict:
                found = in_country
        found.sort(key=lambda p: (p.exact, p.country == prefer, p.population), reverse=True)
        return found[0] if found else None

    def pin(self, code: str) -> tuple[float, float, str] | None:
        rows = self._rows("SELECT lat, lon, state FROM pins WHERE pin = ?", (code,))
        return (rows[0][0], rows[0][1], rows[0][2]) if rows else None

    def localities(self, name: str) -> list[tuple[float, float, str]]:
        # Indian post-office places with this name: (lat, lon, state) for each
        return [tuple(r) for r in self._rows("SELECT lat, lon, state FROM localities WHERE key = ?", (norm(name),))]

    def near(self, lat: float, lon: float, km: float, country: str) -> list[Place]:
        d = km / 111.0
        rows = self._rows("SELECT id, name, country, state, lat, lon, population FROM places WHERE country = ? AND "
                          "lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
                          (country, lat - d, lat + d, lon - d / max(0.2, math.cos(math.radians(lat))),
                           lon + d / max(0.2, math.cos(math.radians(lat)))))
        return [Place(*r) for r in rows if _km(lat, lon, r[4], r[5]) <= km]


def _download(url: str) -> bytes | None:
    import requests

    with requests.get(url, timeout=90, stream=True, headers={"User-Agent": "job-applier-company-intel/1.0"}) as r:
        if r.status_code != 200:
            return None
        body = r.raw.read(MAX_DOWNLOAD + 1, decode_content=True)
        return body if len(body) <= MAX_DOWNLOAD else None


def ensure_gazetteer(path: str | None = None, download=None, max_age: float = GAZETTEER_MAX_AGE) -> Gazetteer | None:
    """The GeoNames lookup, downloaded or refreshed when missing or a month old. None when there is no usable copy."""
    path = path or gazetteer_file()
    fresh = os.path.isfile(path) and time.time() - os.path.getmtime(path) < max_age
    if not fresh:
        get = download or _download
        try:
            cities, admin1 = get(GEONAMES_CITIES_URL), get(GEONAMES_ADMIN1_URL)
            postal = get(GEONAMES_POSTAL_IN_URL)
        except Exception:
            cities = admin1 = postal = None
        if cities and admin1 and zipfile.is_zipfile(io.BytesIO(cities)):
            postal_ok = postal if postal and zipfile.is_zipfile(io.BytesIO(postal)) else None
            try:
                build_gazetteer(path, cities, admin1.decode("utf-8", "replace"), postal_ok)
            except (OSError, sqlite3.Error, zipfile.BadZipFile, StopIteration, ValueError):
                pass
    if not os.path.isfile(path):
        return None
    try:
        return Gazetteer(path)
    except sqlite3.Error:
        return None


# ── Metros ──────────────────────────────────────────────────
@dataclass(frozen=True)
class Metro:
    key: str
    name: str
    country: str
    lat: float
    lon: float
    radius_km: float = DEFAULT_RADIUS_KM
    states: tuple[str, ...] = ()          # normalised state names (empty = any state of the country)
    state_codes: tuple[str, ...] = ()
    pins: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    geonames: tuple[int, ...] = ()      # GeoNames ids of the metro's cities (for Wikidata)
    curated: bool = False

    @property
    def country_name(self) -> str:
        return COUNTRY_NAMES.get(self.country) or next((k.title() for k, v in COUNTRIES.items() if v == self.country),
                                                       self.country)


def load_metros(path: str | Path | None = None) -> dict[str, Metro]:
    data = json.loads(Path(path or METROS_FILE).read_text(encoding="utf-8"))
    out = {}
    for key, m in (data.get("metros") or {}).items():
        out[key] = Metro(key=key, name=m["name"], country=m["country"].upper(), lat=float(m["center"][0]),
                         lon=float(m["center"][1]), radius_km=float(m.get("radius_km", DEFAULT_RADIUS_KM)),
                         states=tuple(norm(s) for s in m.get("states", [])),
                         state_codes=tuple(c.upper() for c in m.get("state_codes", [])),
                         pins=tuple(str(p) for p in m.get("pins", [])),
                         aliases=tuple(dict.fromkeys(norm(a) for a in [m["name"], key, *m.get("aliases", [])] if norm(a))),
                         exclude=tuple(norm(a) for a in m.get("not", [])),
                         geonames=tuple(int(g) for g in m.get("geonames", [])), curated=True)
    return out


def find_metro(query: str, gaz: Gazetteer | None = None, metros: dict[str, Metro] | None = None) -> Metro | None:
    """'Bengaluru' / 'Bangalore' / 'Gurgaon' → a curated metro; 'Berlin' or 'Cambridge, US' → a GeoNames city."""
    metros = metros if metros is not None else load_metros()
    head, _, tail = (query or "").partition(",")
    name = norm(head)
    hint = _country_of(norm(tail)) or (tail.strip().upper() if re.fullmatch(r"\s*[A-Za-z]{2}\s*", tail or "") else None)
    if not name:
        return None
    for m in metros.values():
        if (name == norm(m.key) or name in m.aliases) and hint in (None, m.country):
            return m
    place = gaz.best(name, hint, strict=bool(hint)) if gaz else None
    if not place:
        return None
    for m in metros.values():   # a GeoNames suburb of a curated metro ("Thane") → that metro
        if m.country == place.country and _km(m.lat, m.lon, place.lat, place.lon) <= m.radius_km and \
                (not m.states or norm(place.state) in m.states):
            return m
    return Metro(key=norm(place.name).replace(" ", "-"), name=place.name, country=place.country, lat=place.lat,
                 lon=place.lon, aliases=tuple(dict.fromkeys(x for x in (norm(place.name), name) if x)),
                 geonames=(place.id,))


# ── Matching ────────────────────────────────────────────────
@dataclass(frozen=True)
class Spot:
    """One location ('Hybrid in Bangalore, India') relative to the metro."""
    where: str                    # in | state | country | elsewhere | unknown
    country: str | None = None
    workplace: str | None = None  # onsite | hybrid | remote, from words in the text
    worldwide: bool = False
    open_to_country: bool = False  # a region that includes the metro's country ("APAC", "South Asia")


_RANK = {"in": 0, "state": 1, "country": 2, "elsewhere": 3, "unknown": 4}


class Matcher:
    def __init__(self, metro: Metro, gaz: Gazetteer | None = None):
        self.metro, self.gaz = metro, gaz
        self._regions = region_words(metro.country)
        self._cache: dict[tuple[str, str | None], list[Spot]] = {}
        self._lock = threading.Lock()

    def spots(self, text: str | None, country: str | None = None) -> list[Spot]:
        key = (text or "", (country or "").upper() or None)
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        segments = [s for s in _SEGMENTS.split(text or "") if s and s.strip()]
        found = [self._spot(s, key[1]) for s in segments]
        with self._lock:
            self._cache[key] = found
        return found

    def where(self, text: str | None, country: str | None = None) -> str:
        found = self.spots(text, country)
        return min((s.where for s in found), key=_RANK.__getitem__) if found else "unknown"

    def inside(self, lat: float, lon: float, country: str, state: str = "") -> bool:
        m = self.metro
        return (country == m.country and _km(m.lat, m.lon, lat, lon) <= m.radius_km
                and (not m.states or not state or norm(state) in m.states))

    def _spot(self, segment: str, given: str | None) -> Spot:
        m = self.metro
        text = norm(segment)
        wp = "hybrid" if _HYBRID.search(text) else "remote" if _REMOTE.search(text) else "onsite" if _ONSITE.search(text) else None
        worldwide = bool(_WORLDWIDE.search(text))
        open_to = any(f" {r} " in f" {text} " for r in self._regions)
        country, strong = (given, True) if given else (None, False)
        places, states = [], []
        for raw in (p.strip() for p in _PARTS.split(segment)):
            part = re.sub(r"\s+", " ", _FILLER.sub(" ", norm(raw))).strip()
            if re.fullmatch(r"[A-Za-z]{2}", raw):
                code = raw.upper()
                if code in ("US", "UK"):                   # "London, UK" is Britain, not Uttarakhand
                    if not given:
                        country, strong = COUNTRIES[code.lower()], True
                elif code in m.state_codes:
                    states.append(code)
                    country = country or m.country         # "Cambridge, MA" is the US, not Cambridge UK
                elif code in US_STATES and (code in IN_STATE_CODES or code in ISO2):
                    pass                                   # TN, IN, CA, DE…: a US state or another place
                elif code in US_STATES:
                    country, strong = country or "US", strong or country is None
                    states.append(code)
                elif code in ISO2:
                    country = country or code
                elif code in IN_STATE_CODES:
                    states.append(code)
                    country = country or "IN"
                continue
            if not part or part in _ALL_REGIONS:
                continue
            c = _country_of(part)
            if c:
                if not given:
                    country, strong = c, True
                continue
            if part in IN_STATE_NAMES:
                states.append(part)
                country = country or "IN"
                continue
            if part in US_STATE_NAMES:
                country, strong = country or "US", strong or country is None
                states.append(part)
                continue
            places.append(part)
        spot = lambda where, c=None: Spot(where, c or country, wp, worldwide, open_to)  # noqa: E731

        # 1. the metro's own names (unless the text names another country)
        other_country = strong and country and country != m.country
        excluded = any(f" {x} " in f" {text} " for x in m.exclude)
        if not other_country and not excluded and any(f" {a} " in f" {text} " for a in m.aliases):
            return spot("in", m.country)
        # 2. an Indian PIN code
        pin = re.search(r"(?<!\d)(\d{6})(?!\d)", segment)
        if pin and m.country == "IN" and country in (None, "IN"):
            got = self.gaz.pin(pin.group(1)) if self.gaz else None
            if got:
                return spot("in" if self.inside(got[0], got[1], "IN", got[2]) else "elsewhere", "IN")
            if m.pins:
                return spot("in" if pin.group(1).startswith(m.pins) else "elsewhere", "IN")
        # 3. the city it names, from GeoNames
        if self.gaz:
            for name in places:
                place = self.gaz.best(name, country, prefer=m.country, strict=strong)
                if place:
                    return spot("in" if self.inside(place.lat, place.lon, place.country, place.state) else "elsewhere",
                                place.country)
        # 4. an Indian neighbourhood (post-office place names), only when every place of that name agrees
        if self.gaz and m.country == "IN" and country in (None, "IN"):
            wanted = {norm(IN_STATE_CODES.get(s, s)) for s in states}
            for name in places:
                hits = [h for h in self.gaz.localities(name) if not wanted or norm(h[2]) in wanted]
                inside = {self.inside(lat, lon, "IN", st) for lat, lon, st in hits}
                if len(inside) == 1:
                    return spot("in" if inside.pop() else "elsewhere", "IN")
        if country and country != m.country:
            return spot("elsewhere")
        # 5. only a state, or only the country
        if states:
            mine = any(s in m.state_codes or s in m.states for s in states)
            return spot("state" if mine else "elsewhere", country or m.country)
        if country:
            return spot("country")
        return spot("unknown")


# ── Jobs and companies ──────────────────────────────────────
def job_locations(job: dict) -> list[str]:
    locs = [x for x in (job.get("locations") or []) if x]
    return locs or ([job["location"]] if job.get("location") else [])


def classify_job(job: dict, matcher: Matcher) -> str:
    """One label per job, relative to the metro (see LABELS)."""
    home = matcher.metro.country
    # a feed's job-level country (Lever, Workable) describes the primary location only
    locs = job_locations(job)
    spots = [s for i, loc in enumerate(locs) for s in matcher.spots(loc, job.get("country") if i == 0 else None)]
    structured = workplace_of(job.get("workplace"))
    words = {s.workplace for s in spots if s.workplace}
    in_city = any(s.where == "in" for s in spots)
    countries = {s.country for s in spots if s.country}
    if not locs and job.get("country"):         # no place text, only the feed's country code
        countries.add(str(job["country"]).upper())
    remote = structured == "remote" or (structured is None and not in_city and ("remote" in words or job.get("remote") is True))
    if remote:
        if in_city or home in countries or any(s.open_to_country for s in spots):
            return "remote_in_country"
        if any(s.worldwide for s in spots):
            return "remote_worldwide"
        if countries or any(s.where == "elsewhere" for s in spots):
            return "elsewhere"
        return "remote_unclear"
    if in_city:
        return "hybrid_in_city" if structured == "hybrid" or (structured is None and "hybrid" in words) else "in_city_onsite"
    if any(s.where == "elsewhere" for s in spots):
        return "elsewhere"
    if home in countries:
        return "country_only"
    return "elsewhere" if countries else "unknown"


def label_text(label: str, metro: Metro) -> str:
    return LABELS[label].format(city=metro.name, country=metro.country_name)


def hq_texts(company: dict) -> list[tuple[str, str]]:
    """(source, location) pairs saying where a company is based, from every source that knows."""
    out: list[tuple[str, str]] = []
    yc = company.get("yc") or {}
    locs = yc.get("locations")
    for loc in locs if isinstance(locs, list) else str(locs or "").split(";"):
        if str(loc).strip():
            out.append(("yc", str(loc).strip()))
    info = company.get("board_info") or {}
    out += [("vc board", str(x)) for x in info.get("vc_locations") or [] if x]
    if info.get("wikidata_hq"):
        out.append(("wikidata", str(info["wikidata_hq"])))
    if company.get("wikidata_hq"):
        out.append(("wikidata", str(company["wikidata_hq"])))
    if company.get("location"):
        out.append(("website", str(company["location"])))
    return list(dict.fromkeys(out))


def prior(company: dict, matcher: Matcher) -> str:
    """Before research: in | state | unknown | elsewhere, from where the sources say it is based or hiring."""
    places = [matcher.where(t) for _, t in hq_texts(company)]
    places += ["in" for j in company.get("listed_jobs") or [] if classify_job(j, matcher) in CITY_LABELS]
    if not places:
        return "unknown"
    best = min(places, key=_RANK.__getitem__)
    return "unknown" if best in ("country", "unknown") else best


def company_city(profile: dict, matcher: Matcher, mode: str = "any", include_remote: bool = False) -> dict:
    """Does this company belong in a --city run? Returns the decision with the evidence behind it."""
    metro = matcher.metro
    hq = hq_texts(profile)
    hq_in = list(dict.fromkeys(src for src, t in hq if matcher.where(t) == "in"))
    hq_state = [src for src, t in hq if matcher.where(t) == "state"]
    yours = Counter(classify_job(j, matcher) for j in profile.get("relevant_jobs") or [])
    every = Counter(classify_job(j, matcher) for j in profile.get("jobs") or profile.get("listed_jobs") or [])
    in_city = sum(every[x] for x in CITY_LABELS)
    yours_here = sum(yours[x] for x in CITY_LABELS) + (yours["remote_in_country"] if include_remote else 0)
    if mode == "hq":
        yes = bool(hq_in)
    elif mode == "jobs":
        yes = yours_here > 0
    else:
        yes = bool(hq_in) or in_city > 0 or yours_here > 0
    evidence = []
    if hq_in:
        evidence.append(f"based in {metro.name} ({', '.join(hq_in)})")
    elif hq_state:
        evidence.append(f"based in the state only ({', '.join(dict.fromkeys(hq_state))})")
    if in_city:
        evidence.append(f"{in_city} open role{'s' if in_city != 1 else ''} in {metro.name}")
    if yours_here:
        evidence.append(f"{yours_here} of your roles open to you there")
    hq_text = next((t for src, t in hq if matcher.where(t) == "in"), hq[0][1] if hq else "")
    return {"metro": metro.key, "city": metro.name,
            "match": "yes" if yes else ("likely" if hq_state and mode != "jobs" else "no"),
            "hq": hq_text, "hq_sources": hq_in, "roles_in_city": in_city,
            "your_roles": dict(yours), "evidence": "; ".join(evidence)}


def workplace_mix(jobs: list[dict], matcher: Matcher | None = None) -> str:
    """'2 on-site in Bengaluru, 1 remote, open to India' (with a city) or '3 on-site, 1 remote' (without)."""
    if matcher is None:
        counts = Counter(w for j in jobs if (w := workplace_of(j.get("workplace")) or ("remote" if j.get("remote") else None)))
        return ", ".join(f"{n} {k}" for k, n in counts.most_common())
    counts = Counter(classify_job(j, matcher) for j in jobs)
    return ", ".join(f"{n} {label_text(k, matcher.metro)}" for k, n in counts.most_common())


# One gazetteer per process (downloaded at most once a month)
_GAZ: Gazetteer | None = None
_GAZ_LOCK = threading.Lock()
_GAZ_TRIED = False


def shared_gazetteer(download=None) -> Gazetteer | None:
    global _GAZ, _GAZ_TRIED
    with _GAZ_LOCK:
        if not _GAZ_TRIED:
            _GAZ_TRIED = True
            _GAZ = ensure_gazetteer(download=download)
        return _GAZ
