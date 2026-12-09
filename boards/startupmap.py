#!/usr/bin/env python3
"""startupmap.one - the cross-company job search the other sources can't do.

He found this on 2026-11-16. It matters because `boards.json` exists only as a
workaround: **none of Ashby, Greenhouse or Lever has a cross-company search**,
so the search space has always been a hand-kept list of 46 companies. This site
has one sitemap with ~13,400 postings across companies nobody added by hand.

Permission is explicit, not merely absent. Its robots.txt (read 2026-11-16)
says `Allow: /` with `Content-Signal: search=yes, ai-input=yes, ai-train=yes`,
and disallows only `/admin/`, `/api` and `/settings`. So: the sitemap and the
posting pages, never the API, however convenient the API would be.

What it gives per posting, as JSON-LD `JobPosting` - the same shape jobthing.py
parses: a clean title, the company, the location, `datePosted`, a description
of a few thousand characters (so these roles count towards skills.py), and
**`hiringOrganization.sameAs`, the company's own website**. That last field is
arguably worth more than the listings: it is a feed of employer domains
straight into the hidden-role pattern in pages.py and into sponsors.py probing.

Measured before wiring (November 2026, 194 of 206 slug-candidates fetched):
35 postings in his nine cities - Barcelona 10, Munich 7, Stockholm 7, Warsaw 4,
Amsterdam 3, Copenhagen 3, Madrid 1 - of which **13 survive
watch.is_engineering plus a family hit**, at twelve companies, and **not one of
those companies is on any of the 46 boards**. Red Points is among them, which
CLAUDE.md had recorded as unreachable: "not on any permitted provider under the
obvious slug".

Two things learned there, both now handled:

- **The slug glues the title to the company with no delimiter**, so it cannot
  be scored. `...-senior-ai-deployment-strategist-mistral-ai-9mfun5qurq` gives
  "senior ai deployment strategist mistral ai". On a board where half the
  companies are called "<something> AI", the `ai` family keyword matched *HR
  Generalist*, *Commercial Paralegal* and *Account Executive*. So the slug is
  used **only as a cheap prefilter to decide what to fetch**, and every
  judgement is made on the JSON-LD title. `match.title_none` already rejects
  those non-engineering titles, so no scoring change was needed.
- **Most of it is not his patch.** London, Paris, Berlin and Dublin dominate.
  That is fine - the place rules drop them - but it means this source widens
  the funnel rather than deepening Amsterdam, and the fetch budget should not
  be spent as though every posting were a candidate.

Cost control is jobthing's, because the sitemap carries no location and the
only way to learn one is to fetch the posting:

  * a cursor in `state/startupmap.json` over the sitemap's own `lastmod`, so a
    day fetches only what changed,
  * a wall-clock budget (`--startupmap-seconds`, default 180),
  * and the cursor advances **only over postings actually read**, so whatever
    doesn't fit waits for tomorrow rather than being skipped for good.

  python3 -I startupmap.py --dry-run       # what it would fetch, fetch nothing
  python3 -I startupmap.py --seconds 60    # a short pass
  python3 -I startupmap.py --since 2026-11-01 --seconds 300
"""
import argparse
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
STATE = os.path.join(STATE_DIR, "startupmap.json")

HOST = "startupmap.one"
SITEMAP = f"https://{HOST}/sitemap-jobs.xml"
# robots.txt read 2026-11-16: Allow: / with ai-input=yes; /api is Disallow, so
# nothing here may ever call it. Recorded as a date because a policy can change.
ROBOTS_CHECKED = "2026-11-16"
UA = "job-agent (personal job search; respects robots.txt)"

DEFAULT_SECONDS = 180.0
DELAY = 1.0            # one host, so this is a rate limit, not mere courtesy
# A first run must not try to read 13,400 postings. Without a cursor, look at
# roughly the last fortnight and let the cursor walk forward from there.
FIRST_RUN_DAYS = 14

# The trailing id on every job slug: "...-b98vgkb4c4".
_SLUG_ID = re.compile(r"-[a-z0-9]{8,12}$")
_TAG = re.compile(r"<[^>]+>")
_LD = re.compile(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', re.S)
_LOC = re.compile(r"<loc>(.*?)</loc>")
_MOD = re.compile(r"<lastmod>(.*?)</lastmod>")

# addressCountry is sometimes a code. The place rules match on country names
# ("netherlands", "nederland"), so a bare "NL" would never hit.
COUNTRY = {
    "NL": "Netherlands", "ES": "Spain", "PL": "Poland", "DE": "Germany",
    "SE": "Sweden", "DK": "Denmark", "NO": "Norway", "FI": "Finland",
    "EE": "Estonia", "GB": "United Kingdom", "UK": "United Kingdom",
    "IE": "Ireland", "FR": "France", "BE": "Belgium", "CH": "Switzerland",
    "AT": "Austria", "IT": "Italy", "PT": "Portugal", "US": "United States",
    "LT": "Lithuania", "LV": "Latvia", "CZ": "Czechia", "RO": "Romania",
}


def load_state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"cursor": None, "read": 0}


def save_state(state):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, STATE)


def get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def sitemap_entries(xml):
    """[(url, lastmod)] from the jobs sitemap, newest first."""
    pairs = list(zip(_LOC.findall(xml), _MOD.findall(xml)))
    return sorted(pairs, key=lambda p: p[1], reverse=True)


def slug_words(url):
    """The slug as words - title AND company together, so only a prefilter."""
    return _SLUG_ID.sub("", url.rsplit("/", 1)[-1]).replace("-", " ").strip()


def worth_fetching(url, rules):
    """Cheap prefilter: does the slug look like an engineering role at all?

    This decides only whether to spend a request. It is deliberately loose, and
    it is NOT a judgement about the role: the slug carries the company name
    too, so `ai` and the like fire constantly. The real filter runs on the
    JSON-LD title in watch.py.
    """
    words = f" {slug_words(url).lower()} "
    if any(_term(words, bad) for bad in rules.get("title_none") or []):
        return False
    return any(_term(words, good) for good in rules.get("title_any") or [])


_WORDS = {}


def _term(text, term):
    """Word-boundary match, except a term the author padded with spaces."""
    if term != term.strip():
        return term in text
    pat = _WORDS.get(term)
    if pat is None:
        pat = _WORDS[term] = re.compile(
            r"(?<!\w)" + re.escape(term.strip()) + r"(?!\w)")
    return bool(pat.search(text))


def _places_of(posting):
    """Location strings from a JobPosting's jobLocation."""
    loc = posting.get("jobLocation")
    locs = loc if isinstance(loc, list) else [loc] if loc else []
    out = []
    for one in locs:
        address = (one or {}).get("address") or {}
        city = (address.get("addressLocality") or "").strip()
        country = (address.get("addressCountry") or "").strip()
        country = COUNTRY.get(country.upper(), country)
        text = ", ".join(x for x in (city, country) if x)
        if text and text not in out:
            out.append(text)
    return out


def _remote_places(posting):
    """Where a TELECOMMUTE role may be done, from applicantLocationRequirements.

    These become `secondary`, which is what watch.place_match treats as a wide
    regional remote posting - the `eu_option` tier - rather than a role sited
    in one of his cities.
    """
    req = posting.get("applicantLocationRequirements")
    reqs = req if isinstance(req, list) else [req] if req else []
    out = []
    for one in reqs:
        name = (one or {}).get("name")
        if isinstance(name, str):
            name = COUNTRY.get(name.strip().upper(), name.strip())
            if name and name not in out:
                out.append(name)
    return out


def parse_posting(html, url):
    """One job in watch.py's shape, or None if the page has no JobPosting."""
    for block in _LD.findall(html):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        if isinstance(data, list):
            data = next((d for d in data
                         if isinstance(d, dict)
                         and d.get("@type") == "JobPosting"), None)
            if data is None:
                continue
        if not isinstance(data, dict) or data.get("@type") != "JobPosting":
            continue
        org = data.get("hiringOrganization") or {}
        primary = _places_of(data)
        secondary = _remote_places(data) if not primary else []
        remote = (data.get("jobLocationType") == "TELECOMMUTE"
                  or "remote" in " ".join(primary).lower())
        text = _TAG.sub(" ", data.get("description") or "")
        return {
            "id": f"startupmap:{url.rsplit('/', 1)[-1]}",
            "title": (data.get("title") or "").strip(),
            "company": (org.get("name") or "?").strip(),
            # The employer's own site, for pages.py and sponsors.py.
            "site": (org.get("sameAs") or "").strip() or None,
            "primary": primary,
            "secondary": secondary,
            "remote": bool(remote),
            "url": url,
            "posted": (data.get("datePosted") or "")[:10] or None,
            "salary": None,
            "text": " ".join(text.split())[:3000],
        }
    return None


def _first_run_cursor():
    day = datetime.now(timezone.utc) - timedelta(days=FIRST_RUN_DAYS)
    return day.strftime("%Y-%m-%d")


def harvest(rules, seconds=DEFAULT_SECONDS, since=None, delay=DELAY,
            dry_run=False, state=None):
    """(jobs, notes). Fetches what changed since the cursor, within budget.

    The cursor only moves over postings actually read, so a budget that runs
    out costs a day's delay and never a posting.
    """
    notes = []
    state = load_state() if state is None else state
    cursor = since or state.get("cursor") or _first_run_cursor()
    try:
        xml = get(SITEMAP, timeout=60)
    except (urllib.error.URLError, OSError) as e:
        return [], [f"startupmap: sitemap unreachable ({type(e).__name__})"]

    entries = sitemap_entries(xml)
    changed = [(u, m) for u, m in entries if m >= cursor]
    todo = [(u, m) for u, m in changed if worth_fetching(u, rules)]
    # Oldest first, so the cursor can advance monotonically as we go.
    todo.reverse()
    notes.append(f"startupmap: {len(entries)} in sitemap, {len(changed)} "
                 f"changed since {cursor}, {len(todo)} worth fetching")
    if dry_run:
        return [], notes

    jobs, started, read, newest = [], time.monotonic(), 0, cursor
    for url, mod in todo:
        if time.monotonic() - started > seconds:
            notes.append(f"startupmap: {seconds:.0f}s budget reached after "
                         f"{read}; the rest waits for tomorrow")
            break
        try:
            html = get(url)
        except (urllib.error.URLError, OSError):
            time.sleep(delay)
            continue
        read += 1
        newest = max(newest, mod)
        job = parse_posting(html, url)
        if job:
            jobs.append(job)
        time.sleep(delay)

    if read:
        state["cursor"] = newest
        state["read"] = state.get("read", 0) + read
        if not dry_run:
            save_state(state)
    notes.append(f"startupmap: read {read} posting(s), {len(jobs)} parsed")
    return jobs, notes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=DEFAULT_SECONDS)
    ap.add_argument("--since", help="ignore the cursor and start here (YYYY-MM-DD)")
    ap.add_argument("--delay", type=float, default=DELAY)
    ap.add_argument("--dry-run", action="store_true",
                    help="say what would be fetched; fetch no posting and "
                         "leave the cursor alone")
    ap.add_argument("--state", action="store_true", help="print the cursor")
    a = ap.parse_args()

    if a.state:
        print(json.dumps(load_state(), indent=2))
        return 0

    rules = json.load(open(configs.path("boards.json")))["match"]
    jobs, notes = harvest(rules, seconds=a.seconds, since=a.since,
                          delay=a.delay, dry_run=a.dry_run)
    for n in notes:
        print(n)
    for j in jobs:
        where = "; ".join(j["primary"] or j["secondary"]) or "?"
        print(f"  {j['posted'] or '?'}  {j['title'][:44]:44} "
              f"{j['company'][:20]:20} {where[:30]:30} {j['site'] or ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
