#!/usr/bin/env python3
"""Career pages of companies that use no ATS we can read.

boards.json covers companies on Ashby, Greenhouse or Lever. jobthing.nl covers
companies that pay to be aggregated. This covers the third kind: a company with
its own careers site - Booking.com, Picnic, Mediahuis, TomTom - where the thing
that matters is **the day a role appears**. They're polled every morning even
when they have nothing open, which is the whole point: a company with zero
Amsterdam roles today is exactly the one worth watching.

Every source in pages.json records the robots.txt check that permits it, with
the date. Don't add a source without one.

Three kinds of source:

  "json"    an endpoint that returns the listings. Polled.
  "sitemap" the site's own sitemap lists every vacancy, with a lastmod and the
            job title in the URL slug. One request, no JavaScript - this works
            even on a site whose pages are JS-rendered, which is what makes it
            the most useful kind. See THE HIDDEN-ROLE PATTERN below.
  "browser" the roles exist only after JavaScript runs AND there is no sitemap.
            Reported as needing a person with a browser, and never fetched. A
            careers page that looks empty to a scraper is not the same as a
            company with no openings, and pretending otherwise would be worse
            than saying nothing.

THE HIDDEN-ROLE PATTERN, which is the reason this module matters most.
It was worked out from a real case: an interview for a role on no aggregator at
all - near-zero competition, because the developers who watch the usual boards
never saw it. Reconstructing how it could have been found took 71 seconds, and
every step is mechanical:

  1. A company's corporate /jobs page is often a HUB, not a job list.
     mediahuis.com/en/jobs only links out to per-country job sites.
  2. The roles live on a SEPARATE RECRUITMENT DOMAIN. Dutch employers use
     werkenbij<company>.nl almost as a convention; others use jobs.<domain>,
     careers.<domain> or vacatures.<domain>. Follow redirects: werkenbijschiphol.nl
     lands on schipholcareers.nl.
  3. Read that domain's robots.txt. It usually permits crawling AND declares a
     sitemap. Probed 2026-11-13: werkenbijabnamro.nl, schipholcareers.nl,
     backbase.com, wetransfer.com and mews.com all do. werkenbijns.nl is
     Disallow: / and is therefore out.
  4. The sitemap gives every vacancy URL with a lastmod, and the slug carries
     the title - so you can filter without fetching a single posting.
  5. The postings carry JSON-LD JobPosting, the same shape jobthing.py parses.

The reason this matters is step 1: the role is invisible to aggregators because
the company never syndicates it, not because it is obscure. That is exactly the
kind of role worth applying to first.

  python3 -I pages.py           # poll the json sources
  python3 -I pages.py --list    # what's configured, and what each one needs
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import configs
import providers

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = configs.path("pages.json")
DEFAULT_DELAY = 5.0
# What a careers host that declares no Crawl-delay of its own gets. These are
# company websites rather than APIs, and a run reads a few hundred URLs across
# ten of them, so a second apiece is courteous. DEFAULT_DELAY above is no
# longer the blanket value - it stands as the explicit per-source override, and
# a source whose robots.txt asks for 5s still waits 5s. Measured 2026-11-25:
# the careers-page pass was 89s of a morning run, nearly all of it sleeping.
HOST_DELAY_FALLBACK = 1.0


def _delay(src, url=None):
    """Seconds between requests to this source: what the source config says,
    else what the host's own robots.txt asks for."""
    if src.get("delay") is not None:
        return float(src["delay"])
    return providers.crawl_delay(url or src.get("url") or "",
                                 default=HOST_DELAY_FALLBACK)
# A sitemap index can list dozens; the vacancy one is ranked first.
MAX_CHILD_SITEMAPS = 3


def config():
    try:
        with open(CONFIG) as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        return {"sources": [], "_error": str(e)}


def searched_places():
    """The place keys from boards.json's match.places, or None if unreadable.

    A careers page serves one country. He paused the Dutch ones on 2026-12-01
    ("Pause the Dutch ones"), having just asked why a Spain-only report still
    carried IND sponsor companies - this is the same complaint one size up: the
    nine Dutch pages were 58 seconds a run, the second-longest phase, for roles
    the place rules drop anyway.
    """
    try:
        import score
        return set(score.places()) or None
    except Exception:
        return None


def wanted(src, places=None):
    """Is this source's place one he is searching?

    A source with no `place` is read as `nl`, which every source was before
    Spain. None/empty places means "can't tell", and then nothing is skipped.
    """
    places = searched_places() if places is None else places
    if not places:
        return True
    return (src.get("place") or "nl") in places


def _get(url, timeout=30):
    req = urllib.request.Request(
        url, headers={"User-Agent": providers.UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _places():
    """boards.json's ranked places, for reading a city out of a URL."""
    try:
        cfg = json.load(open(configs.path("boards.json")))
        return (cfg.get("match") or {}).get("places") or {}
    except Exception:
        return {}


def _get_text(url, timeout=30):
    """Raw text, for a sitemap - which is XML, not JSON."""
    req = urllib.request.Request(
        url, headers={"User-Agent": providers.UA,
                      "Accept": "application/xml, text/xml, */*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _dig(doc, path):
    for part in (path or "").split("."):
        if not part:
            continue
        if isinstance(doc, dict):
            doc = doc.get(part)
        else:
            return None
    return doc


def _row(src, raw):
    """One listing in watch.py's job shape."""
    f = src.get("fields") or {}
    get = lambda key: (raw.get(f[key]) if f.get(key) in raw else None)
    ident = get("id") or get("url") or get("title")
    places = []
    for place in (get("location"), get("city"), get("country")):
        if place and place not in places:
            places.append(place)
    url = get("url")
    if url and src.get("url_template") and get("id"):
        url = src["url_template"].format(id=get("id"))
    return {
        "id": f"pages:{src['name'].lower()}:{ident}",
        "title": (get("title") or "").strip(),
        "primary": places,
        "secondary": [],
        "remote": "remote" in " ".join(places).lower(),
        "url": url,
        "listed": True,
        "company": src["name"],
        "posted": (get("posted") or "")[:10] or None,
    }


_LOC = re.compile(r"<loc>\s*(.*?)\s*</loc>", re.S | re.I)
_URL_BLOCK = re.compile(r"<url>(.*?)</url>", re.S | re.I)
_LASTMOD = re.compile(r"<lastmod>\s*(.*?)\s*</lastmod>", re.S | re.I)
# Vacancy slugs start with the ATS's own id: "382319-senior-fullstack-developer".
_LEADING_ID = re.compile(r"^\d+[-_]")


def title_from_slug(url):
    """"382319-senior-fullstack-developer" -> "Senior Fullstack Developer".

    The slug is the whole reason this kind is cheap: no posting has to be
    fetched to know whether a role is worth looking at.
    """
    slug = urllib.parse.unquote(url.rstrip("/").rsplit("/", 1)[-1])
    slug = _LEADING_ID.sub("", slug)
    # Glovo ends every slug with its applicant-tracking id: "...-in-barcelona-
    # jid-744000161830599". Left in, the must-apply list reads "Backend
    # Engineer They She He In Barcelona Jid 744000161830599". The city is
    # already read out of the path by location_from_path, so drop the tail from
    # "-jid-" on. Anchored at the end and requiring the digits, so a role that
    # merely contains those letters keeps its title.
    slug = re.sub(r"[-_]jid[-_]\d+$", "", slug, flags=re.I)
    words = [w for w in re.split(r"[-_+]+", slug) if w]
    return " ".join(w if w.isupper() else w.capitalize() for w in words).strip()


def sitemap_index_children(xml, src):
    """Child sitemaps worth following, best first.

    A <sitemapindex> lists further sitemaps instead of pages. Prefer the ones
    whose own URL hints at vacancies, so one fetch usually suffices.
    """
    if "<sitemapindex" not in xml.lower():
        return []
    locs = _LOC.findall(xml) or []
    keep = (src.get("path_contains") or "").strip("/").lower()
    # ABN AMRO names its child "sitemap.vacancy.xml" - singular. Missing that
    # spelling cost 140 vacancies, so list them generously.
    hints = [h for h in (keep, "vacancy", "vacancies", "vacature", "vacatures",
                         "job", "career", "opening") if h]
    ranked = sorted(locs, key=lambda u: next(
        (i for i, h in enumerate(hints) if h in u.lower()), len(hints)))
    return ranked


def location_from_path(url, places):
    """A city named in the URL itself, or None.

    Optiver's slugs are /join-us/jobs/<team>/<city>/<role>/, and most of its
    232 roles are Shanghai, London, Sydney or Chicago. Calling those
    "Netherlands" because the company is Amsterdam-based would be simply
    false, so where the URL says the city, the URL wins.

    A city also counts when it is a word INSIDE a segment rather than a segment
    of its own, which is how Glovo writes them:
    /job/backend-engineer-they-she-he-in-barcelona-jid-744000161830599/. Of its
    188 vacancies, 71 are in his cities - 43 Barcelona, 15 Warsaw, 13 Madrid -
    and matching whole segments only would have read every one of them as no
    city at all. Words, not substrings: "madrid" must not be found inside some
    longer word, and splitting on "-" is what keeps that honest.
    """
    tokens = set()
    for segment in url.split("/"):
        if not segment:
            continue
        tokens.add(segment.lower())
        tokens.update(part for part in segment.lower().split("-") if part)
    for spec in (places or {}).values():
        for city in spec.get("cities") or []:
            if city.lower() in tokens:
                return city.capitalize()
    return None


def sitemap_rows(src, xml, places=None):
    """Vacancy rows from a sitemap, in watch.py's job shape."""
    keep = (src.get("path_contains") or "/vacatures/").lower()
    where = src.get("location") or "Netherlands"
    by_path = bool(src.get("location_from_path"))
    rows, seen = [], set()
    for block in _URL_BLOCK.findall(xml) or []:
        loc = _LOC.search(block)
        if not loc:
            continue
        url = loc.group(1)
        if keep not in url.lower() or url.rstrip("/").lower().endswith(
                keep.strip("/")):
            continue            # the index page itself, not a vacancy
        if url in seen:
            continue
        seen.add(url)
        title = title_from_slug(url)
        if not title:
            continue
        mod = _LASTMOD.search(block)
        # The sitemap usually gives no city, so claim only the country the site
        # covers. Under-claiming costs a point of score; over-claiming would
        # put a role on the must-apply list that isn't in Amsterdam. Where the
        # URL does name a city, use it - and for a site whose roles are mostly
        # abroad, a city the matcher doesn't recognise correctly drops the row.
        found = location_from_path(url, places) if by_path else None
        rows.append({
            "id": f"pages:{src['name'].lower()}:{url}",
            "title": title,
            "primary": [found or ("" if by_path else where)],
            "secondary": [],
            "remote": False,
            "url": url,
            "listed": True,
            "company": src["name"],
            "posted": (mod.group(1)[:10] if mod else None),
        })
    return rows


def hand_check(path=None):
    """Companies a PERSON should open themselves, because we cannot read them.

    These are not `_blocked` - that list is sites we must not fetch. These are
    sites we are allowed to read and simply cannot: no vacancy paths in the
    sitemap, or no domain found at all. Keep the two apart; they mean opposite
    things, and conflating them would either hide a real lead or fetch a site
    that asked not to be.

    They live in the config rather than in the register walk's state because
    that state is keyed to the day a company was walked, and this list should
    show in the report every morning until it is dealt with.

    `path` overrides the config file, for a test with its own list.
    """
    try:
        return json.load(open(path or CONFIG)).get("_hand_check") or []
    except (OSError, ValueError):
        return []


def harvest(verbose=False):
    """(jobs, notes, needs_browser). Polls every json source in pages.json."""
    cfg = config()
    jobs, notes, browser = [], [], []
    if cfg.get("_error"):
        return [], [f"pages.json unreadable: {cfg['_error']}"], []

    places = searched_places()
    paused = [s["name"] for s in cfg.get("sources", [])
              if not wanted(s, places)]
    if paused:
        notes.append(f"paused, not in a place he is searching: "
                     f"{', '.join(sorted(paused))}")
    for src in cfg.get("sources", []):
        if not wanted(src, places):
            continue
        if not src.get("robots"):
            notes.append(f"{src.get('name', '?')}: skipped, no robots.txt check "
                         f"recorded in pages.json")
            continue
        if src.get("kind") == "browser":
            browser.append(src)
            continue

        if src.get("kind") == "sitemap":
            try:
                xml = _get_text(src["url"])
            except Exception as e:
                notes.append(f"{src['name']}: {type(e).__name__} fetching its sitemap")
                continue
            # A sitemap index points at further sitemaps rather than listing
            # pages. ABN AMRO serves one, and reading it as a flat sitemap
            # found nothing at all.
            children = sitemap_index_children(xml, src)
            found = sitemap_rows(src, xml, places=_places())
            for child in children[:MAX_CHILD_SITEMAPS]:
                time.sleep(_delay(src, child))
                try:
                    found += sitemap_rows(src, _get_text(child), places=_places())
                except Exception as e:
                    notes.append(f"{src['name']}: {type(e).__name__} on {child}")
            if children:
                notes.append(f"{src['name']}: followed {min(len(children), MAX_CHILD_SITEMAPS)}"
                             f" of {len(children)} child sitemap(s)")
            jobs.extend(found)
            notes.append(f"{src['name']}: {len(found)} vacancy URL(s) from its sitemap")
            if verbose:
                for r in found:
                    print(f"  {r['company']}: {r['title']} - {r['url']}")
            time.sleep(_delay(src))
            continue

        delay = _delay(src)
        got = 0
        for page in range(1, int(src.get("pages", 1)) + 1):
            url = src["url"].replace("{page}", str(page))
            try:
                doc = _get(url)
            except Exception as e:
                notes.append(f"{src['name']}: {type(e).__name__} on page {page}")
                break
            listings = _dig(doc, src.get("jobs_path", "jobs")) or []
            if not listings:
                break
            for raw in listings:
                row = _row(src, raw.get("data", raw) if isinstance(raw, dict) else {})
                if row["title"]:
                    jobs.append(row)
                    got += 1
            time.sleep(delay)
        notes.append(f"{src['name']}: {got} listing(s) read")
        if verbose:
            for r in jobs[-got:] if got else []:
                print(f"  {r['company']}: {r['title']} - {', '.join(r['primary'])}")
    return jobs, notes, browser


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()

    cfg = config()
    if a.list:
        for src in cfg.get("sources", []):
            kind = src.get("kind")
            print(f"\n{src['name']}  [{kind}]  {src.get('url', '')}")
            print(f"  robots: {src.get('robots', 'NONE RECORDED - will be skipped')}")
            print(f"  place:  {src.get('place') or 'nl'}"
                  f"{'' if wanted(src) else '  (PAUSED: not a place he is searching)'}")
            if src.get("note"):
                print(f"  note:   {src['note']}")
        for b in cfg.get("_blocked", []):
            print(f"\n{b['host']}  [not allowed]\n  {b['why']}")
        return 0

    jobs, notes, browser = harvest(verbose=True)
    print()
    for n in notes:
        print(n)
    for src in browser:
        print(f"{src['name']}: needs the browser pane - {src.get('note', '')}")
    print(f"\n{len(jobs)} listing(s) from the polled sources.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
