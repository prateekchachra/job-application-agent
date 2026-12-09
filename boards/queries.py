#!/usr/bin/env python3
"""His four standing title searches, run over everything open.

There is no search box to type these into. Neither Ashby nor Greenhouse has a
cross-company search - each board serves one company per request - which is the
whole reason boards.json exists as "the search space". What does exist, every
morning, is the full set of postings the run has already fetched: 39 boards,
jobthing.nl and the careers pages. These searches run over that, which reaches
the same place by a different road.

The queries live in boards.json under "score"."queries". Matching is on the
title alone, after folding punctuation and the word "fullstack" away, so
"Senior Fullstack Engineer", "Senior Full-Stack Engineer" and "Senior full
stack engineer" all answer to one query. Blocked roles are left out: a search
that keeps offering him companies that can't sponsor him is noise.

A query's words must all appear, in any order, rather than as a phrase - which
is how a job site behaves, and it matters here. "senior frontend" as a phrase
found nothing at all, while ClickHouse's "Senior Software Engineer (Typescript
/ FrontEnd) - AI/ML" is the closest role on the whole board. The cost is the
odd false positive from two words that happen to co-occur; that is much the
cheaper mistake.

A role can answer more than one query - a senior full-stack post matches both
"full stack" and "senior fullstack" - and that's deliberate. These are the
searches he would run by hand, not a partition of the day's postings.

  python3 -I queries.py                      # over the last run's postings
  python3 -I queries.py --query "react native"
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import configs

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "state", "current.json")
DEFAULT_LIMIT = 6

_FULLSTACK = re.compile(r"\bfullstack\b")
# Everything but these becomes a space, so "(FrontEnd)" and "AI/ML" break into
# words while "c++", ".net" and "node.js" survive intact.
_PUNCT = re.compile(r"[^a-z0-9+#.]+")


def words(title):
    """A title as a set of folded words.

    "Senior Software Engineer (Typescript / FrontEnd) - AI/ML" becomes
    {senior, software, engineer, typescript, frontend, ai, ml}.
    """
    text = _PUNCT.sub(" ", (title or "").lower())
    text = _FULLSTACK.sub("full stack", text)
    return {w for w in text.split() if w}


def configured(sc=None):
    if sc is None:
        full = json.load(open(configs.path("boards.json")))
        sc = full.get("score", {})
    return list(sc.get("queries") or [])


def matching(rows, query):
    """Rows whose title answers `query`, best score first."""
    needed = words(query)
    if not needed:
        return []
    hits = [r for r in rows if needed <= words(r.get("title"))]
    hits.sort(key=lambda r: (-((r.get("scored") or {}).get("score") or 0),
                             (r.get("company") or "").lower(),
                             r.get("title") or ""))
    return hits


def section(rows, sc=None, limit=DEFAULT_LIMIT):
    """Report lines for the morning run, or [] if no queries are configured."""
    qs = configured(sc)
    if not qs:
        return []
    out = ["## Your searches", "",
           "The four titles you watch for, over every posting read this run. "
           "Ashby and Greenhouse have no cross-company search, so these run "
           "over what has already been fetched rather than a search box. "
           "Roles behind a visa wall are left out.", ""]
    for q in qs:
        hits = [r for r in matching(rows, q)
                if not (r.get("scored") or {}).get("blocked")]
        out.append(f"**{q}** - {len(hits)} open"
                   if hits else f"**{q}** - nothing open today")
        for r in hits[:limit]:
            s = r.get("scored") or {}
            where = r.get("matched") or "?"
            if r.get("remote"):
                where += ", remote"
            out.append(f"- {s.get('score', '?')}/6 · **{r.get('company')}** - "
                       f"[{r.get('title')}]({r.get('url')}) · {where}")
        if len(hits) > limit:
            out.append(f"- and {len(hits) - limit} more")
        out.append("")
    return out


def stored_rows():
    """Every posting from the last successful fetch of each source."""
    try:
        current = json.load(open(STATE))
    except (OSError, ValueError):
        return []
    rows = []
    for kept in (current or {}).values():
        rows.extend(kept or [])
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--query", action="append",
                    help="run just this one, instead of the configured four")
    ap.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    ap.add_argument("--all", action="store_true",
                    help="include roles blocked for sponsorship")
    a = ap.parse_args()

    import score as scoring
    sc = scoring.rules()
    rows = stored_rows()
    if not rows:
        print("No stored postings. Run watch.py first.")
        return 1

    register = None
    try:
        import sponsors
        register = sponsors.get()
    except Exception as e:                                  # offline is fine
        print(f"_IND register unavailable ({e}); sponsorship unscored._\n")

    for r in rows:
        if "scored" not in r:
            r["scored"] = scoring.score(r.get("title"), r.get("tier"),
                                        company=r.get("company"),
                                        register=register,
                                        sponsor_name=r.get("sponsor_name"),
                                        sc=sc, place=r.get("place"))

    if a.all:
        for r in rows:
            r["scored"]["blocked"] = False

    qs = a.query or configured(sc)
    print("\n".join(section(rows, sc={"queries": qs}, limit=a.limit)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
