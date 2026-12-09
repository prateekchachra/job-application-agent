#!/usr/bin/env python3
"""How settled an employer is - from Wikidata, the only source we may read.

His brief (config.yaml, company_profile, 2026-11-17) is a mid-sized company
where people have stayed five, seven, ten years, and a startup only if it is
calm and stable. Tenure itself is not published anywhere we are allowed to
read: Glassdoor and LinkedIn are off limits, and layoffs.fyi keeps its
per-company table in an Airtable embed that Airtable's robots.txt disallows.

So this module answers the one honest question that public data can answer:

    how long could anyone possibly have worked here?

A company founded in 2021 cannot have ten-year veterans. That is arithmetic,
not opinion, and it sorts his list usefully: founding year puts Optiver (1986)
above a 2022 startup without anyone having to rate a culture.

  python3 -I tenure.py Optiver Backbase ClickHouse
  python3 -I tenure.py --check-boards       # every company in boards.json
  python3 -I tenure.py --refresh Optiver    # ignore the cache for these

When a company's item cannot be found by name - searching "Miro" returns a
given name, a wrestler and a cemetery - add its QID to that board entry in
boards.json:

  {"slug": "acme", "name": "Acme", "wikidata": "Q12345"}

the same kind of correction as `sponsor_name`. It skips both guards below, so
open the item and check it is the COMPANY first: Wikidata often has a separate
item for the product, and pinning that gives the product's inception rather
than the employer's. A wrong QID here is a wrong founding year in the report.

Where it comes from, and why not SPARQL: query.wikidata.org is the obvious
home for this and the query is a one-liner, but on 2026-11-17 it answered
HTTP 429 "aggressively rate-limiting to 1 req / min - this rule was created
during active wdqs outage". No morning run can live with that. The Action API
on www.wikidata.org is a separate service and answered fine, so this uses
wbsearchentities to find candidates and Special:EntityData for the claims.

The hard part is not fetching, it is NOT being wrong. A bare name search
returns the Roman emperor for "Hadrian" and the open-source project (2016,
not the company's 2021) for "ClickHouse". Two guards, both necessary:

  1. the item's P31 must be a type in ORG_P31 - every id there was read back
     from Wikidata by hand, because guessing them produced "political crisis"
     and "paramilitary organization" as company types;
  2. its label or one of its aliases must match the name we asked for, once
     both are normalised.

Anything that fails either guard is UNKNOWN, never a guess. Unknown is the
right answer for most startups - they are simply not in Wikidata - and it must
never be read as "young": Planon is in Wikidata with no founding year at all.
"""
import argparse
import json
import os
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import re
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import configs
import providers

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "state", "tenure.json")
API = "https://www.wikidata.org/w/api.php"
# Politer than providers.DELAY_SECONDS, which is Lever's crawl-delay. An
# anonymous client that asked faster than this got HTTP 429 part way through
# the first full run over boards.json.
DELAY_SECONDS = 1.5
# One 429 means the next request will almost certainly be refused too, so back
# off properly rather than hammering, and give up after this many tries.
RETRIES = 2

# A founding year never changes, so a hit is cached for half a year. A miss is
# re-checked monthly: Wikidata grows, and today's unknown startup may be in it
# next quarter.
HIT_DAYS = 180
MISS_DAYS = 30
# Most of a run's companies are already cached, so this only bites on the first
# run or when he adds boards. Keeps a morning from turning into 46 fetches.
LOOKUPS_PER_RUN = 12
# Ten, not five. The company is often NOT the first hit for its own name:
# wbsearchentities puts the given name "Mollie" and the mixtape "Fever" above
# the Dutch payments company and the ticketing platform, which sat 10th. The
# candidates are fetched in one batched request either way, so the only cost
# of looking deeper is a longer ids list.
SEARCH_CANDIDATES = 10
# How far up subclass-of to look for an organisation root. "financial services
# company" and "education company" are one step from "enterprise"; three is
# plenty and keeps a pathological chain from turning into a crawl.
TYPE_DEPTH = 3

# The ROOTS of "this is an employer". Read back from Wikidata on 2026-11-17
# (wbgetentities, labels in en) rather than guessed. Five of the ids in the
# first draft of this list were wrong: Q3002772 is "political crisis", not
# "startup"; Q207320 is "paramilitary organization", not "consulting firm";
# Q431289 is "brand"; Q1273883 is a French noble house; Q4204501 is
# "historical ethnic group". If you add one, fetch its label first and leave
# the comment behind.
#
# This list alone is not enough, and shouldn't be extended until it is: real
# companies carry narrow types nobody would think to list. Qonto is a
# "financial services company" and Preply an "education company", and both
# are one subclass-of step from "enterprise" below. So the roots seed a walk
# up P279 (see _org_type), and the verdicts are cached - which is also what
# keeps "website" and "mobile app" out, since neither reaches a root.
ORG_P31 = {
    "Q783794": "company",
    "Q4830453": "business",
    "Q6881511": "enterprise",
    "Q43229": "organization",
    "Q167037": "corporation",
    "Q891723": "public company",
    "Q1589009": "privately held company",
    "Q134161": "joint-stock company",
    "Q658255": "subsidiary company",
    "Q728646": "partnership",
    "Q270791": "state-owned enterprise",
    "Q1058914": "software company",
    "Q18388277": "technology company",
    "Q2085381": "publishing house",
    "Q22687": "bank",
    "Q46970": "airline",
    "Q507619": "retail chain",
    "Q1480166": "kabushiki gaisha",
    "Q163740": "nonprofit organization",
    "Q79913": "non-governmental organization",
}

# Bands, by what tenure the company's age makes POSSIBLE. The numbers come
# straight from his words - "5, 7, even 10 years" - and nothing else.
SETTLED_YEARS = 15     # ten-year veterans are possible
MATURING_YEARS = 8     # five-to-seven-year tenure is possible

BANDS = ["settled", "maturing", "young", "unknown"]
BAND_RANK = {b: i for i, b in enumerate(BANDS)}

SUFFIXES = {
    "bv", "b", "v", "nv", "n", "inc", "llc", "ltd", "limited", "corp",
    "corporation", "company", "holding", "holdings", "group", "gmbh", "sa",
    "se", "plc", "ab", "as", "oy", "the", "technologies", "technology",
    "labs", "lab",
}


def _norm(name):
    """A name reduced to its distinctive words - the sponsors.py treatment."""
    s = unicodedata.normalize("NFKD", (name or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(w for w in s.split() if w and w not in SUFFIXES)


def _get(url, retries=RETRIES):
    """Fetch JSON, waiting out a 429 once or twice before giving up.

    Honours Retry-After when the server sends one, since guessing shorter
    than it asks for is how a client gets blocked rather than throttled.
    """
    req = urllib.request.Request(url, headers={
        "User-Agent": providers.UA, "Accept": "application/json"})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                body = json.loads(r.read().decode())
            # The Action API answers 200 with an {"error": ...} body when it
            # is unhappy, including when it is throttling. Reading that as an
            # empty result set is how "ClickHouse" became "no Wikidata item
            # under that name" - a wrong answer, cached for a month. Treat it
            # as the failure it is.
            if isinstance(body, dict) and body.get("error"):
                raise RuntimeError(
                    "Wikidata API error: "
                    f"{(body['error'] or {}).get('code', 'unknown')}")
            return body
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == retries:
                raise
            wait = DELAY_SECONDS * (2 ** (attempt + 1))
            try:
                wait = max(wait, float(e.headers.get("Retry-After") or 0))
            except (TypeError, ValueError):
                pass
            time.sleep(min(wait, 30.0))
    raise RuntimeError("unreachable")


def _values(claims, prop):
    out = []
    for c in claims.get(prop) or []:
        try:
            out.append(c["mainsnak"]["datavalue"]["value"])
        except (KeyError, TypeError):
            pass
    return out


def _year(values):
    """The year out of a Wikidata time value, or None.

    Precision matters: 9 is year, 10 month, 11 day. Anything coarser than a
    year ("1980s", precision 8) is not a year and must not be rounded into
    one, so it reads as unknown.
    """
    for v in values:
        if not isinstance(v, dict):
            continue
        if int(v.get("precision") or 0) < 9:
            continue
        m = re.match(r"^[+-](\d{4})", str(v.get("time") or ""))
        if m:
            return int(m.group(1))
    return None


def _count(values):
    for v in values:
        try:
            return int(float(str(v["amount"]).lstrip("+")))
        except (KeyError, TypeError, ValueError):
            pass
    return None


def band(founded, now_year=None):
    """settled | maturing | young | unknown, from the founding year alone."""
    if not founded:
        return "unknown"
    year = now_year or datetime.now(timezone.utc).year
    age = year - founded
    if age < 0:
        return "unknown"
    if age >= SETTLED_YEARS:
        return "settled"
    if age >= MATURING_YEARS:
        return "maturing"
    return "young"


def note(entry, now_year=None):
    """One clause for the report. Says what is known, and nothing more."""
    if not entry or not entry.get("founded"):
        return "age unknown"
    year = now_year or datetime.now(timezone.utc).year
    age = year - entry["founded"]
    staff = entry.get("employees")
    size = f", ~{staff:,} staff" if staff else ""
    b = band(entry["founded"], year)
    if b == "settled":
        tail = "ten-year tenure possible"
    elif b == "maturing":
        tail = "five-year tenure possible"
    else:
        tail = f"only {age} years old"
    return f"founded {entry['founded']}{size} - {tail}"


class Tenure:
    """The cache, plus a budget for how many new names a run may look up."""

    def __init__(self, data=None, budget=LOOKUPS_PER_RUN, offline=False):
        data = data or {}
        self.companies = dict(data.get("companies") or {})
        # qid -> is this type an employer? The Wikidata class hierarchy barely
        # moves, so these verdicts are kept without an expiry; after the first
        # full run almost every type a board throws up is already decided.
        self.types = dict(data.get("types") or {})
        self.budget = budget
        self.offline = offline
        self.fetched = 0
        self.stopped = None        # why we stopped fetching, if we did
        self.dirty = False

    # -- cache ------------------------------------------------------------
    def _fresh(self, entry):
        try:
            seen = datetime.fromisoformat(entry["checked"])
        except (KeyError, ValueError, TypeError):
            return False
        days = HIT_DAYS if entry.get("founded") else MISS_DAYS
        return datetime.now(timezone.utc) - seen < timedelta(days=days)

    def cached(self, company):
        return self.companies.get(_norm(company))

    # -- the lookup -------------------------------------------------------
    def _search(self, name):
        url = API + "?" + urllib.parse.urlencode({
            "action": "wbsearchentities", "search": name, "language": "en",
            "uselang": "en", "type": "item", "limit": SEARCH_CANDIDATES,
            "format": "json"})
        return _get(url).get("search") or []

    def _entities(self, qids):
        """Every candidate's claims in ONE request.

        Special:EntityData one id at a time cost six requests per company and
        earned an HTTP 429 after a dozen companies on the first full run.
        wbgetentities takes up to 50 ids, so a company now costs two requests
        whatever the candidate count.
        """
        url = API + "?" + urllib.parse.urlencode({
            "action": "wbgetentities", "ids": "|".join(qids),
            "props": "claims|labels|aliases", "languages": "en",
            "format": "json"})
        return _get(url).get("entities") or {}

    def _org_type(self, qids):
        """Is any of these types an employer? Walks subclass-of, and caches.

        A plain allowlist of P31 values rejected Qonto and Preply, which are
        a "financial services company" and an "education company" - both one
        step from "enterprise". So unknown types are resolved by walking up
        P279 towards the roots in ORG_P31, breadth-first, TYPE_DEPTH levels
        at most, one batched request per level. Every verdict is remembered,
        so this costs nothing from the second run on.

        Offline, or once the API has cut us off, an undecided type answers
        False: unknown is the safe direction, and the caller reports it as an
        unknown age rather than as a young company.
        """
        qids = [q for q in qids if q]
        if not qids:
            return False
        if any(q in ORG_P31 for q in qids):
            return True
        decided = [self.types.get(q) for q in qids if q in self.types]
        if any(decided):
            return True
        pending = [q for q in qids if q not in self.types]
        if not pending or self.offline or self.stopped:
            return False

        # origin[qid] is the pending type this ancestor was reached from, so a
        # root only ever vindicates the type that actually descends from it.
        # Marking the whole pending set instead would teach the cache that
        # "website" is an employer, because Catawiki is also an online
        # auction - and every plain website would be accepted after that.
        origin = {q: q for q in pending}
        frontier, walked, found = list(pending), set(pending), False
        for _ in range(TYPE_DEPTH):
            if not frontier:
                break
            time.sleep(DELAY_SECONDS)
            try:
                ents = self._entities(frontier[:50])
            except Exception as e:
                self.stopped = f"Wikidata types ({type(e).__name__})"
                return False
            nxt = []
            for qid, ent in ents.items():
                came_from = origin.get(qid)
                parents = [v.get("id") for v in
                           _values(ent.get("claims") or {}, "P279")
                           if isinstance(v, dict)]
                if any(p in ORG_P31 or self.types.get(p) for p in parents):
                    if came_from:
                        self.types[came_from] = True
                        self.dirty = True
                    found = True
                    continue
                for p in parents:
                    if p and p not in walked:
                        origin.setdefault(p, came_from)
                        nxt.append(p)
            walked.update(nxt)
            frontier = nxt
            if found:
                break
        for q in pending:
            if q not in self.types:
                self.types[q] = False
        self.dirty = True
        return found

    def _candidate_ok(self, asked, claims, label, aliases):
        """Both guards: an organisation, and the name we actually asked for."""
        p31 = [v.get("id") for v in _values(claims, "P31")
               if isinstance(v, dict)]
        if not self._org_type(p31):
            return False, "not an organisation"
        want = _norm(asked)
        names = [label] + list(aliases or [])
        if not any(_norm(n) == want for n in names if n):
            return False, "name does not match"
        return True, None

    def _fetch(self, company):
        """Ask Wikidata. Returns an entry dict; never raises."""
        entry = {"company": company, "qid": None, "label": None,
                 "founded": None, "employees": None, "why": "",
                 "checked": datetime.now(timezone.utc).isoformat(
                     timespec="seconds")}
        try:
            hits = self._search(company)
        except urllib.error.HTTPError as e:
            self.stopped = f"Wikidata search HTTP {e.code}"
            return None
        except Exception as e:
            self.stopped = f"Wikidata unreachable ({type(e).__name__})"
            return None
        if not hits:
            entry["why"] = "no Wikidata item under that name"
            return entry

        time.sleep(DELAY_SECONDS)
        try:
            ents = self._entities([h["id"] for h in hits])
        except urllib.error.HTTPError as e:
            self.stopped = f"Wikidata entities HTTP {e.code}"
            return None
        except Exception as e:
            self.stopped = f"Wikidata unreachable ({type(e).__name__})"
            return None

        skipped = []
        for hit in hits:
            ent = ents.get(hit["id"])
            if not ent:
                skipped.append(f"{hit['id']} unreadable")
                continue
            claims = ent.get("claims") or {}
            label = ((ent.get("labels") or {}).get("en") or {}).get("value")
            aliases = [a.get("value") for a in
                       ((ent.get("aliases") or {}).get("en") or [])]
            ok, why = self._candidate_ok(company, claims, label, aliases)
            if not ok:
                skipped.append(f"{hit['id']} {why}")
                continue
            entry.update({
                "qid": hit["id"],
                "label": label,
                "founded": _year(_values(claims, "P571")),
                "employees": _count(_values(claims, "P1128")),
            })
            if not entry["founded"]:
                entry["why"] = "in Wikidata, but no founding year recorded"
            return entry
        entry["why"] = "no matching organisation" + (
            "; skipped " + ", ".join(skipped[:3]) if skipped else "")
        return entry

    def _fetch_pinned(self, company, qid):
        """The entity he named himself, no searching and no name guard.

        `"wikidata": "Q95552428"` on a board entry is the same kind of
        correction as `sponsor_name`: a company whose Wikidata item no name
        match can find. Miro is the standing example - the register knows it
        as RealtimeBoard and the search returns a given name and a wrestler.
        His assertion overrides both guards, so a wrong QID here shows up as
        a wrong founding year; that is his to get right, as it is for
        sponsor_name.
        """
        entry = {"company": company, "qid": qid, "label": None,
                 "founded": None, "employees": None, "why": "pinned in boards.json",
                 "checked": datetime.now(timezone.utc).isoformat(
                     timespec="seconds")}
        time.sleep(DELAY_SECONDS)
        try:
            ent = (self._entities([qid]) or {}).get(qid)
        except Exception as e:
            self.stopped = f"Wikidata pinned lookup ({type(e).__name__})"
            return None
        if not ent:
            entry["why"] = f"pinned {qid} is not readable - check boards.json"
            return entry
        claims = ent.get("claims") or {}
        entry["label"] = ((ent.get("labels") or {}).get("en") or {}).get("value")
        entry["founded"] = _year(_values(claims, "P571"))
        entry["employees"] = _count(_values(claims, "P1128"))
        if not entry["founded"]:
            entry["why"] = f"pinned {qid}, but it records no founding year"
        return entry

    def get(self, company, refresh=False, qid=None):
        """What we know about this employer. Cheap; fetches at most once."""
        key = _norm(company)
        if not key:
            return None
        entry = self.companies.get(key)
        if entry and self._fresh(entry) and not refresh:
            # A pin added since the entry was cached must take effect now,
            # not in six months when the cache expires.
            if not (qid and entry.get("qid") != qid):
                return entry
        if self.offline or self.stopped or self.fetched >= self.budget:
            return entry          # whatever we had, even if stale
        self.fetched += 1
        fresh = (self._fetch_pinned(company, qid) if qid
                 else self._fetch(company))
        if fresh is None:         # the network said stop
            return entry
        self.companies[key] = fresh
        self.dirty = True
        return fresh

    def band_of(self, company):
        return band((self.get(company) or {}).get("founded"))

    def save(self, path=STATE):
        if not self.dirty:
            return
        data = {"source": "https://www.wikidata.org/w/api.php",
                "updated": datetime.now(timezone.utc).isoformat(
                    timespec="seconds"),
                "companies": self.companies,
                "types": self.types}
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2, sort_keys=True)
        os.replace(tmp, path)


def load(budget=LOOKUPS_PER_RUN, offline=False, path=STATE):
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    return Tenure(data, budget=budget, offline=offline)


def overrides(path=None):
    """{normalised company: QID} from the `wikidata` field in boards.json."""
    path = path or configs.path("boards.json")
    try:
        boards = (json.load(open(path)).get("boards") or [])
    except (OSError, ValueError):
        return {}
    out = {}
    for b in boards:
        qid = (b.get("wikidata") or "").strip()
        name = b.get("name") or b.get("slug")
        if qid and name and re.fullmatch(r"Q\d+", qid):
            out[_norm(name)] = qid
    return out


def annotate(rows, store, pins=None):
    """Hang a `tenure` dict on each row, in place. Returns the rows."""
    pins = pins if pins is not None else {}
    for r in rows:
        company = r.get("company") or ""
        entry = store.get(company, qid=pins.get(_norm(company)))
        if entry is None:
            # Out of budget or the API stopped us. Say that, rather than
            # letting it read as "Wikidata has nothing on them".
            r["tenure"] = {"band": "unknown", "founded": None,
                           "employees": None, "note": "age not checked yet"}
            continue
        r["tenure"] = {"band": band(entry.get("founded")),
                       "founded": entry.get("founded"),
                       "employees": entry.get("employees"),
                       "note": note(entry)}
    return rows


def order(rows):
    """His preference applied as a TIE-BREAK, not as an override.

    The first version of this sorted on the band alone, and the dry run showed
    what that does: a 4/6 Stockholm role went above a 6/6 Amsterdam one, and
    Barcelona topped the list, because Spotify is older than Databricks. That
    inverts the location ranking he set out first and reconfirmed on
    2026-11-15. Age is a preference between comparable roles, not a reason to
    demote Amsterdam.

    So the band sits behind score and city, where it separates roles his
    scoring has already tied - and in the 6/6 Amsterdam tier, that is exactly
    the question he asked: Optiver and Booking.com ahead of three startups.
    The sort is stable, so anything the band cannot separate keeps the merit
    order it arrived in. Nobody is dropped and no score changes.

    An unknown age ranks last but is not "young": Wikidata simply has no year
    for it (see Planon), and the report says so in those words.
    """
    def key(r):
        s = r.get("scored") or {}
        return (
            bool(s.get("blocked")),
            -int(s.get("score") or 0),
            s.get("city_rank", 99),
            BAND_RANK.get((r.get("tenure") or {}).get("band"), len(BANDS)),
        )
    return sorted(rows, key=key)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("companies", nargs="*")
    ap.add_argument("--check-boards", action="store_true")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--budget", type=int, default=60)
    a = ap.parse_args()

    store = load(budget=a.budget)
    names = list(a.companies)
    if a.check_boards:
        cfg = json.load(open(configs.path("boards.json")))
        names += [b.get("name", b["slug"]) for b in cfg["boards"]]
    if not names:
        print("name a company, or --check-boards")
        return 1

    pins = overrides()
    rows = []
    for name in names:
        entry = store.get(name, refresh=a.refresh, qid=pins.get(_norm(name)))
        rows.append((name, entry))
    store.save()

    width = max(len(n) for n, _ in rows) + 2
    for name, entry in rows:
        # A company the run never reached is NOT a company with no answer.
        # Printing "age unknown" for both made a mid-run 429 look like forty
        # genuine misses on the first full pass over boards.json.
        if entry is None:
            print(f"  {name:<{width}} {'-':<9} not checked"
                  f"{' - ' + store.stopped if store.stopped else ''}")
            continue
        b = band(entry.get("founded"))
        detail = note(entry)
        why = entry.get("why")
        if why and not entry.get("founded"):
            detail = why
        print(f"  {name:<{width}} {b:<9} {detail}")
    counts = {}
    for _, e in rows:
        b = "not checked" if e is None else band(e.get("founded"))
        counts[b] = counts.get(b, 0) + 1
    print("\n" + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    if store.stopped:
        print(f"\nstopped early: {store.stopped}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
