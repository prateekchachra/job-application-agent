#!/usr/bin/env python3
"""welcometothejungle.com - the biggest Amsterdam source here, sitemap only.

He asked about it on 2026-11-18. It is the second cross-company search we have
(startupmap.py is the other), and much the larger: **87,916 job postings**, of
which 59,777 carried a November `lastmod` when it was measured.

Permission, read 2026-11-18. robots.txt has **no named-bot group at all** -
nothing aimed at this agent the way Glassdoor's `Disallow: /` for `ClaudeBot`
is. It disallows `/me/*`, `/settings/*`, `/users/*`, `*/jobs?query=*` and, the
one that shapes everything, **`Disallow: /*?` - any URL carrying a query
string.** So no API, no pagination, no filtered search, ever. It declares
`/sitemaps/index.xml.gz`, and that is the whole permitted surface.

**THIS MODULE NEVER FETCHES A POSTING PAGE, AND THAT IS NOT AN OVERSIGHT.**
Checked 2026-11-18, after a 45-second pause to rule out rate limiting:

    robots.txt   descriptive UA -> 200     urllib default UA -> 200
    sitemaps     descriptive UA -> 200     urllib default UA -> 200
    posting page descriptive UA -> 403     urllib default UA -> 403

The only identifier that got a posting page was the literal string
`ClaudeBot`, and this is a local script on his machine, not Anthropic's
crawler. Sending that name would be spoofing a crawler identity, which is
forbidden here twice over - see levels.fyi and glassdoor.com in CLAUDE.md. So
the posting pages are **out, by their own edge**, and no User-Agent is ever
dressed up to get past it. If someone later "fixes" the 403, that is the thing
they are breaking.

What is left is more than enough, because **the URL carries everything**:

    /{lang}/companies/{company}/jobs/{title-slug}_{city}[_{id}]

Company, title and city are **separate path segments** - unlike startupmap,
where title and company are glued with no delimiter and the slug therefore
cannot be scored at all. So from ten requests (the index plus nine gzipped
sitemaps) we get company, title, city and `lastmod` for 87,916 postings
without fetching a single page.

Measured 2026-11-18: 1,115 postings in his nine cities (Amsterdam 366,
Barcelona 316, Madrid 221, Munich 99, Warsaw 82, Stockholm 20, Oslo 8,
Helsinki 2, Copenhagen 1), of which **246 pass watch.is_engineering**.
Amsterdam alone gives **55 roles at 22 companies, 37 of them at 12 companies
on no board and no careers page we read** - Fixico, Together AI, Celonis,
Expereo, Workwize, Stream, TBAuctions, OpenUp, Workiva, Gain, Telnyx,
Recruitee. All 46 boards together surface 69 Amsterdam roles; startupmap
found 3.

**What the 403 costs us, stated plainly** - do not let a later reader assume
these are available:

  * no description, so these roles **cannot feed skills.py**,
  * no `hiringOrganization.sameAs`, so no employer domain handed to pages.py;
    the company name is all we get, and register_walk's domain guesser is the
    way to a site from a name,
  * no `datePosted`; `lastmod` stands in for it, which measured close (Fixico's
    matched its `datePosted` exactly) but is the date the page changed,
  * and **`.NET`, `C++` and `C#` can never be seen**, because slugification
    strips the punctuation and those are the only `off_stack` terms carrying
    any. OpenUp's "Senior .NET Full Stack Developer" scored a clean 6/6 off
    its slug before `net developer` was added to `off_stack`. Every row is
    stamped `title_from_slug` so the limit travels with the data.

  python3 -I wttj.py --dry-run     # what it would keep; no state written
  python3 -I wttj.py --state       # the cursor
  python3 -I wttj.py --city amsterdam
"""
import argparse
import gzip
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import configs

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_DIR = os.path.join(HERE, "state")
STATE = os.path.join(STATE_DIR, "wttj.json")

HOST = "www.welcometothejungle.com"
INDEX = f"https://{HOST}/sitemaps/index.xml.gz"
ROBOTS_CHECKED = "2026-11-18"
UA = "job-agent (personal job search; respects robots.txt)"

DELAY = 1.0
# Ten small requests, so there is no per-posting budget to run out of. This is
# a ceiling on the whole pass in case a sitemap hangs.
DEFAULT_SECONDS = 120.0
# A first run has no cursor. Everything in the sitemap is already filtered to
# his cities by URL, so a first pass can afford a wider look back than
# startupmap's fortnight.
FIRST_RUN_DAYS = 30

_LOC = re.compile(r"<loc>(.*?)</loc>")
_MOD = re.compile(r"<lastmod>(.*?)</lastmod>")
_PAIR = re.compile(r"<loc>(.*?)</loc>\s*<lastmod>(.*?)</lastmod>")
# /en/companies/<company>/jobs/<title>_<city>[_<id>]
_JOB = re.compile(r"/([a-z]{2})/companies/([^/]+)/jobs/([^/?#]+)$")
_TRAILING_N = re.compile(r"-\d+$")

COUNTRY = {"nl": "Netherlands", "es": "Spain", "pl": "Poland", "de": "Germany",
           "se": "Sweden", "dk": "Denmark", "no": "Norway", "fi": "Finland",
           "ee": "Estonia"}

# Company slugs whose prettified form would be wrong. Kept deliberately short;
# a name only earns a line here once it has actually appeared.
PRETTY = {"booking-com": "Booking.com", "together-ai": "Together AI",
          "tbauctions": "TBAuctions", "openup": "OpenUp",
          "samba-tv": "Samba TV", "adyen": "Adyen", "celonis": "Celonis"}


def load_state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"cursor": None, "seen_total": 0}


def save_state(state):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, STATE)


def get(url, timeout=90):
    """Text of a sitemap URL, gunzipped when it is gzipped.

    Refuses a URL with a query string: robots.txt says `Disallow: /*?` for the
    whole host, so one must never be built here by accident.
    """
    if "?" in url:
        raise ValueError(f"robots.txt disallows any query string: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    if url.endswith(".gz") or raw[:2] == b"\x1f\x8b":
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as g:
            raw = g.read()
    return raw.decode("utf-8", "replace")


def job_sitemaps(index_xml):
    """The job-listing sitemap URLs from the index, in order.

    The index also lists company-profiles, articles, authors and tags. Only the
    job listings are wanted here; the company profiles are a separate idea
    (a feed of employer pages) and deliberately not read yet.
    """
    return [u for u in _LOC.findall(index_xml) if "job-listings" in u]


def parse_url(url):
    """(company_slug, title, city_slug) from a posting URL, or None.

    The title is the slug's own path segment, so unlike startupmap it is NOT
    polluted with the company name - but it is still a slug, which is why
    `.NET` and `C++` cannot survive it. See the module docstring.
    """
    m = _JOB.search(url)
    if not m:
        return None
    company, tail = m.group(2), m.group(3)
    parts = tail.split("_")
    if len(parts) < 2:
        return None
    title = parts[0].replace("-", " ").strip()
    city = parts[1].strip().lower()
    if not title or not city:
        return None
    return company, title, city


def city_places(rules):
    """{city-slug: place code} from boards.json, so a token names a place.

    Keyed on the slug spelling, with spaces hyphenated, because that is what a
    URL carries. Alternate spellings come along for free: `warszawa` is in the
    config beside `warsaw`, and both appear in these URLs.
    """
    out = {}
    for code, spec in (rules.get("places") or {}).items():
        for city in spec.get("cities") or []:
            if city:
                out[city.strip().lower().replace(" ", "-")] = code
    return out


def pretty_company(slug):
    """A readable company name from its slug.

    WTTJ appends `-1`, `-2` to disambiguate slugs ("alten-1", "peaks-1"), which
    is not part of the name.
    """
    base = _TRAILING_N.sub("", slug)
    if base in PRETTY:
        return PRETTY[base]
    return " ".join(w.capitalize() for w in base.split("-") if w) or slug


# A slug is lower-case, so a title read from one looks scruffy beside a board's
# properly-cased title - and 17 of the first 30 must-apply picks came from here.
# Capitalising word by word would give "Ai Engineer", so the acronyms are
# spelled out. Only ones actually seen in these titles earn a line.
ACRONYMS = {
    "ai": "AI", "ml": "ML", "llm": "LLM", "nlp": "NLP", "ios": "iOS",
    "api": "API", "apis": "APIs", "ui": "UI", "ux": "UX", "qa": "QA",
    "sre": "SRE", "aws": "AWS", "gcp": "GCP", "sql": "SQL", "css": "CSS",
    "html": "HTML", "js": "JS", "php": "PHP", "ci": "CI", "cd": "CD",
    "it": "IT", "hr": "HR", "b2b": "B2B", "saas": "SaaS", "devops": "DevOps",
    "sdk": "SDK", "crm": "CRM", "etl": "ETL", "bi": "BI", "erp": "ERP",
    "ii": "II", "iii": "III", "iv": "IV", "sap": "SAP", "aml": "AML",
}
# Lower-case words that stay lower-case in the middle of a title.
SMALL = {"and", "or", "of", "for", "the", "a", "an", "to", "in", "on", "with",
         "at", "by", "de", "van"}


def pretty_title(title):
    """A slug's words as a readable title, with acronyms spelled properly."""
    words = [w for w in title.split() if w]
    out = []
    for i, word in enumerate(words):
        low = word.lower()
        if low in ACRONYMS:
            out.append(ACRONYMS[low])
        elif low in SMALL and i:
            out.append(low)
        else:
            out.append(word[:1].upper() + word[1:])
    return " ".join(out)


def city_label(city_slug, code, rules):
    """The display spelling, folding alternates ("warszawa" -> "Warsaw")."""
    labels = (rules.get("city_labels") or {})
    raw = city_slug.replace("-", " ")
    return labels.get(raw) or raw.title()


def row_of(url, lastmod, rules, cities):
    """One posting in watch.py's job shape, or None if it is not his patch."""
    parsed = parse_url(url)
    if not parsed:
        return None
    company, title, city = parsed
    code = cities.get(city)
    if not code:
        return None
    label = city_label(city, code, rules)
    country = COUNTRY.get(code)
    where = f"{label}, {country}" if country else label
    return {
        "id": f"wttj:{url.rsplit('/', 1)[-1]}",
        "title": pretty_title(title),
        "company": pretty_company(company),
        "site": None,          # the 403 costs us hiringOrganization.sameAs
        "primary": [where],
        "secondary": [],
        "remote": False,
        "url": url,
        "posted": (lastmod or "")[:10] or None,
        "salary": None,
        "text": "",            # no description, so this feeds no skills count
        # So a later reader knows the title went through slugification and
        # cannot contain ".NET", "C++" or "C#".
        "title_from_slug": True,
    }


def _first_run_cursor():
    day = datetime.now(timezone.utc) - timedelta(days=FIRST_RUN_DAYS)
    return day.strftime("%Y-%m-%d")


def harvest(rules, since=None, delay=DELAY, dry_run=False, state=None,
            seconds=DEFAULT_SECONDS, city=None):
    """(jobs, notes). Ten requests; no posting page is ever fetched."""
    notes = []
    state = load_state() if state is None else state
    cursor = since or state.get("cursor") or _first_run_cursor()
    cities = city_places(rules)
    try:
        index = get(INDEX, timeout=60)
    except (urllib.error.URLError, OSError, ValueError) as e:
        return [], [f"wttj: sitemap index unreachable ({type(e).__name__})"]

    maps = job_sitemaps(index)
    if not maps:
        return [], ["wttj: the sitemap index lists no job-listings sitemap"]

    started = time.monotonic()
    total, changed, jobs, newest, read_maps = 0, 0, [], cursor, 0
    for one in maps:
        if time.monotonic() - started > seconds:
            notes.append(f"wttj: {seconds:.0f}s budget reached after "
                         f"{read_maps}/{len(maps)} sitemaps")
            break
        try:
            xml = get(one)
        except (urllib.error.URLError, OSError, ValueError):
            notes.append(f"wttj: {one.rsplit('/', 1)[-1]} unreadable")
            time.sleep(delay)
            continue
        read_maps += 1
        for url, mod in _PAIR.findall(xml):
            total += 1
            if mod < cursor:
                continue
            changed += 1
            row = row_of(url, mod, rules, cities)
            if row is None:
                continue
            if city and city.lower() not in row["primary"][0].lower():
                continue
            jobs.append(row)
            newest = max(newest, mod)
        time.sleep(delay)

    notes.append(f"wttj: {total} postings across {read_maps} sitemap(s), "
                 f"{changed} changed since {cursor}, {len(jobs)} in his cities")
    # Only advance over sitemaps actually read, so a partial pass costs a day
    # rather than a posting - the same rule as startupmap and jobthing.
    if read_maps == len(maps) and not dry_run:
        state["cursor"] = newest
        state["seen_total"] = total
        save_state(state)
    elif read_maps != len(maps):
        notes.append("wttj: cursor held back - not every sitemap was read")
    return jobs, notes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", help="ignore the cursor and start here (YYYY-MM-DD)")
    ap.add_argument("--delay", type=float, default=DELAY)
    ap.add_argument("--seconds", type=float, default=DEFAULT_SECONDS)
    ap.add_argument("--city", help="only this city, for a quick look")
    ap.add_argument("--dry-run", action="store_true",
                    help="report what it would keep and leave the cursor alone")
    ap.add_argument("--state", action="store_true", help="print the cursor")
    a = ap.parse_args()

    if a.state:
        print(json.dumps(load_state(), indent=2))
        return 0

    import watch as w
    rules = json.load(open(configs.path("boards.json")))["match"]
    jobs, notes = harvest(rules, since=a.since, delay=a.delay,
                          dry_run=a.dry_run, seconds=a.seconds, city=a.city)
    for n in notes:
        print(n)
    eng = [j for j in jobs if w.is_engineering(j, rules)]
    print(f"wttj: {len(eng)} pass the engineering filter")
    for j in sorted(eng, key=lambda x: x["posted"] or "", reverse=True)[:40]:
        print(f"  {j['posted'] or '?'}  {j['company'][:22]:23} "
              f"{j['title'][:46]:47} {j['primary'][0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
