#!/usr/bin/env python3
"""Walk the IND sponsor register, ten companies a day, looking for hidden roles.

His idea, 2026-11-13: the register is 13,085 organisations that **can sponsor a
visa** - a pre-filtered universe of employers, and nobody is working through it.
Take ten a day from the bottom, find their careers page, look for vacancies,
skip them if there are none.

Ten a day is a **sustainable pace**, which is the point - it is a daily habit,
not a race. At ten a day the register takes years, so this is a slow background
trickle alongside the boards, never a substitute for them. `--count` raises it.

It reuses the hidden-role pattern from pages.py: guess the recruitment domain,
read robots.txt FIRST, follow the sitemap it declares, and read the job title
out of the URL slug. A company is checked once and the verdict is kept, so a
company with no site or no vacancies is never probed again.

  python3 -I register_walk.py              # the next ten, from the bottom
  python3 -I register_walk.py --count 25
  python3 -I register_walk.py --status     # how far in, and what turned up
  python3 -I register_walk.py --found      # every company that had vacancies
  python3 -I register_walk.py --recheck <kvk>

Nothing is fetched without reading robots.txt first, and a host that disallows
us - or reserves text-and-data-mining rights, which a Disallow list alone does
not - is recorded as blocked and left alone.
"""
import argparse
import json
import os
import re
import sys
import urllib.parse
import time
import urllib.error
import socket
import threading
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import configs
import pages
import providers
import score as scoring
import watch

HERE = os.path.dirname(os.path.abspath(__file__))
REGISTER = os.path.join(HERE, "state", "sponsors.json")
STATE = os.path.join(HERE, "state", "register-walk.json")
DEFAULT_COUNT = 10
# Every company is a different host, so the delay is courtesy rather than a
# per-host rate limit. 0.6s still means no host sees two requests in a row
# faster than that, and it makes a full sweep of 13,085 feasible.
DEFAULT_DELAY = 0.6
MAX_HOSTS_PER_COMPANY = 7
# How long to wait for DNS before giving up and asking anyway. Measured
# 2026-11-26 over the next 20 companies in the queue: 126 host guesses, of
# which 52 (41%) do not resolve at all, and a lookup normally answers in under
# a tenth of a second. One in that sample - www.volkswagenfinance.com - stalled
# the resolver for 20 seconds, which is why this is bounded in a thread rather
# than left to the system resolver's own patience.
DNS_TIMEOUT = 2.0

# Language reserving text and data mining, which a Disallow list alone would
# not express. nrc.nl taught us to look for it.
TDM = re.compile(r"text and data mining|text-and-data-mining|tdm[- ]reserv", re.I)

# Legal forms and filler that are never part of a domain name. Matched against
# WORDS, after punctuation has become whitespace - so "B.V." arrives as "b" and
# "v" and both have to be listed. Matching the dotted forms as a regex before
# splitting looked tidier and left "zylabtechnologiesbv" behind.
# Names that suggest a software employer, for --order tech. Whole words only,
# so "IT" doesn't fire on "Whitcomb" and "AI" doesn't fire on "Airside".
TECH_HINT = re.compile(
    r"(?<!\w)(tech|technology|technologies|techniek|software|digital|data|"
    r"ict|it|lab|labs|system|systems|solution|solutions|interactive|app|apps|"
    r"cloud|ai|analytics|robotics|game|games|mobile|web|cyber|platform|"
    r"internet|online|telecom|computing|informatica|automation|automatisering)"
    r"(?!\w)", re.I)

NOISE_WORDS = {
    "b", "v", "n", "u", "a", "bv", "nv", "vof", "cv", "ua", "bva",
    "holding", "holdings", "beheer", "group", "groep", "company",
    "nederland", "nederlands", "netherlands", "international", "europe",
    "european", "benelux", "stichting", "cooperatie", "coöperatie",
    "cooperatief", "coöperatief", "the", "and", "en", "of", "voor",
}


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def load_state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"cursor": 0, "checked": {}}


def save_state(state):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1, ensure_ascii=False)
    os.replace(tmp, STATE)


def register():
    with open(REGISTER) as f:
        return json.load(f)


def slugs(name):
    """Domain-ish guesses from a legal name, best first.

    "ZyLAB Technologies B.V." -> zylabtechnologies, zylab. The register gives
    legal names, and a legal name is often not the trading one at all (Miro is
    RealtimeBoard B.V.), so this will miss some - a miss costs one robots.txt
    request and is recorded so it is never retried.
    """
    clean = re.sub(r"[\"'`.,()/+]", " ", name or "")
    words = [w for w in re.split(r"[\s\-_]+", clean.lower())
             if w.isalnum() and w not in NOISE_WORDS]
    if not words:
        return []
    out = ["".join(words)]
    if len(words) > 1:
        # The distinctive part is usually the first word or two: "zylab", and
        # "aadee" for a name like "Aa-Dee Machinefabriek", where the first word
        # alone is too short to be a domain.
        out.append(words[0] if len(words[0]) >= 4 else "".join(words[:2]))
        out.append("-".join(words))
    return [s for i, s in enumerate(out) if len(s) >= 3 and s not in out[:i]][:3]


def hosts_for(name):
    """Candidate hosts, best first and capped.

    Ordered BY SLUG ACROSS PATTERNS, not pattern across slugs. Building all
    five patterns for the first slug and then capping meant only the longest,
    least likely slug was ever tried: "ZyXel Communications B.V." was looked up
    as zyxelcommunications.nl/.com and never as zyxel.com. Nine of the first
    ten companies came back "no site" that way.

    So: the bare domain of every slug first - that is what a company actually
    owns - then the recruitment prefixes on the shortest slug, which is usually
    the trading name.
    """
    names = [s for s in slugs(name) if len(s) >= 3 and "-" not in s]
    if not names:
        return []
    out = []
    for slug in names:
        out += [f"www.{slug}.com", f"www.{slug}.nl"]
    short = min(names, key=len)
    out += [f"werkenbij{short}.nl", f"careers.{short}.com", f"jobs.{short}.com"]
    return [h for i, h in enumerate(out) if h not in out[:i]][:MAX_HOSTS_PER_COMPANY]


_KNOWN = None


def known_sites():
    """{normalised company name: own website} harvested from indsponsors.nl.

    The IND register gives a legal name and a KVK number and nothing else, so
    this walk has always had to GUESS a domain from the name - and the misses
    are mostly companies whose legal name is not their trading name (Miro filed
    as RealtimeBoard). indsponsors.nl publishes the register with a city and
    the company's own website attached; read in the browser pane, because every
    route on that site returns the same empty SPA shell and curl gets nothing.

    96% of the rows carry a website, and some give the careers page outright -
    `careers.adyen.com`, `abnamro.com/en/careers` - which no guesser reaches.

    Missing or unreadable is fine: the guesser still runs.
    """
    global _KNOWN
    if _KNOWN is None:
        try:
            with open(os.path.join(HERE, "state", "indsponsors.json")) as f:
                data = json.load(f)
            _KNOWN = {c["key"]: c for c in data.get("companies", []) if c.get("key")}
        except (OSError, ValueError, KeyError, TypeError):
            _KNOWN = {}
    return _KNOWN


def use_known_sites(rows):
    """Pin the told-sites table, for a test or a caller with its own data.

    `known_sites()` reads state/indsponsors.json, which is a cache a person
    harvests by hand and which no clone has. Three assertions about ORDERING -
    that a told host is group 0, ahead of every guess - depended on that file
    existing, so they failed on a fresh checkout for a reason that is nobody's
    bug. Same seam as score.use_places and queue.use_match.

    `rows` is {normalised name: {"site": ...}}. Pass None to read the file.
    """
    global _KNOWN
    _KNOWN = rows


def known_host(name):
    """The host of a company's own site, if indsponsors.nl gave us one."""
    hit = known_sites().get(sponsors_norm(name))
    if not hit or not hit.get("site"):
        return None
    try:
        return urllib.parse.urlparse(hit["site"]).netloc or None
    except Exception:
        return None


def sponsors_norm(name):
    """sponsors._norm, imported lazily so this module stays importable alone."""
    import sponsors as _s
    return _s._norm(name or "")


# Shortened slugs that are generic words, so a host built on one almost
# certainly belongs to a different company. Every entry was MEASURED
# (2026-11-20/22), not guessed:
#
#   cloud    -> cloud.nl, a Dutch hosting provider, was credited with the
#               vacancies of SEVEN unrelated companies: Cloud Crafters, Cloud
#               Garden Consumer Electronics, Cloud Integrate, Cloud Life, Cloud
#               Software Group Netherlands, Cloud Solutions Nederland, Cloud++
#   delft    -> www.indelft.nl is the CITY of Delft's own site; its "vacancies"
#               are `vrijwilliger-vvv` (tourist-office volunteer) and a day in
#               the life of a `stagiair`. Credited to Delft AI and Delft
#               Imaging Systems
#   applied  -> jobs.applied.com is Applied Industrial Technologies, credited
#               to Applied Value Technologies B.V.
#   delta    -> www.delta.com is DELTA AIR LINES, credited to Delta Labs B.V.
#   century  -> werkenbijcentury.nl advertises `stages-en-bbl-werkplekken`, a
#               Dutch vocational employer, credited to Century Distribution
#               Systems (Europe) B.V., a US logistics firm
#
# It is deliberately NOT "all city names" or "all common nouns", because
# checking first showed a blanket rule would break correct records: **Zurich
# Insurance Europe AG genuinely owns zurich.com**, and `yama` -> yama.nl and
# `censo` -> censo.nl are both right. 53 of 79 counted records came through a
# shortened slug and nearly all are correct - Cognizant, 50five, Axians,
# Beckhoff, Cegeka, Aalberts, Bekaert, AVEVA, BMC - so shortening is the
# normal working case and only these five words break it.
#
# `booking` is deliberately ABSENT though it looks like it belongs. The Booking
# Experts false record it once caused is already prevented by host_groups'
# ordering (group 0 now answers at jobs.bookingexperts.com), while adding it
# would lose a CORRECT record: Booking.com IT Services B.V. really is
# careers.booking.com. A stop-list entry has to buy more than it costs.
GENERIC_SLUGS = {"cloud", "delft", "applied", "delta", "century"}


def host_groups(name):
    """Candidate hosts GROUPED BY SLUG, most trustworthy group first.

    Group 0 is the full name's slug; each later group is a shortened one. The
    distinction is the whole point, and it was learned the hard way on
    2026-11-16: "Booking Experts B.V." shortens to the slug `booking`, so the
    walk looked up `careers.booking.com`, found **32 vacancies** and recorded
    them as Booking Experts' - they are Booking.com's, a different company
    entirely. The shortened slug has to exist, because ZyXel Communications
    B.V. is only ever found at zyxel.com; but it must never be consulted once
    the company's own full-name domain has answered for itself.

    Within a group the bare domains come first, then the recruitment prefixes
    on the same slug - `werkenbij<x>.nl`, `careers.`, `jobs.` - which is the
    hidden-role pattern and must still be tried when the bare domain lists no
    vacancies.
    """
    names = [s for s in slugs(name) if len(s) >= 3 and "-" not in s]
    # The stop-list applies to EVERY slug, including the full name's own.
    # Exempting the first looked right - a company genuinely called "Cloud
    # B.V." should reach cloud.nl - but `slugs()` strips punctuation, so
    # **"Cloud++ B.V." reduces to `cloud` as its own first slug** and sailed
    # straight back to cloud.nl. The asymmetry settles it: suppressing costs a
    # MISS (recorded no_site, re-checkable with --recheck), while allowing it
    # costs a FALSE RECORD that looks like data. A miss is the cheaper error,
    # and `known_sites()` still rescues any company whose real site we hold.
    names = [s for s in names if s not in GENERIC_SLUGS]
    groups, used = [], 0
    # A website we were TOLD, rather than one we guessed, is its own group and
    # goes first: it is the company speaking for itself, which is exactly the
    # distinction the Booking Experts bug was about.
    told = known_host(name)
    if told:
        groups.append([told])
        used += 1
    for slug in names:
        if used >= MAX_HOSTS_PER_COMPANY:
            break
        hosts = [f"www.{slug}.com", f"www.{slug}.nl", f"werkenbij{slug}.nl",
                 f"careers.{slug}.com", f"jobs.{slug}.com"]
        hosts = hosts[:MAX_HOSTS_PER_COMPANY - used]
        used += len(hosts)
        groups.append(hosts)
    return groups


def fetch(url, timeout=10, accept="*/*"):
    req = urllib.request.Request(
        url, headers={"User-Agent": providers.UA, "Accept": accept})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.geturl(), r.read().decode("utf-8", "replace")


_RESOLVES = {}


def resolves(host):
    """True, False, or None when DNS itself would not answer in time.

    The walk has to GUESS a domain from a legal name - five or six patterns per
    company - and 41% of those guesses are names nobody registered. Asking a
    hostname that does not exist for its robots.txt can only ever fail, and
    until now each one cost up to the full 10s HTTP timeout. A lookup settles
    it in about 0.09s.

    None, not False, when the lookup times out: an unresolved name must never
    be mistaken for a non-existent one, because `outcome` is written down and a
    company recorded as having no site is NEVER probed again (see the module
    docstring). On None the caller asks over HTTP exactly as it always did, so
    a slow resolver costs time and never a wrong verdict.
    """
    if host in _RESOLVES:
        return _RESOLVES[host]
    out = {}

    def look():
        try:
            socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
            out["ok"] = True
        except (socket.gaierror, UnicodeError, OSError):
            out["ok"] = False
        except Exception:
            pass

    # A daemon thread, deliberately: getaddrinfo cannot be interrupted, so the
    # one lookup in a hundred that stalls for twenty seconds is abandoned here
    # rather than joined. A non-daemon thread - or an executor, which joins on
    # shutdown - would hand that stall straight back and undo the timeout.
    worker = threading.Thread(target=look, daemon=True)
    worker.start()
    worker.join(DNS_TIMEOUT)
    verdict = out.get("ok")             # None if it never answered
    _RESOLVES[host] = verdict
    return verdict


def read_robots(host):
    """(verdict, final_host, sitemaps). Always the first request to a host."""
    if resolves(host) is False:
        return "unreachable", host, []
    try:
        final, body = fetch(f"https://{host}/robots.txt")
    except urllib.error.HTTPError:
        return "no robots", host, []
    except Exception:
        return "unreachable", host, []
    final_host = re.sub(r"^https?://|/robots\.txt.*$", "", final)
    if TDM.search(body):
        return "blocked", final_host, []
    star, current = [], None
    for line in body.splitlines():
        line = line.strip()
        if re.match(r"(?i)^user-agent:", line):
            current = line.split(":", 1)[1].strip()
        elif current == "*" and re.match(r"(?i)^disallow:", line):
            star.append(line.split(":", 1)[1].strip())
    sitemaps = [m.group(1).strip()
                for m in re.finditer(r"(?im)^sitemap:\s*(\S+)", body)]
    if "/" in star:
        return "blocked", final_host, sitemaps
    return "permits", final_host, sitemaps


# Locale or country segments that put a posting outside the places he wants.
# Adobe Systems Benelux is on the IND register, but careers.adobe.com serves
# the whole world: seven "finds" were /us/en/job/... roles in America, scored
# as Dutch because the company is. A global careers site says nothing about
# where one role sits, so a foreign locale in the path rules it out.
FOREIGN = {
    "us", "usa", "gb", "uk", "ie", "at", "ch", "fr", "be", "lu", "it",
    "pt", "cz", "ro", "lv", "lt", "gr",
    "tr", "ru", "ua", "in", "cn", "hk", "tw", "jp", "kr", "sg", "my", "th",
    "id", "ph", "vn", "au", "nz", "ca", "mx", "br", "ar", "cl", "co", "pe",
    "za", "ae", "sa", "il", "eg", "ng", "ke",
}
WANTED_LOCALE = {"nl", "es", "pl", "de", "se", "dk", "no", "fi", "ee",
                 "eu", "nld", "esp", "pol", "deu", "swe", "dnk", "nor",
                 "fin", "est"}
# Country code -> the location text the matcher understands. Poland joined
# on 2026-11-15 with Warsaw.
COUNTRY_NAMES = {"nl": "Netherlands", "nld": "Netherlands",
                 "es": "Spain", "esp": "Spain",
                 "pl": "Poland", "pol": "Poland",
                 "de": "Germany", "deu": "Germany",
                 "se": "Sweden", "swe": "Sweden",
                 "dk": "Denmark", "dnk": "Denmark",
                 "no": "Norway", "nor": "Norway",
                 "fi": "Finland", "fin": "Finland",
                 "ee": "Estonia", "est": "Estonia"}


LOCALE_SEGMENT = re.compile(r"^[a-z]{2,3}([-_][a-z]{2,3}){0,2}$")


def foreign_locale(url):
    """A country code in the path that isn't one of his places.

    Locale segments are compound in the wild - `apj-cn`, `us-en`, `en-gb`,
    `nl-nl` - so compare TOKENS, not whole segments. Comparing whole segments
    let `careers.cognizant.com/apj-cn/...` through as Dutch, which is how 38
    Chinese roles were reported as Amsterdam ones. Only the first few segments
    are considered, because the last one is the job slug and full of words.
    """
    parts = [p.lower() for p in url.split("?")[0].split("/")[3:] if p]
    for seg in parts[:3]:
        if not LOCALE_SEGMENT.match(seg):
            continue
        tokens = re.split(r"[-_]", seg)
        # In a compound locale the COUNTRY is the last token: `nl-be` is Dutch
        # as spoken in Belgium, not the Netherlands. Reading the first token
        # put three Belgian roles on his list.
        country = tokens[-1]
        if country in WANTED_LOCALE:
            return None
        if country in FOREIGN:
            return country
        if set(tokens) & FOREIGN:
            return sorted(set(tokens) & FOREIGN)[0]
    return None


def locate(host, url, places):
    """Where this posting is, or None when the page gives NO evidence.

    The old code assumed "Netherlands" whenever a sitemap gave no location,
    because the company was on a Dutch register. That is backwards, and it is
    what produced 178 "roles in his families" of which almost none were in the
    Netherlands: Adobe, Cisco, Cognizant and Caliber are all Dutch sponsors
    with global careers sites.

    A company's nationality says nothing about where one job sits. So require
    positive evidence, in this order:
      1. a city named in the path (Optiver's /amsterdam/, /barcelona/);
      2. a wanted locale segment (/nl/, /nl-nl/, /es/);
      3. a country-specific host - werkenbijmediahuis.nl is a Dutch employer
         site, careers.adobe.com is not.
    With none of those, return None and drop the row rather than guess.
    """
    city = pages.location_from_path(url, places)
    if city:
        return city
    parts = [p.lower() for p in url.split("?")[0].split("/")[3:] if p]
    for seg in parts[:3]:
        if LOCALE_SEGMENT.match(seg):
            # The last token is the country, as above.
            country = re.split(r"[-_]", seg)[-1]
            if country in COUNTRY_NAMES:
                return COUNTRY_NAMES[country]
            if country in FOREIGN:
                return None
    host = (host or "").lower()
    for tld, name in ((".nl", "Netherlands"), (".es", "Spain"),
                      (".pl", "Poland"), (".de", "Germany"),
                      (".se", "Sweden"), (".dk", "Denmark"),
                      (".no", "Norway"), (".fi", "Finland"),
                      (".ee", "Estonia")):
        if host.endswith(tld):
            return name
    return None


# Sections of a recruitment site that are NOT jobs, however much their URLs
# look like one. `jobs.bookingexperts.com` reported **232 vacancies** on
# 2026-11-16; they included /departments/business-development and
# /locations/hall-in-tirol, which pass every test below - a section index with
# a hyphenated slug is indistinguishable from a posting by shape alone. Same
# family of error as 50five's 286 landing pages, different URL shape.
NOT_A_JOB_SECTION = {
    "departments", "department", "locations", "location", "teams", "team",
    "offices", "office", "categories", "category", "tags", "tag", "topics",
    "blog", "news", "events", "event", "people", "about", "pages", "faq",
}


def is_posting(url):
    """Does this URL look like ONE job, rather than a careers landing page?

    50five's sitemap gave 286 "vacancies" that were all `/about/careers` in
    every country and language combination. A loose `/career` hint matches
    those, so require a real posting slug: something after the hint, and a last
    segment carrying a hyphen or a digit, which job slugs almost always do
    ("382319-senior-fullstack-developer") and landing pages almost never do.

    That shape test is necessary and not sufficient: a recruitment site's own
    /departments/ and /locations/ indexes have exactly the same shape, so the
    section the URL sits in is checked too (NOT_A_JOB_SECTION).
    """
    parts = [p for p in url.split("?")[0].rstrip("/").split("/")[3:] if p]
    if len(parts) < 2:
        return False
    if parts[0].lower() in NOT_A_JOB_SECTION:
        return False
    last = parts[-1].lower()
    if last in ("careers", "career", "jobs", "job", "vacatures", "vacature",
                "vacancies", "vacancy", "openings", "opening", "all", "overview"):
        return False
    return "-" in last or any(c.isdigit() for c in last)


def vacancies(sitemap_url, delay):
    """(rows, note) - vacancy rows from a sitemap, following one index level."""
    src = {"name": "register", "path_contains": "", "location": "Netherlands"}
    try:
        _f, xml = fetch(sitemap_url, accept="application/xml, text/xml, */*")
    except Exception as e:
        return [], f"{type(e).__name__} on the sitemap"
    rows = []
    for child in pages.sitemap_index_children(xml, src)[:1]:
        time.sleep(delay)
        try:
            _f, xml = fetch(child, accept="application/xml, text/xml, */*")
        except Exception as e:
            return [], f"{type(e).__name__} on {child}"
    # No path_contains: we don't know this site's URL shape, so keep anything
    # that looks like a vacancy and let the title filter do the rest.
    for hint in ("/vacature", "/vacancies", "/vacancy", "/job", "/career",
                 "/opening", "/stelle"):
        src["path_contains"] = hint
        rows += pages.sitemap_rows(src, xml, places=pages._places())
    # Deduplicate on the SLUG, not the URL. 50five publishes each role under
    # every country and language prefix - /nl/nl/, /fr/nl/, /be/en/ and a dozen
    # more - so one vacancy appeared 15 times and 265 rows were really about 18
    # jobs. The slug is the posting's identity; the locale is noise. Keep the
    # shortest URL for each, which is the least locale-specific.
    def rank(url):
        # Prefer a Dutch locale when the same role is published per country,
        # then the shortest (least locale-specific) URL.
        return (0 if "/nl/" in url.lower() else 1, len(url))

    best = {}
    for r in rows:
        if not is_posting(r["url"]) or foreign_locale(r["url"]):
            continue
        slug = r["url"].split("?")[0].rstrip("/").rsplit("/", 1)[-1].lower()
        if slug not in best or rank(r["url"]) < rank(best[slug]["url"]):
            best[slug] = r
    return list(best.values()), ""


def check(company, delay, rules, sc):
    """One company. Returns the record to keep.

    Hosts are tried in groups (see host_groups): all of the full name's own
    hosts, and a shortened slug's hosts ONLY if none of those answered. Once a
    company has answered for itself, "no vacancies" is the answer - not a
    reason to go looking at a similarly-named company's careers site.
    """
    rec = {"name": company["name"], "on": now(), "outcome": "no_site",
           "host": None, "vacancies": 0, "engineering": []}
    for group in host_groups(company["name"]):
        answered = False
        for host in group:
            verdict, final, sitemaps = read_robots(host)
            time.sleep(delay)
            if verdict in ("unreachable", "no robots"):
                continue
            answered = True
            rec["host"] = final
            if verdict == "blocked":
                rec["outcome"] = "blocked"
                return rec
            if not sitemaps:
                rec["outcome"] = "no_sitemap"
                continue
            rows, note = vacancies(sitemaps[0], delay)
            time.sleep(delay)
            if note:
                rec["outcome"] = "sitemap_error"
                rec["note"] = note
                continue
            rec["vacancies"] = len(rows)
            # Three sample URLs, so a count can be AUDITED without re-fetching
            # the sitemap. Added 2026-11-20: "4 Minutes B.V., 119 vacancies"
            # had exactly the shape of the landing-page and locale-duplicate
            # bugs that inflated 50five to 286 and then 265, and checking it
            # meant fetching the sitemap again. It turned out honest - 119 real
            # postings under /vacature/, all warehouse work at an uitzendbureau
            # - but "when a count looks too good, it is" has been right three
            # times, and a count you cannot audit is a count you cannot trust.
            rec["samples"] = [r["url"] for r in rows[:3] if r.get("url")]
            if not rows:
                rec["outcome"] = "no_vacancies"
                continue
            rec["outcome"] = "found"
            places = pages._places()
            for row in rows:
                if not watch.is_engineering(row, rules):
                    continue
                where = locate(rec["host"], row["url"], places)
                if not where:
                    rec["unlocated"] = rec.get("unlocated", 0) + 1
                    continue        # no evidence of place: never guess
                row["primary"] = [where]
                loc, tier, place = watch.place_match(
                    row, {"slug": "register"}, rules)
                if not loc:
                    continue
                s = scoring.score(row["title"], tier, sc=sc, place=place)
                if s["role_points"] == scoring.FAMILY_ROLE_POINTS:
                    rec["engineering"].append(
                        {"title": row["title"], "url": row["url"],
                         "score": s["score"], "why": s["why"]})
            return rec
        if answered:
            # It answered for itself. A shorter slug is another company.
            return rec
    return rec


def select(state, sponsors, count, order="bottom"):
    """The next `count` unchecked sponsors, and the cursor to save."""
    if order == "amsterdam":
        # His first-ranked city, and the only companies we hold a real website
        # for. An ORDERING, not a filter - the whole register is still walked,
        # the same distinction `--order tech` already makes. He settled on
        # 2026-11-14 that candidate companies are never filtered.
        known = known_sites()
        pool = [c for c in sponsors if c.get("kvk") not in state["checked"]]
        pool.sort(key=lambda c: (0 if sponsors_norm(c.get("name") or "") in known else 1,
                                 (c.get("name") or "").lower()))
        return pool[:count], state["cursor"]
    if order == "tech":
        pool = [c for c in sponsors if c.get("kvk") not in state["checked"]]
        pool.sort(key=lambda c: (0 if TECH_HINT.search(c.get("name") or "") else 1,
                                 (c.get("name") or "").lower()))
        return pool[:count], state["cursor"]
    todo, i = [], state["cursor"]
    while len(todo) < count and i < len(sponsors):
        company = sponsors[len(sponsors) - 1 - i]
        i += 1
        if company.get("kvk") in state["checked"]:
            continue            # checked once; the verdict is kept
        todo.append(company)
    return todo, i


def section(count=15, delay=DEFAULT_DELAY, order="bottom"):
    """Walk `count` sponsors and return report lines for the morning run.

    Wired into watch.py on 2026-11-15 at fifteen a day, on his instruction.
    It runs inside the watcher rather than in the scheduled task's own prompt
    because the watcher needs no model: the 2026-11-14 run died in 1.5 seconds
    on a weekly usage limit, and a step that only needs Python should not.
    """
    if not searching_the_netherlands():
        # A Dutch sweep under a Spain-only search. See
        # searching_the_netherlands().
        return []

    try:
        sponsors = register()["sponsors"]
    except (OSError, ValueError, KeyError) as e:
        return [f"_Register walk skipped: {type(e).__name__} reading the register._", ""]
    state = load_state()
    rules = json.load(open(configs.path("boards.json")))["match"]
    sc = scoring.rules()
    todo, cursor = select(state, sponsors, count, order)
    found = []
    for company in todo:
        rec = check(company, delay, rules, sc)
        state["checked"][company.get("kvk") or company["name"]] = rec
        if rec["engineering"]:
            found.append((company["name"], rec))
    state["cursor"] = cursor
    save_state(state)

    done = len(state["checked"])
    lines = ["## IND sponsor register walk", "",
             f"{count} more of the {len(sponsors)} recognised sponsors, "
             f"{done} checked so far ({done / len(sponsors) * 100:.1f}%). Every "
             "one of them can sponsor a visa; most are not software companies, "
             "so this is a slow trickle beside the boards.", ""]
    walked = [(c.get("kvk") or c["name"], state["checked"][c.get("kvk") or c["name"]])
              for c in todo]
    if not found:
        lines += [f"Nothing in a scored family from today's {count}.", ""]
        return lines + _look_yourself(walked)
    for name, rec in found:
        lines.append(f"**{name}** - {rec['host']}")
        for r in rec["engineering"]:
            lines.append(f"- {r['score']}/6 · [{r['title']}]({r['url']}) · {r['why']}")
        lines.append("")
    return lines + _look_yourself(walked)


def today_rows(state=None, day=None):
    """What the walk checked on `day` (default today), in walk order."""
    state = state if state is not None else load_state()
    day = day or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return [(kvk, rec) for kvk, rec in (state.get("checked") or {}).items()
            if rec.get("on") == day]


# What an outcome means for him, when the machine could not read the site. He
# asked on 2026-11-16 to be told which hosts we cannot parse so he can look
# himself - robots.txt binds automated clients, not a person in a browser.
UNREADABLE = {
    "blocked": "robots.txt disallows automated reading",
    "no_sitemap": "no sitemap we can read",
    "sitemap_error": "sitemap unreachable or malformed",
}
# Softer: the sitemap read fine but listed no vacancy paths, which is what a
# JavaScript-rendered careers page looks like from outside. Often a real
# employer with real openings (Ziggo, Zoho, ZIVVER all land here).
MAYBE_HIDDEN = "sitemap read, no vacancy URLs - often JavaScript-rendered"


def unreadable(rows):
    """(name, host, why) for every company whose site we could not read.

    `no_site` is left out on purpose: we never found a domain, so there is
    nothing for him to open.
    """
    out = []
    for _, rec in rows:
        why = UNREADABLE.get(rec.get("outcome"))
        if why and rec.get("host"):
            out.append((rec.get("name"), rec["host"], why))
    return out


def maybe_hidden(rows):
    """Companies whose careers page read clean but listed no vacancies."""
    return [(rec.get("name"), rec["host"], MAYBE_HIDDEN) for _, rec in rows
            if rec.get("outcome") == "no_vacancies" and rec.get("host")]


def _look_yourself(rows):
    """Report lines naming the hosts he should check by hand."""
    cant, maybe = unreadable(rows), maybe_hidden(rows)
    if not cant and not maybe:
        return []
    lines = ["**Worth a look by hand** - these the watcher could not read:", ""]
    for name, host, why in cant:
        lines.append(f"- [{name}](https://{host}) - {why}")
    for name, host, why in maybe:
        lines.append(f"- [{name}](https://{host}) - {why}")
    lines.append("")
    return lines


def searching_the_netherlands(rules=None):
    """Is the Netherlands one of the places he is searching?

    The walk is a sweep of the IND register, which is a Dutch list of Dutch
    employers. On 2026-12-01 he cut the search to Madrid and Barcelona and
    then asked why the report still carried IND sponsor companies. The answer
    was that the walk kept running: fifteen Dutch companies a morning, looking
    for Dutch roles that can never reach a Spain-only list.

    So the whole section is gated on `nl` being in match.places. This is not a
    deletion - put the Netherlands back and the walk resumes with its state
    intact, every company it has already checked still recorded.
    """
    if rules is None:
        try:
            import score
            places = score.places()
        except Exception:
            return True          # can't tell: behave as before
    else:
        places = (rules.get("places")
                  or (rules.get("match") or {}).get("places") or {})
    if not places:
        return True              # a config with no places is the old NL-only one
    return "nl" in places


def section_from_state(day=None):
    """The same report section, from what is already recorded - no walking.

    `watch.py --no-walk` used to drop the section entirely, so a re-run of the
    report silently lost the day's walk and he asked where it had gone
    (2026-11-16). The walk is the side effect; reporting it is not.
    """
    if not searching_the_netherlands():
        # A Dutch sweep under a Spain-only search. See
        # searching_the_netherlands().
        return []

    try:
        total = len(register()["sponsors"])
    except (OSError, ValueError, KeyError):
        total = 0
    state = load_state()
    rows = today_rows(state, day)
    done = len(state.get("checked") or {})
    pct = f" ({done / total * 100:.1f}%)" if total else ""
    lines = ["## IND sponsor register walk", "",
             f"{len(rows)} of the {total or '?'} recognised sponsors checked "
             f"today, {done} so far{pct}. Every one of them can sponsor a visa; "
             "most are not software companies, so this is a slow trickle "
             "beside the boards.", ""]
    found = [(r["name"], r) for _, r in rows if r.get("engineering")]
    if not found:
        vac = sum(r.get("vacancies") or 0 for _, r in rows)
        lines += [f"Nothing in a scored family today. {vac} vacanc"
                  f"{'y' if vac == 1 else 'ies'} seen across "
                  f"{len(rows)} compan{'y' if len(rows) == 1 else 'ies'}.", ""]
        return lines + _look_yourself(rows)
    for name, rec in found:
        lines.append(f"**{name}** - {rec['host']}")
        for r in rec["engineering"]:
            lines.append(f"- {r['score']}/6 · [{r['title']}]({r['url']}) · {r['why']}")
        lines.append("")
    return lines + _look_yourself(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=DEFAULT_COUNT,
                    help=f"companies this run (default {DEFAULT_COUNT})")
    ap.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--unreadable", action="store_true",
                    help="hosts the watcher could not read, to check by hand "
                         "by hand (today's batch; --all-days for every one)")
    ap.add_argument("--all-days", action="store_true",
                    help="with --unreadable: every company walked so far")
    ap.add_argument("--today", action="store_true",
                    help="the companies checked today and how each came out, "
                         "without walking any more")
    ap.add_argument("--found", action="store_true")
    ap.add_argument("--recheck", metavar="KVK")
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--order", choices=("bottom", "tech", "amsterdam"),
                    default="bottom",
                    help="bottom (default): reverse alphabetical, covering "
                         "every sponsor. tech: front-loads the ~1,151 names "
                         "that look like software employers - a way to order a "
                         "long sweep, NOT a filter; he asked for everything.")
    ap.add_argument("--minutes", type=float,
                    help="walk until this many minutes have passed, ignoring "
                         "--count. State is saved after every company, so a "
                         "long sweep can be stopped and resumed freely.")
    a = ap.parse_args()

    reg = register()
    sponsors = reg["sponsors"]
    state = load_state()

    if a.reset:
        save_state({"cursor": 0, "checked": {}})
        print("walk reset to the bottom of the register")
        return 0

    if a.unreadable:
        rows = ([(k, v) for k, v in (state.get("checked") or {}).items()]
                if a.all_days else today_rows(state))
        cant, maybe = unreadable(rows), maybe_hidden(rows)
        if not cant and not maybe:
            print("nothing unreadable in that batch")
            return 0
        if cant:
            print(f"COULD NOT READ ({len(cant)}) - open these yourself:")
            for name, host, why in cant:
                print(f"  https://{host:38} {name[:38]:38} {why}")
        if maybe:
            print(f"\nNO VACANCY URLS ({len(maybe)}) - often JS-rendered, "
                  "may still be hiring:")
            for name, host, why in maybe:
                print(f"  https://{host:38} {name[:38]:38}")
        return 0

    if a.today:
        rows = today_rows(state)
        if not rows:
            print("nothing walked today yet")
            return 0
        for kvk, rec in rows:
            eng = rec.get("engineering") or []
            print(f"{rec['name'][:48]:48} {rec['outcome']:13} "
                  f"{rec.get('host') or '-':34} "
                  f"vac {rec.get('vacancies', 0):>3}"
                  + (f"  <- {len(eng)} in his families" if eng else ""))
            for r in eng:
                print(f"    {r['score']}/6  {r['title']}  {r['url']}")
            # One sample URL per company that reported vacancies, so a count
            # that looks wrong can be judged here instead of re-fetching the
            # sitemap. A big number at a staffing agency is the common case.
            if rec.get("vacancies") and not eng:
                for u in (rec.get("samples") or [])[:1]:
                    print(f"      e.g. {u}")
        hits = sum(len(r.get("engineering") or []) for _, r in rows)
        vac = sum(r.get("vacancies") or 0 for _, r in rows)
        print(f"\n{len(rows)} companies today, {vac} vacancies seen, "
              f"{hits} in his families.")
        return 0

    if a.status:
        done = len(state["checked"])
        tally = {}
        for rec in state["checked"].values():
            tally[rec["outcome"]] = tally.get(rec["outcome"], 0) + 1
        print(f"{done} of {len(sponsors)} checked, from the bottom "
              f"({done / len(sponsors) * 100:.1f}%)")
        if done:
            nxt = sponsors[len(sponsors) - 1 - state["cursor"]]["name"]
            print(f"next up: {nxt}")
        for k, v in sorted(tally.items(), key=lambda x: -x[1]):
            print(f"  {v:>5}  {k}")
        hits = sum(len(r["engineering"]) for r in state["checked"].values())
        print(f"  {hits:>5}  roles in a scored family, at "
              f"{sum(1 for r in state['checked'].values() if r['engineering'])} "
              f"compan(y/ies)")
        return 0

    if a.found:
        any_found = False
        for kvk, rec in state["checked"].items():
            if not rec["engineering"]:
                continue
            any_found = True
            print(f"\n{rec['name']}  [{rec['host']}]  kvk {kvk}")
            for r in rec["engineering"]:
                print(f"  {r['score']}/6  {r['title']}")
                print(f"        {r['url']}")
        if not any_found:
            print("nothing yet. `register_walk.py` checks the next ten.")
        return 0

    rules = json.load(open(configs.path("boards.json")))["match"]
    sc = scoring.rules()
    # With a time budget, take everything remaining and let the clock stop it.
    want = len(sponsors) if a.minutes else a.count
    deadline = (time.monotonic() + a.minutes * 60) if a.minutes else None

    if a.recheck:
        state["checked"].pop(a.recheck, None)
        todo = [c for c in sponsors if c.get("kvk") == a.recheck]
        if not todo:
            print(f"kvk {a.recheck} is not in the register", file=sys.stderr)
            return 1
    else:
        # Delegate to select(), which section() already uses. This used to be a
        # second copy of the same logic, and on 2026-11-20 that cost a run: the
        # copy knew "tech" and fell through to the bottom of the register for
        # anything else, so a brand-new `--order amsterdam` parsed fine and
        # then silently walked fifteen Y-names. One ordering, one place.
        todo, state["cursor"] = select(state, sponsors, want, a.order)

    if not todo:
        print("the whole register has been walked.")
        return 0

    found_any = []
    for company in todo:
        if deadline and time.monotonic() > deadline:
            print(f"\n-- {a.minutes:g} minute budget reached; "
                  f"stopping cleanly. Run again to carry on.")
            break
        rec = check(company, a.delay, rules, sc)
        state["checked"][company.get("kvk") or company["name"]] = rec
        mark = {"found": "+", "blocked": "x"}.get(rec["outcome"], " ")
        print(f"{mark} {company['name'][:52]:<52} {rec['outcome']}"
              + (f", {rec['vacancies']} vacancies" if rec["vacancies"] else "")
              + (f", {len(rec['engineering'])} for him" if rec["engineering"] else ""))
        for r in rec["engineering"]:
            print(f"      {r['score']}/6  {r['title']}  {r['url']}")
            found_any.append((company["name"], r))
        save_state(state)       # after each company, so a stop loses nothing

    done = len(state["checked"])
    print(f"\n{done} of {len(sponsors)} checked. "
          f"{len(found_any)} role(s) in his families this run.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
