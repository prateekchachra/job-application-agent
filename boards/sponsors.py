#!/usr/bin/env python3
"""The IND register of recognised sponsors - who can hire a non-EU candidate.

If the candidate requires visa sponsorship then a role at a company that is
not on this register is a role they cannot take, so `require_sponsor` in
boards.json gates on it. Note the register answers "CAN this company sponsor",
which is not the same question as "will they, for this role". The register is a single public
HTML table of ~13,000 organisations with their KVK numbers:

  https://ind.nl/en/public-register-recognised-sponsors/public-register-work

robots.txt (checked 2026-11-10) allows it: the Disallow list covers /admin,
/search and Drupal internals, nothing on this path, and declares no
Crawl-delay. We still keep providers.DELAY_SECONDS between requests and cache
the parsed table for a week, so a daily run normally makes no request at all.

  python3 -I sponsors.py --refresh          # re-download the register
  python3 -I sponsors.py Mollie Adyen       # look up names
  python3 -I sponsors.py --check-boards     # every company in boards.json
  python3 -I sponsors.py --probe elastic    # substring search, for aliases

A lookup answers "exact", "likely" or "none". "likely" means the register holds
a name that differs only by a legal or regional suffix - good enough to rank a
role, not good enough to state as fact. Never report "none" as proof that a
company won't sponsor: it may be registered under a parent's name. Miro is on
the register as "RealtimeBoard" and Elastic as "elasticsearch B.V.", which no
name-matching can guess - that's what the `sponsor_name` field on a board entry
in boards.json is for. Use --probe to find the legal name, then record it there.

And it only answers the question for a job IN the Netherlands. A pan-EU remote
role he could do from Madrid may need no Dutch permit at all, so watch.py treats
a missing sponsor as decisive for Amsterdam/NL roles and advisory for EU-remote
ones.
"""
import argparse
import html
import json
import os
import re
import sys
import unicodedata
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import configs
import providers

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "state", "sponsors.json")
URL = ("https://ind.nl/en/public-register-recognised-sponsors/"
       "public-register-work")
MAX_AGE_DAYS = 7

# Dropped before comparing, so "Mollie B.V." and "Mollie" are the same company.
SUFFIXES = {
    "bv", "b", "v", "nv", "n", "holding", "holdings", "beheer", "nederland",
    "netherlands", "the", "europe", "european", "emea", "international",
    "global", "group", "cv", "vof", "coop", "ua", "sa", "se", "gmbh", "ltd",
    "limited", "inc", "llc", "corp", "corporation", "company", "and",
}


def _norm(name):
    """A company name reduced to its distinctive words, in order."""
    s = unicodedata.normalize("NFKD", (name or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", " ", s)
    words = [w for w in s.split() if w and w not in SUFFIXES]
    return " ".join(words)


def _parse(page):
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S):
        cells = [html.unescape(re.sub(r"<[^>]+>", " ", c)).strip()
                 for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)]
        cells = [re.sub(r"\s+", " ", c) for c in cells]
        if len(cells) < 2:
            continue
        name, kvk = cells[0], cells[1]
        if not name or not re.fullmatch(r"\d{6,12}", kvk or ""):
            continue          # skips the header row and any stray markup
        rows.append({"name": name, "kvk": kvk})
    return rows


def _download():
    req_headers = {"User-Agent": providers.UA, "Accept": "text/html"}
    import urllib.request
    req = urllib.request.Request(URL, headers=req_headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def load(refresh=False, quiet=True):
    """The cached register, re-downloaded when stale or asked."""
    cached = None
    try:
        with open(STATE) as f:
            cached = json.load(f)
    except (OSError, ValueError):
        cached = None

    fresh_enough = False
    if cached and cached.get("fetched"):
        try:
            age = datetime.now(timezone.utc) - datetime.fromisoformat(
                cached["fetched"])
            fresh_enough = age < timedelta(days=MAX_AGE_DAYS)
        except ValueError:
            fresh_enough = False

    if cached and fresh_enough and not refresh:
        return cached

    try:
        rows = _parse(_download())
    except Exception as e:
        if cached:
            if not quiet:
                print(f"IND register unreachable ({e}); using the cached copy "
                      f"from {cached.get('fetched', '?')}", file=sys.stderr)
            return cached
        raise
    if len(rows) < 1000:
        # The page changed shape. Keep whatever we had rather than trust this.
        if cached:
            if not quiet:
                print(f"IND page parsed to only {len(rows)} rows; keeping the "
                      f"cached copy", file=sys.stderr)
            return cached
        raise SystemExit(f"IND page parsed to only {len(rows)} rows - the "
                         f"table's markup has probably changed.")

    data = {
        "source": URL,
        "fetched": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "count": len(rows),
        "sponsors": rows,
    }
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, STATE)
    return data


class Register:
    def __init__(self, data):
        self.fetched = data.get("fetched")
        self.count = data.get("count", 0)
        self._rows = list(data.get("sponsors", []))
        self._exact = {}
        self._first = {}
        for row in data.get("sponsors", []):
            key = _norm(row["name"])
            if not key:
                continue
            self._exact.setdefault(key, row)
            self._first.setdefault(key.split()[0], []).append((key, row))

    def probe(self, text):
        """Every registered name containing `text`. For finding legal names."""
        t = (text or "").lower()
        return [row["name"] for row in self._rows if t in row["name"].lower()]

    def lookup(self, company, override=None):
        """(confidence, matched name, kvk). confidence: exact | likely | none.

        `override` is a board's `sponsor_name`: the legal entity, when it is
        nothing like the trading name. A named override that isn't on the
        register is still "none" - it is a correction, not an assertion.
        """
        key = _norm(override or company)
        if not key:
            return "none", None, None
        hit = self._exact.get(key)
        if hit:
            return "exact", hit["name"], hit["kvk"]
        # Same leading word, and whatever differs is only a suffix we strip.
        for cand_key, row in self._first.get(key.split()[0], []):
            a, b = key.split(), cand_key.split()
            if a[:len(b)] == b or b[:len(a)] == a:
                return "likely", row["name"], row["kvk"]
        return "none", None, None


def get(refresh=False, quiet=True):
    return Register(load(refresh=refresh, quiet=quiet))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("companies", nargs="*")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--check-boards", action="store_true")
    ap.add_argument("--probe", metavar="TEXT",
                    help="list registered names containing TEXT")
    a = ap.parse_args()

    reg = get(refresh=a.refresh, quiet=False)
    print(f"{reg.count} recognised sponsors, fetched {reg.fetched}")

    if a.probe:
        hits = reg.probe(a.probe)
        print(f"\n{len(hits)} name(s) containing {a.probe!r}:")
        for h in hits[:40]:
            print("  ", h)
        return 0

    names = [(n, None) for n in a.companies]
    if a.check_boards:
        cfg = json.load(open(configs.path("boards.json")))
        names += [(b.get("name", b["slug"]), b.get("sponsor_name"))
                  for b in cfg["boards"]]
    if not names:
        return 0

    print()
    counts = {"exact": 0, "likely": 0, "none": 0}
    for name, override in names:
        conf, matched, kvk = reg.lookup(name, override)
        counts[conf] += 1
        if conf == "none":
            print(f"  {name:<24} NOT FOUND - try --probe, or check the parent")
        else:
            print(f"  {name:<24} {conf:<6} {matched} (KVK {kvk})")
    print(f"\nexact {counts['exact']}, likely {counts['likely']}, "
          f"not found {counts['none']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
