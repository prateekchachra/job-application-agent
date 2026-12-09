#!/usr/bin/env python3
"""Fetching and normalising, one module per concern.

Each applicant-tracking system has its own public JSON shape. Everything here
turns a board into the same normalised job:

    {id, title, primary, secondary, remote, url, listed, text}

`text` is the posting's own description, flattened to plain text and cut to
TEXT_CHARS. All three of these APIs hand it over in the same request that
lists the jobs - Ashby in descriptionPlain, Greenhouse behind content=true,
Lever in descriptionPlain - so it costs no extra fetch. skills.py measures what
the market is asking for from it.

where `primary` and `secondary` are lists of place-name strings. They are kept
apart on purpose: a role based in Amsterdam is a different thing from a pan-EU
remote role that merely permits Amsterdam, and only the caller can say which it
wants. See watch.py.

Only providers whose robots.txt permits this are here. Checked 2026-11-10:

  ashby       api.ashbyhq.com      - documented public Posting API, no key.
                                     NOT jobs.ashbyhq.com/api/* : that host's
                                     robots.txt is Disallow: /api/.
  greenhouse  boards-api.greenhouse.io - robots.txt disallows only /embed/.
  lever       api.lever.co         - robots.txt: Allow: / , Crawl-delay: 1.

Deliberately absent:
  smartrecruiters  api.smartrecruiters.com robots.txt allows /v1/companies/ for
                   LinkedInBot only, then Disallow: / for everyone else.
  recruitee        api.recruitee.com robots.txt is Disallow: / .
Both would mean ignoring a robots.txt or pretending to be another crawler.
Don't add them.
"""

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser

# Generic by design: carries nothing personal about whoever runs it.
UA = "job-board-watcher/1.0 (+personal job search)"
# The conservative fallback: Lever's robots.txt asks for Crawl-delay: 1, and
# this is also what a host whose robots.txt we could not read gets. Until
# 2026-11-25 it was applied to EVERY request to every host, which is where
# most of a morning run went - see crawl_delay below.
DELAY_SECONDS = 1.0
# What a host that declares no Crawl-delay gets. Deliberately not zero: two
# requests a second to one host is well inside normal crawling manners, and
# nothing here needs to go faster than that.
DEFAULT_DELAY_SECONDS = 0.5
# Enough of a posting to see which technologies it names, without storing books.
TEXT_CHARS = 3000


def plain(text):
    """Markup and entities out, one line of words in."""
    if not text:
        return ""
    out = html.unescape(str(text))
    out = re.sub(r"<[^>]+>", " ", out)
    out = html.unescape(out)          # Greenhouse escapes its HTML twice
    return re.sub(r"\s+", " ", out).strip()[:TEXT_CHARS]


_ROBOTS_DELAY = {}


def crawl_delay(url, default=DEFAULT_DELAY_SECONDS):
    """How long to wait before the next request to this URL's host.

    The host's own robots.txt decides, which is the whole point of this
    function. Until 2026-11-25 every request to every host slept
    DELAY_SECONDS, 1.0s, because LEVER asks for Crawl-delay: 1 - so one site's
    request was being paid on all the others. Measured that morning, with the
    boards' ETags warm: a run was 66s for the 47 boards (47s of it sleeping),
    212s for jobthing's 150 postings (150s of it sleeping) and 89s for the
    careers pages, which slept 5s per request by default. Almost none of it
    was network.

    So each host now gets what it asks for, and a host that asks for nothing
    gets `default`. A host whose robots.txt will not load gets DELAY_SECONDS,
    the conservative value, on the same reasoning as pages.py's "no
    permission, no fetch": when the policy cannot be read, assume the stricter
    one. Parsed by urllib.robotparser, not by hand, so per-agent groups and
    fractional delays behave the way the standard says. One fetch per host,
    cached for the life of the process.
    """
    try:
        parts = urllib.parse.urlsplit(url)
        host = f"{parts.scheme}://{parts.netloc}"
    except ValueError:
        return default
    if host in _ROBOTS_DELAY:
        return _ROBOTS_DELAY[host]
    delay = DELAY_SECONDS
    try:
        req = urllib.request.Request(host + "/robots.txt",
                                     headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            body = r.read().decode("utf-8", "replace")
        parser = urllib.robotparser.RobotFileParser()
        parser.parse(body.splitlines())
        asked = parser.crawl_delay(UA)
        if asked is None:
            asked = parser.crawl_delay("*")
        delay = float(asked) if asked is not None else default
    except Exception:
        delay = DELAY_SECONDS
    _ROBOTS_DELAY[host] = delay
    return delay


def _get(url, etag):
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if etag:
        headers["If-None-Match"] = etag
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode()), r.headers.get("ETag"), r.status
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return None, etag, 304
        return None, etag, e.code
    except Exception:
        return None, etag, None


def _place_strings(location, address):
    """A location's own name, plus place names in its structured address.

    The structured address can carry more than the display string: ClickHouse
    shows "The Netherlands" while its postalAddress says addressLocality
    "Amsterdam". Miss that and real Amsterdam roles look country-wide.
    """
    out = []
    if location and str(location).strip():
        out.append(str(location).strip())
    postal = ((address or {}).get("postalAddress") or {})
    for key in ("addressLocality", "addressRegion", "addressCountry"):
        if postal.get(key):
            out.append(postal[key])
    return out


# --- Ashby -----------------------------------------------------------------
# One board per request; there is no cross-company search (verified: the root
# 404s, and posting-api/search, /job-boards and /jobs all 401).

def fetch_ashby(slug, etag):
    body, etag, status = _get(
        f"https://api.ashbyhq.com/posting-api/job-board/{slug}", etag)
    if status != 200 or body is None:
        return None, etag, status
    jobs = []
    for j in body.get("jobs", []):
        secondary = []
        for sl in j.get("secondaryLocations") or []:
            if isinstance(sl, dict):
                secondary += _place_strings(sl.get("location"), sl.get("address"))
            elif sl:
                secondary.append(str(sl))
        jobs.append({
            "id": f"ashby:{slug}:{j.get('id')}",
            "title": j.get("title"),
            "primary": _place_strings(j.get("location"), j.get("address")),
            "secondary": secondary,
            "remote": bool(j.get("isRemote")),
            "url": j.get("jobUrl") or j.get("applyUrl"),
            # Ashby's docs: isListed false means direct-link only.
            "listed": bool(j.get("isListed")),
            "text": plain(j.get("descriptionPlain") or j.get("descriptionHtml")),
        })
    return jobs, etag, 200


# --- Greenhouse ------------------------------------------------------------
# content=true costs a bigger payload but carries each posting's description,
# which is where the technologies are named. Greenhouse escapes its HTML twice.
# One location string, no secondary locations.

def fetch_greenhouse(slug, etag):
    body, etag, status = _get(
        f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", etag)
    if status != 200 or body is None:
        return None, etag, status
    jobs = []
    for j in body.get("jobs") or []:
        name = (j.get("location") or {}).get("name")
        offices = [o.get("name") for o in (j.get("offices") or []) if o.get("name")]
        jobs.append({
            "id": f"greenhouse:{slug}:{j.get('id')}",
            "title": j.get("title"),
            "primary": [name] if name else [],
            "secondary": offices,
            "remote": "remote" in (name or "").lower(),
            "url": j.get("absolute_url"),
            "listed": True,
            "text": plain(j.get("content")),
        })
    return jobs, etag, 200


# --- Lever -----------------------------------------------------------------
# categories.location is the headline one; allLocations holds every option.

def fetch_lever(slug, etag):
    body, etag, status = _get(
        f"https://api.lever.co/v0/postings/{slug}?mode=json", etag)
    if status != 200 or body is None:
        return None, etag, status
    if not isinstance(body, list):
        return None, etag, 200
    jobs = []
    for j in body:
        cats = j.get("categories") or {}
        primary = [cats["location"]] if cats.get("location") else []
        secondary = [l for l in (cats.get("allLocations") or [])
                     if l and l != cats.get("location")]
        workplace = (j.get("workplaceType") or "").lower()
        jobs.append({
            "id": f"lever:{slug}:{j.get('id')}",
            "title": j.get("text"),
            "primary": primary,
            "secondary": secondary,
            "remote": workplace == "remote",
            "url": j.get("hostedUrl") or j.get("applyUrl"),
            "listed": True,
            "text": plain(j.get("descriptionPlain") or j.get("description")),
        })
    return jobs, etag, 200


FETCHERS = {
    "ashby": fetch_ashby,
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
}


def fetch(provider, slug, etag):
    """(normalised jobs | None, etag, status). None jobs with status 304 means
    the board is unchanged; None with any other status means it failed."""
    fetcher = FETCHERS.get(provider)
    if not fetcher:
        return None, etag, f"unknown provider {provider!r}"
    return fetcher(slug, etag)


# The API host each provider is read from, for crawl_delay(). All 47 boards
# sit on three hosts, so asking per board costs three robots.txt reads in all.
API_HOST = {
    "ashby": "https://api.ashbyhq.com",
    "greenhouse": "https://boards-api.greenhouse.io",
    "lever": "https://api.lever.co",
}


def board_delay(provider):
    """The crawl-delay this provider's API host asks for. Lever asks for 1s
    and still gets it; the other two declare none, so they get the default."""
    host = API_HOST.get(provider)
    return crawl_delay(host) if host else DELAY_SECONDS
