#!/usr/bin/env python3
"""Watch job boards for software engineering roles in Amsterdam.

Most of these applicant-tracking systems have no cross-company search: each
serves one company per request. So boards.json IS the search space for those,
and adding a company there is how you widen it. add_board.py helps. jobthing.nl
is the exception - an aggregator, covering companies with no public board at
all - and lives in jobthing.py.

Fetching and per-provider shapes live in providers.py, which also records which
hosts' robots.txt permit this. score.py ranks a posting against the brief, and
sponsors.py says whether a company can sponsor a visa at all. Standard library
only.

Every run ends with a short "must apply" list: the best few still waiting,
drawn from everything currently open rather than only today's new postings, so
a quiet morning still gives him something to do.

Find-and-report only: it never applies to anything.

  python3 -I watch.py                 # new roles, plus today's must-apply list
  python3 -I watch.py --all           # every current match
  python3 -I watch.py --dry-run       # don't write state (pair with --all)
  python3 -I watch.py --no-jobthing   # boards only, skip the aggregator
  python3 -I watch.py --must 10       # cap the must-apply list at ten
  python3 -I watch.py --repeat        # include roles already offered before
"""

import argparse
import contextlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
# python3 -I drops the script's own directory from sys.path, and the docs and the
# scheduled task both use -I. Put it back before importing the sibling module.
sys.path.insert(0, HERE)

import configs

import providers  # noqa: E402  (needs the sys.path line above)
import jobthing    # noqa: E402
import hn          # noqa: E402
import pages       # noqa: E402
import startupmap  # noqa: E402
import wttj  # noqa: E402
import queries     # noqa: E402
import contacts
import register_walk  # noqa: E402
import score as scoring  # noqa: E402
import skills      # noqa: E402
import sponsors   # noqa: E402
import tenure     # noqa: E402

BOARDS = configs.path("boards.json")
STATE_DIR = os.path.join(HERE, "state")
SEEN = os.path.join(STATE_DIR, "seen.json")
# Roles found but not yet drafted. The daily run can't complete Dossier's
# interactive OAuth, so it queues here and the /job-hunt skill drains it.
QUEUE = os.path.join(STATE_DIR, "to-draft.json")
ETAGS = os.path.join(STATE_DIR, "etags.json")
# Every match from the last successful fetch of each board, so a 304 doesn't
# make a board's roles disappear from the day's ranking.
CURRENT = os.path.join(STATE_DIR, "current.json")
REPORT = os.path.join(HERE, "latest-report.md")
# Fifteen a day, on his instruction 2026-11-16: "the 15 companies a day across
# locations ... I need the list to apply to". This is the APPLY list and is a
# different thing from register_walk's fifteen companies a day, which is a
# discovery sweep of the IND register. Merit alone did NOT cover his cities: a
# straight top-30 came out Amsterdam 10, Barcelona 6, Madrid 1, Warsaw 3 and
# Munich 0 while three Munich roles qualified, so must_apply gives each city
# with an eligible role one slot first (cover_cities) and fills the rest by
# rank.
# Raised from 15 to 30 the same day: "make it 30 across all the cities I
# mentioned. I'll apply and update the result."
#
# **AND THEN DROPPED ALTOGETHER, 2026-12-10.** A fixed 30, drawn from
# everything currently open, meant the same roles were served every morning:
# "It's the same list and I've already applied to 99% of them. No need to have
# a fixed number always haha, only the new ones." So there is no target length
# any more. `--must` still caps the list for a day he wants a short one, and
# with no cap the list is however many genuinely new roles qualify, including
# none. The city-coverage rule below only ever mattered because a fixed 30 had
# to be shared out; with no cap it has nothing to do and quietly does nothing.
MUST_APPLY_DEFAULT = None

# Statuses that take a role off the list for good. `assumed_applied` is the
# weakest of them and is recorded separately on purpose: it does not mean he
# told us he applied, it means a tailored resume for that company exists in
# ~/Downloads and he said on 2026-12-10 that he had applied to "99% of them".
# It is deliberately NOT a pipeline stage, so `--pipeline` still shows only
# what he confirmed himself and an inference never counts as an outcome.
RESOLVED_STATUSES = ("drafted", "skipped", "closed", "assumed_applied")


@contextlib.contextmanager
def timed(name, into):
    """Record how long a phase took, so the report can say.

    Added 2026-11-26, after he asked which part was taking so long and got two
    wrong answers in a row. Both came from comparing whole runs against each
    other: the phases were timed with --dry-run, which skips the register walk
    entirely, and a run taken right after the scheduled one looked fast only
    because every ETag was still warm. Per-phase numbers from the same run
    cannot be confounded that way, and they cost nothing to collect.
    """
    start = time.monotonic()
    try:
        yield
    finally:
        into.append((name, time.monotonic() - start))


def timing_note(times):
    """One line of 'phase 12s' pairs, longest first, with the total."""
    if not times:
        return None
    ranked = sorted(times, key=lambda p: -p[1])
    total = sum(t for _, t in times)
    body = " · ".join(f"{name} {secs:.0f}s" for name, secs in ranked)
    return f"timing, longest first: {body} · measured total {total:.0f}s"


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2, sort_keys=True)
    os.replace(tmp, path)


# --- matching --------------------------------------------------------------

_WORD_CACHE = {}


def mentions(text, term):
    """Whole-word match, so "swe" doesn't match "Sweden" and "nl" doesn't match
    "Finland". Both of those produced real false positives."""
    pat = _WORD_CACHE.get(term)
    if pat is None:
        pat = _WORD_CACHE[term] = re.compile(
            r"(?<!\w)" + re.escape(term.strip()) + r"(?!\w)")
    return bool(pat.search(text))


def is_engineering(job, rules):
    title = (job.get("title") or "").lower()
    # title_rescue runs FIRST, and only exists because of forward deployed
    # engineering. He asked for those roles on 2026-12-01, and they are
    # routinely titled with a term title_none drops as pre-sales: "Forward
    # Deployed / Solutions Engineer", "AI Solutions Engineer". Dropping them on
    # the title would have hidden GitLab's "Staff Forward Deployed Engineer",
    # Abacum's Barcelona one and Fever's "AI Engineer (Forward Deployed)".
    #
    # It deliberately does NOT widen title_none itself. A plain "Solutions
    # Engineer" is still pre-sales and still out; what gets through is a title
    # that names forward deployment or AI engineering outright, and then the
    # posting BODY is the verdict - which is this project's standing rule for
    # anything that scores high (see "A SLUG SCORE IS NOT A ROLE" and "THE
    # SCORE CANNOT SEE THE BODY" in CLAUDE.md).
    rescued = any(mentions(title, good)
                  for good in rules.get("title_rescue") or [])
    if not rescued and any(mentions(title, bad) for bad in rules["title_none"]):
        return False
    return rescued or any(mentions(title, good) for good in rules["title_any"])


# A role offering this many alternative places is a regional remote posting,
# not a job in any one of them.
WIDE_OPEN = 3
VAGUE = ("headquarters", "hq", "office", "")


def _places(rules):
    """The ranked places from boards.json. Order decides ties.

    Falls back to the old flat location_any list, read as the Netherlands, so a
    config written before places existed still works.
    """
    configured = rules.get("places")
    if configured:
        return configured
    terms = [t for t in rules.get("location_any", [])
             if t.strip() != "amsterdam"]
    return {"nl": {"label": "Amsterdam", "region_label": "NL-wide",
                   "cities": ["amsterdam"], "region": terms,
                   "needs_sponsor": True}}


def _find(locs, rules):
    """(matched_location, tier, place).

    Every place's cities are tried before any place's region, so a posting
    offering both Amsterdam and Spain is an Amsterdam role, and the order of
    "places" in boards.json settles which city wins.
    """
    places = _places(rules)
    for key, spec in places.items():
        for loc in locs:
            low = loc.lower()
            if any(city in low for city in spec.get("cities") or []):
                return loc, "city", key
    for key, spec in places.items():
        for loc in locs:
            low = loc.lower()
            if any(mentions(low, term) for term in spec.get("region") or []):
                return loc, "country", key
    return None, None, None


def place_match(job, board, rules):
    """(matched_location, tier, place) or (None, None, None).

    tier "city"      - the role itself is in one of the cities he ranked.
    tier "country"   - the role is in that country; city unstated.
    tier "hq"        - a board whose Amsterdam roles say only "Headquarters".
    tier "eu_option" - a wide regional remote role that merely allows one.

    place is a key from boards.json's "match"."places" - "nl" or "es".
    """
    primary = job.get("primary") or []
    secondary = job.get("secondary") or []

    hit, tier, place = _find(primary, rules)
    if hit:
        return hit, tier, place

    hit, tier, place = _find(secondary, rules)
    if hit:
        distinct = len({loc.lower() for loc in secondary})
        return hit, ("eu_option" if distinct >= WIDE_OPEN else tier), place

    if board.get("hq_is_amsterdam"):
        first = (primary[0] if primary else "").strip()
        if first.lower() in VAGUE or not primary:
            # The flag means "this board states its location vaguely"; hq_place
            # says which place that vagueness stands for. Absent, it's the
            # Netherlands, which is what every board carried before Barcelona.
            return first or "Headquarters", "hq", board.get("hq_place") or "nl"
    return None, None, None


def amsterdam_match(job, board, rules):
    """The two-value form, for callers and tests that predate places."""
    hit, tier, _place = place_match(job, board, rules)
    return hit, tier


# --- run -------------------------------------------------------------------

BADGE = {"city": "yes", "hq": "HQ", "country": "NL-wide", "eu_option": "EU-remote"}
ORDER = {"city": 0, "hq": 0, "country": 1, "eu_option": 2}


_CITY_LABELS = None


def city_labels():
    """boards.json's city_labels, cached: warszawa -> Warsaw, münchen -> Munich."""
    global _CITY_LABELS
    if _CITY_LABELS is None:
        try:
            cfg = json.load(open(configs.path("boards.json")))
            _CITY_LABELS = (cfg.get("match") or {}).get("city_labels") or {}
        except Exception:
            _CITY_LABELS = {}
    return _CITY_LABELS


def where_badge(row, rules):
    """What the "Where" column says: the place's own words, not just the tier.

    Before Barcelona there was one country, so "yes" and "NL-wide" were enough.
    Now the badge has to name which place matched, or an Amsterdam role and a
    Barcelona one read identically.
    """
    tier = row.get("tier")
    spec = _places(rules).get(row.get("place") or "nl") or {}
    if tier == "city":
        # Name the matched city: Spain holds Barcelona and Madrid, so the
        # place label alone would read "Barcelona/Madrid".
        text = (row.get("matched") or "").lower()
        labels = rules.get("city_labels") or {}
        for city in spec.get("cities") or []:
            if city and city in text:
                # Alternate spellings display as one city: a run listed
                # "Warszawa" and "Warsaw" as if they were different places.
                return labels.get(city) or city.capitalize()
        return (spec.get("label") or "yes").split("/")[0]
    if tier == "country":
        return spec.get("region_label") or "country"
    return BADGE.get(tier, "?")
import score as _score


def any_place_needs_sponsorship(rules=None):
    """Does any place he is searching need a visa sponsor?

    He asked on 2026-12-01 why the report still carried IND sponsor companies
    under a Madrid-and-Barcelona search. Four things were still printing it:
    the per-row sponsor clause (silenced in score.py), the register walk
    section (gated in register_walk.py), the "Sponsor" column on the new-roles
    table, and the register's own footer line - plus `_hand_check`, which is
    three Dutch companies.

    The register is a Dutch list. With no Dutch place in the search it cannot
    say anything about anyone, so none of that is information. Put the
    Netherlands back in match.places and all of it returns.
    """
    places = (rules or {}).get("places") or _score.places()
    if not places:
        return True              # a config with no places is the old NL-only one
    return any(spec.get("needs_sponsor", True) for spec in places.values())


SPONSOR_BADGE = {"exact": "yes", "likely": "likely", "none": "NOT ON REGISTER",
                 "unknown": "?"}


def sponsor_badge(scored):
    """What the Sponsor column says.

    The IND register is a Dutch list, so for a place that needs no permit it
    says nothing worth printing: a Barcelona company reading "NOT ON REGISTER"
    is exactly the "not on the register" / "won't sponsor" confusion the rest
    of this code is careful to avoid.
    """
    scored = scored or {}
    if scored.get("permit_unverified"):
        # He needs a permit for Germany, Poland and the Nordics; the IND
        # register is Dutch and cannot say. "not needed" would be a lie.
        return "unverified"
    if not scored.get("needs_sponsor", True):
        return "not needed"
    return SPONSOR_BADGE.get(scored.get("sponsor"), "?")


def stamp_first_seen(row, job, seen, today):
    """Put the date we FIRST saw this role on the row, not today's date.

    row_for stamps `first_seen` with today on every run, so every row claimed
    to be new and nothing could be ranked by freshness (2026-11-16, when he
    asked for "fresh/latest ones first"). The true date has always been kept
    in state/seen.json; this copies it back onto the row. A genuinely new role
    keeps today, which is right for it.
    """
    row["first_seen"] = ((seen.get(job["id"]) or {}).get("first_seen")
                         or row.get("first_seen") or today)
    return row


def row_for(job, board, name, provider, matched, tier, today, place="nl"):
    return {
        "company": name,
        "provider": provider,
        "title": job.get("title"),
        "matched": matched,
        "tier": tier,
        "place": place or "nl",
        "remote": bool(job.get("remote")),
        "url": job.get("url"),
        "first_seen": today,
        "sponsor_name": board.get("sponsor_name"),
        "salary": job.get("salary"),
        # The posting's own words, for skills.py. Cut by the providers already.
        "text": job.get("text") or "",
    }


def collect_boards(cfg, rules, args, seen, etags, current, today,
                   live=None):
    """Poll every board. Returns (matches, fresh, problems, unchanged).

    `live`, when given, is filled with {provider:slug: (urls, ids)} for every
    board that answered **200 with its whole open list** - not 304, not an
    error. That is the only safe evidence that a role has closed, and
    close_vanished() uses it to take dead roles off the drafting queue.
    """
    matches, fresh, problems, unchanged = [], [], [], []
    for board in cfg["boards"]:
        slug = board["slug"]
        provider = board.get("provider", "ashby")
        name = board.get("name", slug)
        key = f"{provider}:{slug}"

        jobs, etag, status = providers.fetch(
            provider, slug, None if args.all else etags.get(key))
        # The host's own crawl-delay, not a flat second for everybody: all 47
        # boards sit on three API hosts, so this is three robots.txt reads and
        # saves most of the 47s this loop used to spend asleep.
        time.sleep(providers.board_delay(provider))

        # A board we didn't refetch still has roles open. Reuse what we stored,
        # so the day's ranking sees the whole picture, not just what changed.
        if status == 304:
            unchanged.append(name)
            matches.extend(current.get(key, []))
            continue
        if status != 200 or jobs is None:
            problems.append(f"{name} ({provider}/{slug}): {status}")
            matches.extend(current.get(key, []))
            continue

        etags[key] = etag
        if live is not None:
            # The RAW listed postings, deliberately not the filtered rows: a
            # change to off_stack or the place rules must never look like a
            # role closing.
            live[key] = ({j.get("url") for j in jobs if j.get("url")},
                         {posting_id(j.get("url")) for j in jobs
                          if posting_id(j.get("url"))})
        rows = []
        for job in jobs:
            if not job.get("listed"):
                continue
            if not is_engineering(job, rules):
                continue
            matched, tier, place = place_match(job, board, rules)
            if not matched:
                continue
            row = stamp_first_seen(
                row_for(job, board, name, provider, matched, tier, today,
                        place), job, seen, today)
            rows.append(row)
            matches.append(row)
            if job["id"] not in seen:
                fresh.append(row)
                seen[job["id"]] = {k: row[k] for k in
                                   ("company", "title", "first_seen")}
        current[key] = rows
    return matches, fresh, problems, unchanged


def collect_jobthing(args, rules, seen, current, today):
    """The aggregator. Returns (matches, fresh, notes)."""
    jobs, notes = jobthing.harvest(
        since_days=jobthing.FIRST_RUN_DAYS if args.all else None,
        max_pages=args.jobthing_max, save=not args.dry_run,
        max_seconds=args.jobthing_seconds,
        workers=args.jobthing_workers)
    board = {"slug": "jobthing", "hq_is_amsterdam": False}
    kept = {r["url"]: r for r in current.get("jobthing", [])}
    fresh = []
    for job in jobs:
        if not is_engineering(job, rules):
            continue
        matched, tier, place = place_match(job, board, rules)
        if not matched:
            continue
        row = stamp_first_seen(
            row_for(job, board, job.get("company") or "?", "jobthing",
                    matched, tier, today, place), job, seen, today)
        row["posted"] = job.get("posted")
        kept[row["url"]] = row
        if job["id"] not in seen:
            fresh.append(row)
            seen[job["id"]] = {k: row[k] for k in
                               ("company", "title", "first_seen")}
    # Postings age out only when the cursor comes back round to them, so cap
    # the carried set rather than letting it grow without end.
    rows = list(kept.values())[-400:]
    current["jobthing"] = rows
    if rows:
        notes.append(f"jobthing: {len(rows)} matching role(s) carried forward")
    return rows, fresh, notes


def collect_hn(args, rules, seen, current, today):
    """The monthly "Ask HN: Who is hiring?" thread. Returns (matches, fresh, notes).

    Scored and sponsor-checked like any other source, so it reads the same in
    the report - but deliberately kept OUT of the drafting queue by
    worth_drafting: an HN post is applied to by email, and he writes those
    himself.
    """
    jobs, notes = hn.harvest()
    board = {"slug": "hn", "hq_is_amsterdam": False}
    fresh, rows = [], []
    for job in jobs:
        if not is_engineering(job, rules):
            continue
        matched, tier, place = place_match(job, board, rules)
        if not matched:
            continue
        row = stamp_first_seen(
            row_for(job, board, job.get("company") or "?", "hn",
                    matched, tier, today, place), job, seen, today)
        row["posted"] = job.get("posted")
        rows.append(row)
        if job["id"] not in seen:
            fresh.append(row)
            seen[job["id"]] = {k: row[k] for k in
                               ("company", "title", "first_seen")}
    current["hn"] = rows
    if rows:
        notes.append(f"HN: {len(rows)} matching role(s) this month")
    return rows, fresh, notes


def collect_startupmap(args, rules, seen, current, today):
    """startupmap.one, the one cross-company search. Returns (matches, fresh, notes).

    Unlike every other source here this one is NOT a list of companies we chose
    - it reaches employers nobody added by hand, which is why he wanted it. The
    titles are scored from the posting's JSON-LD, never from the URL slug: the
    slug carries the company name too, and on a board where half the companies
    are called "<x> AI" that made `ai` match HR and sales roles.
    """
    jobs, notes = startupmap.harvest(
        rules, seconds=args.startupmap_seconds,
        since=startupmap._first_run_cursor() if args.all else None,
        dry_run=args.dry_run)
    board = {"slug": "startupmap", "hq_is_amsterdam": False}
    kept = {r["url"]: r for r in current.get("startupmap", [])}
    fresh = []
    for job in jobs:
        if not is_engineering(job, rules):
            continue
        matched, tier, place = place_match(job, board, rules)
        if not matched:
            continue
        row = stamp_first_seen(
            row_for(job, board, job.get("company") or "?", "startupmap",
                    matched, tier, today, place), job, seen, today)
        row["posted"] = job.get("posted")
        # The employer's own website, which is the lead into pages.py's
        # hidden-role pattern and into sponsors.py probing.
        row["site"] = job.get("site")
        kept[row["url"]] = row
        if job["id"] not in seen:
            fresh.append(row)
            seen[job["id"]] = {k: row[k] for k in
                               ("company", "title", "first_seen")}
    rows = list(kept.values())[-400:]
    current["startupmap"] = rows
    if rows:
        notes.append(f"startupmap: {len(rows)} matching role(s) carried forward")
    return rows, fresh, notes


def collect_wttj(args, rules, seen, current, today):
    """welcometothejungle.com, sitemap only. Returns (matches, fresh, notes).

    The largest source here by a distance - 87,916 postings, 55 of them
    Amsterdam engineering roles, against 69 from all 46 boards together. It
    reads **only** the sitemaps: its posting pages answer 403 to any scripted
    client, and the one identifier that got through was the literal string
    `ClaudeBot`, which this is not. See wttj.py's docstring; that is a
    deliberate limit, not a gap to be fixed with a different User-Agent.

    Because no page is fetched there is no description, so these rows carry
    `text: ""` and contribute nothing to skills.py - and the title comes from
    a URL slug, so it cannot contain ".NET", "C++" or "C#". Each row is
    stamped `title_from_slug` so that travels with the data.
    """
    jobs, notes = wttj.harvest(
        rules, since=wttj._first_run_cursor() if args.all else None,
        seconds=args.wttj_seconds, dry_run=args.dry_run)
    board = {"slug": "wttj", "hq_is_amsterdam": False}
    kept = {r["url"]: r for r in current.get("wttj", [])}
    fresh = []
    for job in jobs:
        if not is_engineering(job, rules):
            continue
        matched, tier, place = place_match(job, board, rules)
        if not matched:
            continue
        row = stamp_first_seen(
            row_for(job, board, job.get("company") or "?", "wttj",
                    matched, tier, today, place), job, seen, today)
        row["posted"] = job.get("posted")
        row["title_from_slug"] = True
        kept[row["url"]] = row
        if job["id"] not in seen:
            fresh.append(row)
            seen[job["id"]] = {k: row[k] for k in
                               ("company", "title", "first_seen")}
    rows = list(kept.values())[-600:]
    current["wttj"] = rows
    if rows:
        notes.append(f"wttj: {len(rows)} matching role(s) carried forward")
    return rows, fresh, notes


# He asked for a list of companies, not a list of roles at one company, so cap
# how many of a day's picks any single employer can take.
PER_COMPANY = 2


def collect_pages(args, rules, seen, current, today):
    """Company careers pages. Returns (matches, fresh, notes).

    These are polled in full every morning, openings or none, because the point
    of watching a company with nothing open is the morning it has something.
    """
    jobs, notes, browser = pages.harvest()
    board = {"slug": "pages", "hq_is_amsterdam": False}
    rows, fresh = [], []
    for job in jobs:
        if not is_engineering(job, rules):
            continue
        matched, tier, place = place_match(job, board, rules)
        if not matched:
            continue
        row = stamp_first_seen(
            row_for(job, board, job.get("company") or "?", "pages",
                    matched, tier, today, place), job, seen, today)
        row["posted"] = job.get("posted")
        rows.append(row)
        if job["id"] not in seen:
            fresh.append(row)
            seen[job["id"]] = {k: row[k] for k in
                               ("company", "title", "first_seen")}
    current["pages"] = rows
    if rows:
        notes.append(f"careers pages: {len(rows)} matching role(s)")
    for src in browser:
        notes.append(f"{src['name']}: JS-rendered, so a scheduled run can't read "
                     f"it - open {src.get('url', '')} in the browser pane")
    return rows, fresh, notes


_PUNCT = re.compile(r"[^a-z0-9]+")


def role_key(entry):
    """A role's identity, independent of which source found it.

    The same job reaches us from several places - Booking.com's own iCIMS site
    and jobthing.nl's copy of it - and every dedupe here used to key on the
    URL, so it counted as two roles. On 2026-11-16 that put a Booking full-stack
    role he had ALREADY APPLIED TO at number five on the must-apply list, under
    jobthing's URL, while his applied mark sat on the iCIMS one. Company plus
    title is the identity; the URL is just where we happened to read it.

    Returns None when either half is missing, so a sparse record falls back to
    its URL rather than colliding with every other sparse record.
    """
    company = _PUNCT.sub("", (entry.get("company") or "").lower())
    title = " ".join(_PUNCT.sub(" ", (entry.get("title") or "").lower()).split())
    if not company or not title:
        return None
    return company, title


# Fields a person edits with queue.py. The run must never overwrite them.
# "dossier_id" is here because losing it is worse than losing a label: the
# whole point of the id is that a later stage change updates the existing
# Dossier record instead of creating a second one, so a run that wiped it
# would quietly produce duplicate applications in Dossier. It was left out
# until 2026-11-18, when five ids written during a running watch.py were
# about to be dropped.
HUMAN_FIELDS = ("status", "stage", "stage_on", "stage_history", "why",
                "resolved_on", "source", "note", "dossier_id")


def merge_queue(queue, path):
    """The queue to save, without trampling edits made while the run went on.

    The run loads the queue at startup and saves it at the end, so anything
    recorded in between was silently lost: on 2026-11-14 a run wiped three
    pipeline entries - two roles marked applied and one interview - because
    they were marked while it was fetching. The morning run takes an hour, and
    marking a role applied is exactly the sort of thing he does in that hour.

    So re-read the file at save time and let what is on disk win for every
    field a person edits, keeping entries the run never saw (queue.py --add).
    """
    try:
        with open(path) as f:
            on_disk = json.load(f)
    except (OSError, ValueError):
        on_disk = []
    by_url = {e.get("url"): e for e in on_disk if e.get("url")}
    out, seen = [], set()
    for entry in queue:
        url = entry.get("url")
        live = by_url.get(url)
        if live:
            entry = dict(entry)
            for key in HUMAN_FIELDS:
                if key in live:
                    entry[key] = live[key]
        out.append(entry)
        seen.add(url)
    for url, entry in by_url.items():
        if url not in seen:
            out.append(entry)
    return out


_POSTING_ID = re.compile(
    r"/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\d{4,})/?$")
_BOARD_OF = (
    (re.compile(r"(?:jobs|job-boards)\.ashbyhq\.com/([^/]+)/"), "ashby"),
    (re.compile(r"(?:boards|job-boards|boards-api)\.greenhouse\.io/([^/]+)/"),
     "greenhouse"),
    (re.compile(r"jobs\.lever\.co/([^/]+)/"), "lever"),
)


def posting_id(url):
    """The trailing posting id, so two spellings of one URL still match.

    A queue entry may hold `job-boards.greenhouse.io/adyen/jobs/8105757` while
    the API hands back `boards.greenhouse.io/...`; comparing whole URLs would
    call a live role closed.
    """
    m = _POSTING_ID.search((url or "").split("?")[0])
    return m.group(1).lower() if m else None


def board_of(url):
    """"provider:slug" for an ATS posting URL, or None."""
    for pat, provider in _BOARD_OF:
        m = pat.search(url or "")
        if m:
            return f"{provider}:{m.group(1).lower()}"
    return None


def close_vanished(queue, live, today):
    """Take roles off the drafting queue once they leave their board.

    Added 2026-11-18, after a check found **5 of the 23 verifiable pending
    roles were already closed** - including two 6/6 Amsterdam roles sitting on
    the must-apply list. Adyen's "Software Engineer (Full-Stack)" had been
    there since the 10th and is gone from a board that still carries 78
    Amsterdam postings; Mollie's "Application Engineer II" now exists only in
    Milan. He was being sent to apply to dead links.

    `current.json` already drops them, because collect_boards rebuilds a
    board's rows on a 200. The queue never learned, because it is append-only
    and an entry stays `pending` until a person resolves it.

    **TWO CONSECUTIVE ABSENCES, on different days, since 2026-11-23.** The
    first version closed on a single absence, and that lost a good role: Adyen's
    "Software Engineer (Full-Stack)" (id 8105757) was closed on 2026-11-18 and
    is **live**, first published 2026-10-09 and updated 2026-11-20 - Greenhouse
    lets a posting be unlisted and relisted without deleting it, so one quiet
    day looked identical to a closure. Re-verifying all five closures found the
    other four genuinely gone, so the rate was about **one in five**. Since a
    closed record is never re-checked, each false closure is permanent.

    So the first absence only records a **strike**, and the entry stays
    `pending` and keeps its place on the must-apply list. The second absence,
    **on a later day**, closes it. A role that reappears has its strike
    cleared. The cost is one day of latency; the gain is that an unlisting
    cannot silently delete a live role.

    The day check matters: the walk has run twice in one day before, and two
    runs on the same date must not count as two days.

    Four rules keep this honest:
      * only a board that answered **200** this run is evidence - a 304 means
        "unchanged", and an error means nothing at all,
      * the comparison is against the RAW listed postings, so a config change
        cannot look like a closure,
      * only `pending` entries are touched. Anything with a `stage` is his
        pipeline and is never altered here,
      * two absences on two different days, and a reappearance forgives.

    Returns (closed, struck): the ones closed now, and the ones on their first
    absence, so the report can say both.
    """
    closed, struck = [], []
    for entry in queue:
        if entry.get("status") != "pending" or entry.get("stage"):
            continue
        key = board_of(entry.get("url"))
        if not key or key not in live:
            continue
        urls, ids = live[key]
        url = entry.get("url") or ""
        pid = posting_id(url)
        present = url in urls or (pid and pid in ids)
        if present:
            # Seen again: forgive any earlier absence outright.
            if entry.pop("absent_on", None):
                entry.pop("absent_strikes", None)
            continue
        first = entry.get("absent_on")
        if not first:
            entry["absent_on"] = today
            entry["absent_strikes"] = 1
            struck.append(entry)
            continue
        if first == today:
            continue            # same day, same evidence - not a second look
        entry["status"] = "closed"
        entry["resolved_on"] = today
        entry["absent_strikes"] = (entry.get("absent_strikes") or 1) + 1
        entry["why"] = (entry.get("why")
                        or f"closed - absent from the {key.split(':')[0]} board "
                           f"on {first} and again on {today}")
        closed.append(entry)
    return closed, struck


def stamp_offered(queue, must, today):
    """Record that these roles were put in front of him, so they are not again.

    Called once the day's list is settled, and the stamp is what makes the
    list new-only: `must_apply` treats any entry carrying `offered_on` as
    already served. Matched on `role_key` as well as the URL, because the same
    job reaching the list through a second source must not come back tomorrow
    under that source's link.

    Returns the number of entries newly stamped. A role picked for the list
    that has no queue entry yet is stamped by the queue-add below instead,
    which writes `offered_on` into the new entry.
    """
    keys = {m.get("url") for m in must}
    keys |= {k for k in (role_key(m) for m in must) if k}
    keys.discard(None)
    stamped = 0
    for q in queue:
        if q.get("offered_on"):
            continue
        if q.get("url") in keys or role_key(q) in keys:
            q["offered_on"] = today
            stamped += 1
    return stamped


def must_apply(matches, queue, sc, limit=None, per_company=PER_COMPANY,
               cover_cities=True, skip_offered=True):
    """What to apply to that has not been offered before.

    Resolved and already-seen roles are matched on `role_key`, not on the URL:
    a role already drafted, skipped or applied to must not come back because a
    second source publishes the same job under a different link.

    **ONCE OFFERED, NEVER OFFERED AGAIN** (2026-12-10). This used to return a
    fixed `MUST_APPLY_DEFAULT` of 30 drawn from everything currently open, so
    a quiet morning still gave him something to do. In practice it gave him
    the SAME something every morning: 135 pending entries at 74 companies, 62
    of them already flagged `must_apply`, re-ranked and re-served each day. He
    put it plainly - "It's the same list and I've already applied to 99% of
    them ... only the new ones" - so an entry that has been on a list carries
    `offered_on` and is never picked again.

    The length follows from that and is NOT a target. `limit` is a cap, and
    None means no cap: on a day when three new roles qualify the list is
    three long, and on a day when none do it is empty. An empty list is a
    true answer about the day, not a failure to fill a quota.

    `skip_offered=False` ignores the stamps, for a deliberate look back over
    everything still open.
    """
    labels = city_labels()
    done = [q for q in queue
            if q.get("status") in RESOLVED_STATUSES
            or q.get("stage")]
    resolved = {q.get("url") for q in done}
    resolved |= {k for k in (role_key(q) for q in done) if k}
    if skip_offered:
        # An entry that has already been put in front of him. Kept apart from
        # `resolved` so the reason a role is absent stays legible: resolved
        # means acted on, offered means seen and not acted on.
        offered = [q for q in queue if q.get("offered_on")]
        resolved |= {q.get("url") for q in offered}
        resolved |= {k for k in (role_key(q) for q in offered) if k}
    pool, seen_roles = [], set()
    for r in matches:
        s = r.get("scored") or {}
        key = role_key(r) or r["url"]
        if key in resolved or r["url"] in resolved or key in seen_roles:
            continue
        if (s.get("blocked")
                or s.get("role_points") != scoring.FAMILY_ROLE_POINTS
                or s.get("score", 0) < scoring.FAMILY_ROLE_POINTS + 1):
            continue
        seen_roles.add(key)
        pool.append(r)

    ranked = scoring.rank(pool)
    picks, taken, chosen = [], {}, set()

    def take(r):
        """Take this role unless its company already has its share."""
        company = (r.get("company") or "?").lower()
        if taken.get(company, 0) >= per_company:
            return False
        taken[company] = taken.get(company, 0) + 1
        picks.append(r)
        chosen.add(id(r))
        return True

    # One slot for the best role in each city that has any, before merit fills
    # the rest. He asked on 2026-11-16 for "30 across all the cities I
    # mentioned": a straight top-30 came out Amsterdam 10, Barcelona 6,
    # Madrid 1, Warsaw 3 and **Munich 0**, although three Munich roles
    # qualified - so the list did not cover the cities he named. Spellings are
    # folded first, or Warszawa and Warsaw each claim a slot.
    if cover_cities:
        covered = set()
        for r in ranked:
            if limit is not None and len(picks) >= limit:
                break
            city = (r["scored"].get("city") or "").lower()
            if not city:
                continue
            # Lower-cased, or a mapped label ("Warsaw") and a raw spelling
            # ("warsaw") count as two cities and each take a slot - which is
            # exactly what happened on the first run of this.
            label = (labels.get(city) or city).lower()
            if label in covered:
                continue
            if take(r):
                covered.add(label)

    for r in ranked:
        if limit is not None and len(picks) >= limit:
            break
        if id(r) in chosen:
            continue
        take(r)
    return scoring.rank(picks)


def worth_drafting(fresh, must):
    """What belongs in the drafting queue.

    Not everything the Amsterdam rules match: jobthing.nl alone turns up dozens
    of marine and firmware roles a day that happen to say "engineer" and "NL".
    The queue is a list of work to do, so it takes the must-apply picks, and new
    roles that are actually in one of his families and not visa-blocked.
    Everything else still appears in the report.

    Hacker News is excluded whatever it scores. Those posts are applied to by
    email - "email jobs@company.com with HN in the subject" - and he writes
    every email himself, so a Dossier draft for one would be work towards a
    message nothing here may send. They stay in the report with a permalink.
    """
    out, seen_roles = [], set()
    for r in list(must) + list(fresh):
        s = r.get("scored") or {}
        key = role_key(r) or r["url"]
        if key in seen_roles:
            continue
        if r.get("provider") == "hn":
            continue
        if r not in must and (s.get("role_points") != scoring.FAMILY_ROLE_POINTS
                              or s.get("blocked")):
            continue
        seen_roles.add(key)
        out.append(r)
    return out


def drop_unwanted_places(current, rules):
    """Forget rows whose place is no longer one he is searching.

    current.json deliberately keeps each board's last successful fetch, so a
    board answering 304 does not fall out of the day's ranking. The cost,
    found on 2026-12-01 when the search was cut to Spain alone: those carried
    rows were scored under the OLD place rules and come back unchanged, so 63
    boards answering 304 kept 651 rows from dropped places alive, 53 of them
    scoring 5 or 6. Three reached the must-apply list, including a Munich role
    and a Dutch remote one, on a Madrid-and-Barcelona-only report.

    Narrowing the places is the one config change that cannot wait for a board
    to change: there is no 200 coming to rebuild it.
    """
    wanted = set(rules.get("places", {}))
    if not wanted:
        return current
    out, dropped = {}, 0
    for key, rows in current.items():
        kept = [r for r in rows if r.get("place") in wanted]
        dropped += len(rows) - len(kept)
        if kept:
            out[key] = kept
    if dropped:
        print(f"# dropped {dropped} carried row(s) from places no longer "
              f"searched", file=sys.stderr)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true",
                    help="report every match, not just new ones")
    ap.add_argument("--dry-run", action="store_true", help="don't write state files")
    ap.add_argument("--no-jobthing", action="store_true",
                    help="boards only, skip the aggregator")
    ap.add_argument("--no-pages", action="store_true",
                    help="skip the company careers pages")
    ap.add_argument("--no-upskill", action="store_true",
                    help="leave out the daily upskill step")
    ap.add_argument("--no-queries", action="store_true",
                    help="leave out the standing title searches")
    ap.add_argument("--no-startupmap", action="store_true",
                    help="skip startupmap.one, the cross-company search")
    ap.add_argument("--no-wttj", action="store_true",
                    help="skip welcometothejungle.com (sitemaps only)")
    ap.add_argument("--wttj-seconds", type=float, default=wttj.DEFAULT_SECONDS,
                    help="ceiling on the welcometothejungle.com pass; it is "
                         "ten small requests, so this is a hang guard rather "
                         "than a fetch budget")
    ap.add_argument("--startupmap-seconds", type=float,
                    default=startupmap.DEFAULT_SECONDS,
                    help="wall-clock budget for startupmap.one; its sitemap "
                         "carries no location, so a location costs a request")
    ap.add_argument("--no-walk", action="store_true",
                    help="skip the daily IND sponsor register walk")
    ap.add_argument("--no-contacts", action="store_true",
                    help="skip the 'where you know someone' section")
    ap.add_argument("--walk-count", type=int, default=15,
                    help="sponsors to walk this run - a sustainable reading pace, not a rate that finishes")
    ap.add_argument("--no-hn", action="store_true",
                    help="skip the monthly Ask HN: Who is hiring? thread")
    ap.add_argument("--no-tenure", action="store_true",
                    help="skip the Wikidata founding-year lookups")
    ap.add_argument("--tenure-budget", type=int, default=tenure.LOOKUPS_PER_RUN,
                    help="how many new companies a run may look up")
    ap.add_argument("--no-sponsors", action="store_true",
                    help="skip the IND register check")
    ap.add_argument("--must", type=int, default=MUST_APPLY_DEFAULT,
                    help="cap the must-apply list at N roles "
                         "(default: no cap, however many are new)")
    ap.add_argument("--repeat", action="store_true",
                    help="offer roles already served on an earlier list too")
    ap.add_argument("--jobthing-max", type=int, default=jobthing.DEFAULT_MAX)
    ap.add_argument("--jobthing-workers", type=int,
                    default=jobthing.DEFAULT_WORKERS,
                    help="postings fetched at a time; 1 is the old "
                         "one-at-a-time behaviour")
    ap.add_argument("--jobthing-seconds", type=int, default=240,
                    help="wall-clock budget for the aggregator; the rest waits "
                         "for tomorrow")
    args = ap.parse_args()

    cfg = load_json(BOARDS, None)
    if not cfg:
        print(f"Can't read {BOARDS}", file=sys.stderr)
        return 2
    rules = cfg["match"]
    sc = cfg.get("score", {})
    seen = load_json(SEEN, {})
    etags = load_json(ETAGS, {})
    current = drop_unwanted_places(load_json(CURRENT, {}), rules)
    queue = load_json(QUEUE, [])
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    notes = []
    phase_times = []

    register = None
    if not args.no_sponsors:
        try:
            with timed("IND register", phase_times):
                register = sponsors.get()
        except Exception as e:
            notes.append(f"IND sponsor register unavailable: {e}")

    live_postings = {}
    with timed("boards", phase_times):
        matches, fresh, problems, unchanged = collect_boards(
            cfg, rules, args, seen, etags, current, today, live=live_postings)

    if not args.no_jobthing:
        with timed("jobthing", phase_times):
            jt_rows, jt_fresh, jt_notes = collect_jobthing(
                args, rules, seen, current, today)
        matches += jt_rows
        fresh += jt_fresh
        notes += jt_notes

    if not args.no_pages:
        with timed("careers pages", phase_times):
            pg_rows, pg_fresh, pg_notes = collect_pages(
                args, rules, seen, current, today)
        matches += pg_rows
        fresh += pg_fresh
        notes += pg_notes

    if not args.no_startupmap:
        try:
            with timed("startupmap", phase_times):
                sm_rows, sm_fresh, sm_notes = collect_startupmap(
                    args, rules, seen, current, today)
            matches += sm_rows
            fresh += sm_fresh
            notes += sm_notes
        except Exception as e:
            notes.append(f"startupmap unavailable: {type(e).__name__}: {e}")

    if not args.no_wttj:
        try:
            with timed("wttj", phase_times):
                wj_rows, wj_fresh, wj_notes = collect_wttj(
                    args, rules, seen, current, today)
            matches += wj_rows
            fresh += wj_fresh
            notes += wj_notes
        except Exception as e:
            notes.append(f"wttj unavailable: {type(e).__name__}: {e}")

    if not args.no_hn:
        try:
            with timed("hn", phase_times):
                hn_rows, hn_fresh, hn_notes = collect_hn(
                    args, rules, seen, current, today)
            matches += hn_rows
            fresh += hn_fresh
            notes += hn_notes
        except Exception as e:
            notes.append(f"HN unavailable: {type(e).__name__}: {e}")

    for row in matches:
        row["scored"] = scoring.score(row["title"], row["tier"],
                                      company=row["company"],
                                      register=register,
                                      sponsor_name=row.get("sponsor_name"),
                                      sc=sc,
                                      place=row.get("place"),
                                      matched_location=row.get("matched"),
                                      # The posting's own text, read only for
                                      # an explicit backend-weighting phrase.
                                      # WTTJ rows carry text="" (their pages
                                      # 403), so those cannot be caught this
                                      # way - a title-only signal is all they
                                      # have.
                                      body=row.get("text") or None)

    must = must_apply(matches, queue, sc, args.must,
                      skip_offered=not args.repeat)

    # How settled each employer is, then his preference applied: settled
    # first, scoring order kept inside each band (config.yaml,
    # company_profile, 2026-11-17). Only the picks are looked up, so this
    # costs a dozen fetches on the first run and almost none after that.
    # Never fatal - an unreachable Wikidata leaves the list as merit ranked it.
    tenure_store = None
    if not args.no_tenure and must:
        try:
            with timed("founding years", phase_times):
                tenure_store = tenure.load(budget=args.tenure_budget)
                tenure.annotate(must, tenure_store, tenure.overrides())
                must = tenure.order(must)
            if not args.dry_run:
                tenure_store.save()
            if tenure_store.stopped:
                notes.append(f"founding years: {tenure_store.stopped}; "
                             f"the rest are marked unknown")
        except Exception as e:
            notes.append(f"founding years unavailable: {type(e).__name__}: {e}")

    # Queue what to draft: today's new roles, and the must-apply picks, which
    # may be older roles that have simply never been drafted.
    if not args.dry_run and not args.all:
        # First take off anything that has left its board, so a dead role is
        # neither drafted nor counted as still waiting.
        gone, struck = close_vanished(queue, live_postings, today)
        if gone:
            notes.append(
                f"queue: {len(gone)} role(s) closed - absent from their board "
                f"on two separate days: "
                + ", ".join(f"{g.get('company')} ({g.get('title')})"
                            for g in gone[:4])
                + (", ..." if len(gone) > 4 else ""))
        if struck:
            # Still pending and still on the must-apply list: a posting can be
            # unlisted for a day and come back, which is what cost us Adyen.
            notes.append(
                f"queue: {len(struck)} role(s) missing from their board today, "
                f"kept pending until a second run agrees: "
                + ", ".join(f"{g.get('company')} ({g.get('title')})"
                            for g in struck[:4])
                + (", ..." if len(struck) > 4 else ""))
        # Keyed on the role, not the URL, so the same job from a second
        # source is not queued a second time (see role_key).
        queued = {q.get("url") for q in queue}
        queued |= {k for k in (role_key(q) for q in queue) if k}
        for r in worth_drafting(fresh, must):
            key = role_key(r) or r["url"]
            if key in queued or r["url"] in queued:
                continue
            queued.update({key, r["url"]})
            entry = {k: r[k] for k in
                     ("company", "provider", "title", "matched", "tier",
                      "remote", "url", "first_seen")}
            entry["place"] = r.get("place") or "nl"
            entry.update({"status": "pending", "queued_on": today,
                          "score": r["scored"]["score"],
                          "sponsor": r["scored"]["sponsor"],
                          "note": r["scored"]["why"],
                          "must_apply": any(m["url"] == r["url"] for m in must)})
            # A role that goes onto today's list is stamped as it is created,
            # or tomorrow's run would offer it again as though it were new.
            if entry["must_apply"]:
                entry["offered_on"] = today
            queue.append(entry)
        stamp_offered(queue, must, today)
        save_json(QUEUE, merge_queue(queue, QUEUE))

    show = matches if args.all else fresh
    headline = (f"{len(matches)} matching now." if args.all else
                f"{len(fresh)} new since the last run"
                + (f"; {len(unchanged)} board(s) unchanged."
                   if unchanged else f", out of {len(matches)} matching now."))

    labels = []
    for key, spec in _places(rules).items():
        for part in (spec.get("label") or key).split("/"):
            if part and part not in labels:
                labels.append(part)
    # Nine places joined by "and" made a nonsense headline.
    where_all = (", ".join(labels[:3]) + f" and {len(labels) - 3} more"
                 if len(labels) > 4 else " and ".join(labels))
    lines = [
        f"# Software engineering in {where_all}",
        "",
        f"Checked {len(cfg['boards'])} boards"
        + ("" if args.no_jobthing else ", jobthing.nl")
        + ("" if args.no_startupmap else ", startupmap.one")
        + ("" if args.no_wttj else ", welcometothejungle.com")
        + ("" if args.no_pages else
           # Count what was actually READ, not what is configured. With the
           # nine Dutch pages paused on 2026-12-08 the header still claimed
           # "11 careers page(s)" while one was polled, which is the kind of
           # untrue number this report exists to avoid.
           f" and {sum(1 for src in pages.config().get('sources', []) if pages.wanted(src))}"
           f" careers page(s)")
        + " on "
        f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}. " + headline,
        "",
    ]

    if must:
        # Kept short on purpose since 2026-12-01: "let's remove all the
        # fluff". The sponsor paragraph went when the search was cut to Spain,
        # where he needs no permit from anyone, so it was explaining a rule
        # that no longer applies to a single row on the list.
        # "Only the new ones" (2026-12-10): everything here is a role that
        # has never been on one of these lists, so the count varies by the
        # day and a short list is the honest answer rather than a thin one.
        blurb = ("New since the last list, never offered before. Scored out "
                 "of 6: 4 for role fit, 2 for location.")
        if any(r.get("needs_sponsor") for r in must):
            blurb += (" A role needing sponsorship is here only if the "
                      "company is on the IND register.")
        if any(r.get("tenure") for r in must):
            blurb += (" Ties are broken by the more settled employer; "
                      "\"age unknown\" means Wikidata has no founding year.")
        lines += [f"## Must apply ({len(must)})", "", blurb, ""]
        for i, r in enumerate(must, 1):
            s = r["scored"]
            where = r["matched"] + (", remote" if r["remote"] else "")
            extra = f" | {r['salary']}" if r.get("salary") else ""
            age = (r.get("tenure") or {}).get("note")
            age = f"  \n   {age}" if age else ""
            lines.append(f"{i}. **{r['company']}** - [{r['title']}]({r['url']})"
                         f"  \n   {s['score']}/6 · {where} · {s['why']}{extra}"
                         f"{age}")
        lines.append("")

    if not args.no_queries:
        try:
            with timed("standing searches", phase_times):
                lines += queries.section(matches, sc=sc)
        except Exception as e:
            notes.append(f"searches section unavailable: {e}")

    # This month's HN thread, every morning rather than only on the day a
    # post is first seen. The thread is monthly, so without a standing
    # section its roles would appear once in the new-roles table and then
    # vanish - and he asked to see the latest hiring posts daily.
    hn_rows = current.get("hn") or []
    if hn_rows and not args.no_hn:
        try:
            # Rows carried from a failed run may predate their scoring, and
            # scoring.rank reads scored[...] directly. Every other section
            # here is guarded the same way: a broken section must not cost
            # him the whole report.
            # Blocked companies are dropped outright, not sorted to the
            # bottom: his decision of 2026-11-10 is that a company not on the
            # IND register leaves the lists entirely. The first render of this
            # section put a 5/6 NOT ON REGISTER role last instead of out,
            # which is the one thing the rest of the report never does.
            ranked_hn = scoring.rank([r for r in hn_rows
                                      if r.get("scored")
                                      and not r["scored"].get("blocked")])
            lines += [f"## Ask HN: Who is hiring? ({len(ranked_hn)})", "",
                      "This month's thread, filtered to his roles and places. "
                      "These are applied to by email, in his own words, so "
                      "none of them is queued for a Dossier draft.", ""]
            for r in ranked_hn:
                s = r.get("scored") or {}
                badge = sponsor_badge(s)
                lines.append(
                    f"- {s.get('score', '?')}/6 · **{r['company']}** - "
                    f"[{r['title']}]({r['url']}) · {r['matched']}"
                    + (f" · {badge}" if badge else ""))
            lines.append("")
        except Exception as e:
            notes.append(f"HN section unavailable: {type(e).__name__}: {e}")

    # The walk writes state, so --dry-run never runs it and --no-walk means
    # "don't walk any further". Neither should make the SECTION vanish: a
    # re-run with --no-walk silently dropped the day's walk from the report
    # on 2026-11-16 and he asked where it had gone. Report from state instead.
    if not args.no_walk and not args.dry_run:
        try:
            with timed("register walk", phase_times):
                lines += register_walk.section(count=args.walk_count)
        except Exception as e:
            notes.append(f"register walk unavailable: {type(e).__name__}: {e}")
    else:
        try:
            lines += register_walk.section_from_state()
        except Exception as e:
            notes.append(f"register walk unavailable: {type(e).__name__}: {e}")

    # Companies he checks himself, every morning until they are dealt with.
    # Distinct from `_blocked`, which is sites we must NOT fetch; these are
    # ones we may read and cannot - no vacancy paths, or no domain at all.
    try:
        # All three are Dutch companies on the IND register, so they are moot
        # under a Spain-only search. Not deleted from pages.json: they come
        # back with the Netherlands.
        standing = (pages.hand_check()
                    if any_place_needs_sponsorship(rules) else [])
    except Exception:
        standing = []
    if standing:
        lines += ["**Yours to check by hand** - we are allowed to read these "
                  "and can't:", ""]
        for one in standing:
            lines.append(f"- [{one.get('name')}]({one.get('site')}) - "
                         f"{one.get('why')}")
        lines.append("")

    # Warm leads, from your own LinkedIn export. Placed before the upskill
    # section because a role where you know someone outranks a role where you
    # do not: a referral is read by somebody who was asked to look, which is
    # the one thing a cold application through a board cannot buy.
    if not args.no_contacts:
        try:
            lines += contacts.section(matches)
        except Exception as e:
            notes.append(f"contacts section unavailable: "
                         f"{type(e).__name__}: {e}")

    if not args.no_upskill:
        try:
            lines += skills.section(rows=matches)
        except Exception as e:
            notes.append(f"upskill section unavailable: {e}")

    if show:
        sponsor_col = any_place_needs_sponsorship(rules)
        lines += ["## " + ("Every match" if args.all else "New since the last run"), ""]
        lines += (["| Company | Role | Where | Score | Sponsor | Listed as | Link |",
                   "| --- | --- | --- | --- | --- | --- | --- |"] if sponsor_col else
                  ["| Company | Role | Where | Score | Listed as | Link |",
                   "| --- | --- | --- | --- | --- | --- |"])
        for r in sorted(show, key=lambda x: (ORDER.get(x["tier"], 9),
                                             -(x.get("scored") or {}).get("score", 0),
                                             x["company"], x["title"] or "")):
            loc = r["matched"] or "?"
            if r["remote"]:
                loc += ", remote"
            s = r.get("scored") or {}
            cells = [r["company"], r["title"] or "", where_badge(r, rules),
                     str(s.get("score", "?"))]
            if sponsor_col:
                cells.append(sponsor_badge(s))
            cells += [loc, r["url"]]
            lines.append("| " + " | ".join(cells) + " |")
    elif not must:
        # Not a failure to fill a quota: it means every role currently open
        # and in his families has already been put in front of him once.
        lines.append("No new roles this run, and nothing on the must-apply "
                     "list that has not already been offered. "
                     "`--repeat` lists everything still open.")
    else:
        lines.append("No new roles this run; the list above is what is new "
                     "to the must-apply list.")

    if register and any_place_needs_sponsorship(rules):
        lines += ["", f"_IND sponsor register: {register.count} organisations, "
                      f"fetched {(register.fetched or '?')[:10]}._"]
    if unchanged:
        lines += ["", f"Unchanged since last check (HTTP 304): "
                      f"{', '.join(sorted(unchanged))}."]
    if problems:
        lines += ["", "**Boards that didn't answer:**"] + [f"- {p}" for p in problems]
    note = timing_note(phase_times)
    if note:
        notes.append(note)
    if notes:
        lines += [""] + [f"_{n}_" for n in notes]
    pending = len([q for q in load_json(QUEUE, []) if q.get("status") == "pending"])
    if pending:
        lines += ["", f"{pending} role(s) waiting to be drafted "
                      f"(`state/to-draft.json`). A tailored application is "
                      f"written to `drafts/<company>-<role>.md`."]
    lines += ["", "_Find-and-report only. Nothing has been applied to._"]

    out = "\n".join(lines)
    print(out)
    if not args.dry_run:
        save_json(SEEN, seen)
        save_json(ETAGS, etags)
        save_json(CURRENT, current)
        with open(REPORT, "w") as f:
            f.write(out + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
