#!/usr/bin/env python3
"""jobthing.nl - an aggregator, so one source covering many companies.

Unlike Ashby/Greenhouse/Lever, this is not one board per company: the whole
site is the search space, and postings carry schema.org JobPosting JSON-LD with
title, employer, city, salary band and expiry. That makes it the one source
here that reaches companies with no public ATS board at all.

robots.txt (checked 2026-11-10) allows `/` and the sitemaps, and disallows the
query-string search (`/jobs?`, `/*?page=`) plus account paths. So discovery goes
through the sitemap, never the search page:

  https://jobthing.nl/sitemap/jobs.xml   ~4,300 URLs, each with <lastmod>

A full pass is 4,300 requests at providers.DELAY_SECONDS, which is over an hour.
The sitemap's lastmod makes that unnecessary: only ~100 postings change on a
normal day, so after the first run this costs about two minutes. state/
jobthing.json holds the cursor.

  python3 -I jobthing.py                  # new/changed since the cursor
  python3 -I jobthing.py --since-days 7   # ignore the cursor, look back 7 days
  python3 -I jobthing.py --max 40         # bound a run
  python3 -I jobthing.py --seconds 120    # bound a run by the clock instead
  python3 -I jobthing.py --url <url>      # parse one posting, for debugging

Find-and-report only: it never applies to anything.
"""
import argparse
import html
import json
import os
import re
import sys
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import providers

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "state", "jobthing.json")
SITEMAP = "https://jobthing.nl/sitemap/jobs.xml"
# A first run with no cursor looks back this far rather than fetching 4,300 pages.
FIRST_RUN_DAYS = 7
DEFAULT_MAX = 150
# Postings fetched at a time. TWO, measured on 2026-11-26 over the same 146
# postings each way:
#   1 worker   166s, 0 of 148 failed (two runs that day, both clean)
#   2 workers   90s, 6 of 146 failed
#   4 workers   49s, 56 of 146 failed
# Four looks like a 3.4x speedup and is nothing of the kind: it is fast because
# jobthing.nl refuses more than a third of the requests. Two is a real 1.8x,
# and the handful it does lose now come back tomorrow rather than being skipped
# (see the cursor comment in harvest). --jobthing-workers 1 is the old
# strictly-sequential behaviour if the site ever objects to even this.
DEFAULT_WORKERS = 2


# A posting page answers in about a quarter of a second when the site is happy.
# If one takes much longer than this, the site is throttling us and waiting on
# it is both rude and pointless.
PAGE_TIMEOUT = 15
SITEMAP_TIMEOUT = 60


def _get(url, accept="text/html", timeout=PAGE_TIMEOUT):
    req = urllib.request.Request(
        url, headers={"User-Agent": providers.UA, "Accept": accept})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_state(d):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=2)
    os.replace(tmp, STATE)


def _when(text):
    try:
        return datetime.fromisoformat((text or "").replace("Z", "+00:00"))
    except ValueError:
        return None


def sitemap_entries(xml=None):
    """[(url, lastmod datetime|None)] from the jobs sitemap."""
    xml = (xml if xml is not None
           else _get(SITEMAP, "application/xml", SITEMAP_TIMEOUT))
    out = []
    for block in re.findall(r"<url>(.*?)</url>", xml, re.S):
        loc = re.search(r"<loc>([^<]+)</loc>", block)
        if not loc:
            continue
        lm = re.search(r"<lastmod>([^<]+)</lastmod>", block)
        out.append((html.unescape(loc.group(1)).strip(),
                    _when(lm.group(1)) if lm else None))
    return out


def _postings(page):
    """Every JobPosting object in a page's JSON-LD, however it's nested."""
    found = []
    for raw in re.findall(
            r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page, re.S):
        try:
            doc = json.loads(html.unescape(raw.strip()))
        except ValueError:
            continue
        stack = [doc]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                if node.get("@type") == "JobPosting":
                    found.append(node)
                stack.extend(v for v in node.values()
                             if isinstance(v, (dict, list)))
    return found


def _places(job):
    primary, secondary = [], []
    locs = job.get("jobLocation")
    for loc in (locs if isinstance(locs, list) else [locs] if locs else []):
        if not isinstance(loc, dict):
            continue
        addr = loc.get("address")
        for a in (addr if isinstance(addr, list) else [addr] if addr else []):
            if not isinstance(a, dict):
                continue
            for key in ("addressLocality", "addressRegion", "addressCountry"):
                if a.get(key):
                    primary.append(str(a[key]))
    reqs = job.get("applicantLocationRequirements")
    for r in (reqs if isinstance(reqs, list) else [reqs] if reqs else []):
        if isinstance(r, dict) and r.get("name"):
            secondary.append(str(r["name"]))
    return primary, secondary


def _salary(job):
    base = job.get("baseSalary")
    if not isinstance(base, dict):
        return None
    val = base.get("value")
    if not isinstance(val, dict):
        return None
    lo, hi = val.get("minValue"), val.get("maxValue")
    unit = (val.get("unitText") or "").lower()
    cur = base.get("currency") or ""
    if lo and hi:
        return f"{cur} {int(lo):,}-{int(hi):,} / {unit or 'year'}".strip()
    if lo or hi:
        return f"{cur} {int(lo or hi):,} / {unit or 'year'}".strip()
    return None


def normalise(url, page):
    """The first JobPosting on a page, in watch.py's shape, or None.

    Expired postings return None: validThrough in the past means the company
    has stopped taking applications, and drafting for one wastes his time.
    """
    for job in _postings(page):
        primary, secondary = _places(job)
        org = job.get("hiringOrganization")
        company = (org.get("name") if isinstance(org, dict) else None) or "?"
        until = _when(job.get("validThrough"))
        if until and until < datetime.now(timezone.utc):
            return None
        # Keep a slice of the description: it is the only full posting text any
        # source here gives us, and skills.py measures demand from it.
        text = re.sub(r"<[^>]+>", " ", job.get("description") or "")
        text = re.sub(r"\s+", " ", html.unescape(text)).strip()[:3000]
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        ident = slug.split("-", 1)[0]
        remote = "remote" in " ".join(primary + secondary).lower() or \
                 (job.get("jobLocationType") == "TELECOMMUTE")
        return {
            "id": f"jobthing:{ident}",
            "title": (job.get("title") or "").strip(),
            "primary": primary,
            "secondary": secondary,
            "remote": bool(remote),
            "url": url,
            "listed": True,
            "company": company,
            "salary": _salary(job),
            "posted": (job.get("datePosted") or "")[:10] or None,
            "valid_through": (job.get("validThrough") or "")[:10] or None,
            "direct_apply": bool(job.get("directApply")),
            "text": text,
        }
    return None


def _fetch_one(url):
    """One posting's HTML, or None if it didn't answer. Safe to run in a thread."""
    try:
        return _get(url)
    except Exception:
        return None


def _fetch_batch(urls):
    """Fetch these in parallel, results in the order given.

    Plain threads, NOT concurrent.futures: this directory contains queue.py -
    the drafting queue - and sys.path puts the directory first, so
    ThreadPoolExecutor's own `import queue` finds that file instead of the
    standard library's and dies with "module 'queue' has no attribute
    'SimpleQueue'". Renaming queue.py would break the documented
    `python3 -I queue.py --done <url>`, so the threads are built by hand here.
    Anyone reaching for an executor in this package will hit the same wall.
    """
    out = [None] * len(urls)

    def work(i, url):
        out[i] = _fetch_one(url)

    threads = [threading.Thread(target=work, args=(i, u), daemon=True)
               for i, u in enumerate(urls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def harvest(since_days=None, max_pages=DEFAULT_MAX, verbose=False,
            save=True, sitemap_xml=None, max_seconds=None, progress=None,
            workers=None):
    """Fetch postings new or changed since the cursor. (jobs, notes).

    `max_seconds` is a wall-clock budget: whatever is left when it runs out is
    left for the next run, and the cursor only advances over what was actually
    covered. A morning check must never become an hour-long crawl because the
    site got slow.

    Postings are fetched `workers` at a time, in batches taken in order. This
    was the largest phase of the morning check, 166s of 435s on 2026-11-26 -
    150 postings at about 1.1s each, half of it the courtesy pause. Two at a
    time brings it to 90s. See DEFAULT_WORKERS for why not four.

    IN ORDER, and in batches, for a reason that is easy to miss: `due` is
    sorted newest-first and the cursor afterwards advances to the OLDEST
    lastmod among the postings covered, which is only sound if what was
    covered is a prefix of `due`. A free-running pool would finish postings out
    of order, and a run that then hit its budget would move the cursor past
    postings it never read. Waiting for each batch keeps the prefix property
    and costs only the slack between the slowest and fastest member of four.
    """
    started = time.monotonic()
    st = _state()
    cursor = _when(st.get("cursor"))
    if since_days is not None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=since_days)
    elif cursor:
        cutoff = cursor
    else:
        cutoff = datetime.now(timezone.utc) - timedelta(days=FIRST_RUN_DAYS)

    try:
        entries = sitemap_entries(sitemap_xml)
    except Exception as e:
        return [], [f"jobthing sitemap unreachable: {e}"]

    due = [(u, lm) for u, lm in entries if lm and lm > cutoff]
    due.sort(key=lambda x: x[1], reverse=True)
    notes = [f"jobthing: {len(entries)} in sitemap, {len(due)} changed since "
             f"{cutoff.date()}"]
    if len(due) > max_pages:
        notes.append(f"jobthing: capped at {max_pages} this run "
                     f"({len(due) - max_pages} left for the next one)")
        due = due[:max_pages]

    jobs, newest, expired, failed = [], cursor, 0, 0
    stopped_at = first_failure = None
    width = max(1, int(workers or DEFAULT_WORKERS))
    for start in range(0, len(due), width):
        if max_seconds and time.monotonic() - started > max_seconds:
            stopped_at = start
            notes.append(f"jobthing: stopped after {max_seconds}s with "
                         f"{len(due) - start} page(s) still to read")
            break
        if progress and start and start % progress < width:
            print(f"  ...{start}/{len(due)} pages, {len(jobs)} live",
                  file=sys.stderr, flush=True)
        batch = due[start:start + width]
        if width == 1:
            pages = [_fetch_one(batch[0][0])]
        else:
            pages = _fetch_batch([u for u, _lm in batch])
        # jobthing.nl's robots.txt declares no Crawl-delay, so this is the
        # default half-second rather than the flat 1.0s every host used to
        # get. Paid once per batch, between bursts, rather than once per
        # posting - so two requests, then a pause, which measures at about
        # 1.6 a second and is what the site tolerates without refusing any.
        time.sleep(providers.crawl_delay(batch[0][0]))
        for offset, ((url, lm), page) in enumerate(zip(batch, pages)):
            if page is None:
                failed += 1
                if first_failure is None:
                    first_failure = start + offset
                continue
            job = normalise(url, page)
            if job is None:
                expired += 1
                continue
            job["lastmod"] = lm.isoformat()
            jobs.append(job)
            if verbose:
                print(f"  {job['company']}: {job['title']}")
    # Only advance the cursor over the window we actually covered, so a capped
    # or timed-out run doesn't skip what it didn't fetch. `due` is newest first.
    #
    # A posting that DIDN'T ANSWER stops the window too, as of 2026-11-26. It
    # used to be counted and stepped over, which was harmless while sequential
    # fetching never lost one - two runs that day failed on zero of 148. Four
    # at a time, jobthing.nl refused 56 of 146, and every one of those would
    # have been skipped for good, because the cursor moved past a posting that
    # was never read. Now the cursor stops at the first one that failed and
    # tomorrow picks it up again. An EXPIRED posting is different and does not
    # stop the window: nothing was lost, the role is simply gone.
    edge = [i for i in (stopped_at, first_failure) if i is not None]
    covered_window = due if not edge else due[:min(edge)]
    if covered_window:
        covered = min(lm for _u, lm in covered_window)
        newest = covered if not cursor or covered > cursor else cursor
    if expired:
        notes.append(f"jobthing: {expired} expired posting(s) skipped")
    if failed:
        notes.append(f"jobthing: {failed} page(s) didn't answer, so the cursor "
                     f"stops before the first of them and they are read again "
                     f"on the next run")
    if save and newest:
        _save_state({"cursor": newest.isoformat(),
                     "last_run": datetime.now(timezone.utc).isoformat(
                         timespec="seconds"),
                     "sitemap_size": len(entries)})
    return jobs, notes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since-days", type=int)
    ap.add_argument("--max", type=int, default=DEFAULT_MAX)
    ap.add_argument("--seconds", type=int, help="wall-clock budget")
    ap.add_argument("--url")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    if a.url:
        job = normalise(a.url, _get(a.url))
        print(json.dumps(job, indent=2) if job
              else "no live JobPosting on that page (expired, or not a posting)")
        return 0

    jobs, notes = harvest(since_days=a.since_days, max_pages=a.max,
                          verbose=True, save=not a.dry_run,
                          max_seconds=a.seconds, progress=25)
    for n in notes:
        print(n)
    print(f"{len(jobs)} live posting(s) parsed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
