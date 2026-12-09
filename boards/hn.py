#!/usr/bin/env python3
"""Hacker News "Ask HN: Who is hiring?" - the monthly thread, filtered.

He asked (2026-11-17) for the latest "we're hiring" posts off Twitter and
LinkedIn. Neither is possible: both robots.txt files end in

    User-agent: *
    Disallow: /

and LinkedIn's opens by saying automated access without written permission is
prohibited. Bluesky's public API, the obvious third choice, answers 403 to a
scripted client. This is the one hiring feed that IS ours to read: the
official HN search API, documented at https://hn.algolia.com/api, no key, no
auth, and no robots.txt on the host at all (checked 2026-11-17, HTTP 404).

    python3 -I hn.py                 # what this month's thread has for him
    python3 -I hn.py --thread 50338728
    python3 -I hn.py --raw           # every top-level post, unfiltered

What it does NOT do, on purpose: queue anything for drafting. A board posting
has an apply page; an HN post almost always says "email jobs@company.com",
and his standing rule is that he writes every email himself. So these reach
the report with a permalink and stop there.

The posts follow a pipe convention set by the thread's own instructions:

    Company | Role | Location | Onsite/Remote | Visa | url

Loosely, though - the company sometimes puts a URL second, the location
sometimes lands fourth, and plenty of posts use a newline instead of a pipe.
So the segments of the opening are all handed to watch.py's own location
matcher as candidates, and its own title rules decide whether the role is one
of his. Nothing here re-implements either.
"""
import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import configs
import providers

HERE = os.path.dirname(os.path.abspath(__file__))
SEARCH = "https://hn.algolia.com/api/v1/search_by_date"
ITEM = "https://hn.algolia.com/api/v1/items/{}"
PERMALINK = "https://news.ycombinator.com/item?id={}"
# The thread author. Both monthly threads come from this account, so the title
# still has to be checked - "Who WANTS TO BE hired" is candidates, not jobs.
AUTHOR = "whoishiring"
# How much of a post counts as its headline. The convention puts company,
# role and location in the first line; past that it is prose about the
# product, and a city named there is usually where the company is from rather
# than where the job is.
HEADLINE_CHARS = 400
# A location segment is short: "Amsterdam, The Netherlands", "REMOTE (EU)".
# Anything longer is prose that happens to sit between two pipes, and offering
# it as a location candidate is how Curiosity - a Munich company hiring in
# TOULOUSE - came back as a Munich role: the matcher found "munich" in a
# sentence about the company. Only short segments are offered as places.
LOCATION_CHARS = 60
# Posts from people looking FOR work. They turn up in the hiring thread every
# month, and one got through as a company called "Location: Andalucía, Spain
# Remote: Yes - Willing". A seeker's post is unmistakable in its own words.
SEEKER = re.compile(
    r"willing to relocate|\br[eé]sum[eé]\b|\bremote\s*:\s*(yes|no)\b"
    r"|\blocation\s*:|seeking\s+(a\s+|an\s+|new\s+)?(role|position|job)"
    r"|\bmy\s+(cv|resume|portfolio)\b", re.I)


def _get(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": providers.UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


def latest_thread():
    """(story_id, title) of the newest "Who is hiring?" thread, or (None, why)."""
    url = SEARCH + "?" + urllib.parse.urlencode({
        "tags": f"story,author_{AUTHOR}", "hitsPerPage": 10})
    hits = (_get(url) or {}).get("hits") or []
    for h in hits:
        title = (h.get("title") or "").lower()
        if "who is hiring" in title and "wants to be hired" not in title:
            return h.get("objectID"), h.get("title")
    return None, "no 'Who is hiring?' thread in the last 10 posts by " + AUTHOR


def _segments(flat):
    """The opening of a post, split on its pipes."""
    head = flat[:HEADLINE_CHARS]
    parts = [p.strip(" -–—\t") for p in re.split(r"[|\n]", head)]
    return [p for p in parts if p]


def _place_candidates(segments):
    """The segments short enough to be a location rather than a sentence."""
    return [s for s in segments if len(s) <= LOCATION_CHARS]


def _company(segments):
    """The employer: the first segment, less any URL or boilerplate.

    The convention puts the company first and it is the one part almost every
    post gets right. A segment that is only a URL is skipped, since a handful
    lead with the link.
    """
    for seg in segments[:2]:
        name = re.sub(r"https?://\S+", "", seg).strip(" |-")
        name = re.sub(r"\s*\((?:https?://)?[^)]*\)\s*", " ", name).strip()
        name = re.sub(r"\s+", " ", name)
        if name and not re.fullmatch(r"[\W_]+", name):
            return name[:60]
    return None


TITLE_CHARS = 110


def _title(segments, company):
    """The short parts of the opening that aren't the company.

    Two things this must not do, both learned from the report it produced:

      - carry prose. Joining everything gave Encube a "role" of "ML Engineer,
        ML Ops Engineer | Stockholm | ONSITE | Full-time Encube is a platform
        where hardware teams look at their 3D designs..." - so the short
        segments only, which is where the role actually is;
      - contain a pipe. The new-roles section is a markdown table, and the
        pipes went straight through it and split one row into nine cells.

    Keeping every short segment rather than guessing which one is the role
    means `title_none` still gets to veto an account-executive post whose
    role word sits somewhere odd.
    """
    rest = [s for s in _place_candidates(segments) if s != company]
    joined = " - ".join(rest)
    joined = re.sub(r"https?://\S+", " ", joined)
    joined = joined.replace("|", "/")
    joined = re.sub(r"\s+", " ", joined).strip()
    if len(joined) <= TITLE_CHARS:
        return joined
    # Cut at a word, not mid-syllable: the first render ended a title on
    # "Full-ti".
    cut = joined[:TITLE_CHARS].rsplit(" ", 1)[0]
    return (cut or joined[:TITLE_CHARS]).rstrip(" -,/") + "..."


def harvest(thread=None, raw=False):
    """(jobs, notes), each job in providers' normalised shape.

    The jobs are NOT filtered here: watch.py applies his title rules and its
    own location matcher, exactly as it does for jobthing and startupmap.
    """
    notes = []
    title = None
    if not thread:
        try:
            thread, title = latest_thread()
        except Exception as e:
            return [], [f"HN: thread list unreachable ({type(e).__name__}: {e})"]
        if not thread:
            return [], [f"HN: {title}"]

    try:
        item = _get(ITEM.format(thread))
    except Exception as e:
        return [], [f"HN: thread {thread} unreachable ({type(e).__name__}: {e})"]

    kids = item.get("children") or []
    jobs, seekers = [], 0
    for kid in kids:
        if kid.get("author") == AUTHOR and not kid.get("text"):
            continue
        flat = providers.plain(kid.get("text"))
        if not flat:
            continue                      # deleted or dead post
        if SEEKER.search(flat[:HEADLINE_CHARS]):
            seekers += 1
            continue
        segments = _segments(flat)
        company = _company(segments)
        if not company:
            continue
        remote = bool(re.search(r"\bremote\b", flat[:HEADLINE_CHARS], re.I))
        jobs.append({
            "id": f"hn:{kid.get('id')}",
            "title": _title(segments, company),
            "company": company,
            "primary": _place_candidates(segments),
            "secondary": [],
            "remote": remote,
            "url": PERMALINK.format(kid.get("id")),
            "listed": True,
            "text": flat,
            "posted": kid.get("created_at"),
        })
    notes.append(f"HN: {len(jobs)} post(s) in {title or 'thread ' + str(thread)}"
                 + (f"; {seekers} looking for work, skipped" if seekers else ""))
    return jobs, notes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--thread", help="a story id, instead of this month's")
    ap.add_argument("--raw", action="store_true",
                    help="every post, without the title or place rules")
    a = ap.parse_args()

    jobs, notes = harvest(thread=a.thread)
    for n in notes:
        print(n)
    if not jobs:
        return 1

    if a.raw:
        for j in jobs:
            print(f"\n  {j['company']} | {j['title'][:90]}")
            print(f"    {j['url']}")
        return 0

    # Mirror what watch.py will do, so the CLI and the report agree.
    import watch as w
    rules = json.load(open(configs.path("boards.json")))["match"]
    board = {"slug": "hn", "hq_is_amsterdam": False}
    kept = 0
    for j in jobs:
        if not w.is_engineering(j, rules):
            continue
        matched, tier, place = w.place_match(j, board, rules)
        if not matched:
            continue
        kept += 1
        print(f"\n  {j['company']}")
        print(f"    {j['title'][:100]}")
        print(f"    {matched} ({tier}) | {j['url']}")
    print(f"\n{kept} of {len(jobs)} post(s) match your roles and places.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
