#!/usr/bin/env python3
"""Find which ATS a company uses, and add its board to boards.json.

Because none of these systems has a cross-company search, boards.json is the
search space. This probes a company name across every permitted provider and
tells you which one it's on.

  python3 -I add_board.py adyen              # which provider, if any?
  python3 -I add_board.py adyen --add        # add it where it was found
  python3 -I add_board.py a b c --add        # several at once
  python3 -I add_board.py glovo --place es   # count Spanish roles, not Dutch

The slug is the company's board name: the last part of jobs.ashbyhq.com/<slug>,
job-boards.greenhouse.io/<slug> or jobs.lever.co/<slug>.

--place names which of boards.json's places this company sits in, and does two
things: the eligible-roles count is measured against that place, and a board
whose locations are all vague is recorded with `hq_place`, so "Headquarters" on
a Barcelona company's board isn't read as Amsterdam.
"""
import argparse, json, os, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import configs
import providers

HERE = os.path.dirname(os.path.abspath(__file__))
BOARDS = configs.path("boards.json")

VAGUE_WORDS = ("headquarters", "hq", "office", "netherlands", "nederland", "")


def place_terms(cfg, place):
    """(terms that count as this place, label) from boards.json's places."""
    spec = ((cfg.get("match") or {}).get("places") or {}).get(place) or {}
    terms = [t.strip().lower() for t in
             (spec.get("cities") or []) + (spec.get("region") or []) if t.strip()]
    return terms or ["amsterdam"], spec.get("label") or place


def describe(jobs, terms):
    counts = {}
    for j in jobs:
        key = (j.get("primary") or ["?"])[0]
        counts[key] = counts.get(key, 0) + 1
    top = sorted(counts.items(), key=lambda x: -x[1])[:6]
    eligible = sum(1 for j in jobs
                   if any(t in " ".join((j.get("primary") or []) +
                                        (j.get("secondary") or [])).lower()
                          for t in terms))
    vague = all(k.strip().lower() in VAGUE_WORDS for k in counts)
    return top, eligible, vague


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("slugs", nargs="+")
    ap.add_argument("--add", action="store_true", help="write what we find into boards.json")
    ap.add_argument("--place", default="nl",
                    help="which place in boards.json this company sits in "
                         "(nl, es); decides what the eligible count measures "
                         "and what a vague board's hq_place becomes")
    args = ap.parse_args()

    cfg = json.load(open(BOARDS))
    terms, place_label = place_terms(cfg, args.place)
    known = {(b.get("provider", "ashby"), b["slug"].lower()) for b in cfg["boards"]}
    added = []

    for slug in args.slugs:
        print(f"\n{slug}:")
        hits = []
        for provider in providers.FETCHERS:
            if (provider, slug.lower()) in known:
                print(f"  {provider:<11} already in boards.json")
                continue
            # A PROVIDER SLUG CAN BE CASE-SENSITIVE, and probing one spelling
            # hid a real board for two days: `coda` 404s on Lever while
            # **`Coda`** has 16 roles, 4 of them Amsterdam. CLAUDE.md had it
            # recorded as "not on any permitted provider under the obvious
            # slug" on the strength of the lowercase probe alone. So try the
            # spelling as given, then capitalised, then lower.
            tried, jobs, status, found_as = [], None, None, slug
            for cand in dict.fromkeys([slug, slug.capitalize(), slug.lower()]):
                jobs, _etag, status = providers.fetch(provider, cand, None)
                time.sleep(providers.DELAY_SECONDS)
                tried.append(f"{cand}:{status}")
                if status == 200 and jobs is not None:
                    found_as = cand
                    break
            if status != 200 or jobs is None:
                print(f"  {provider:<11} no board ({', '.join(tried)})")
                continue
            if found_as != slug:
                print(f"  {provider:<11} NOTE: found as {found_as!r}, "
                      f"not {slug!r} - the slug is case-sensitive")
                slug = found_as
            listed = [j for j in jobs if j.get("listed")]
            top, eligible, vague = describe(listed, terms)
            print(f"  {provider:<11} FOUND: {len(listed)} roles, "
                  f"{eligible} matching {place_label}")
            print(f"  {'':<11} top locations: "
                  f"{', '.join(f'{k} ({v})' for k, v in top)}")
            if vague:
                print(f"  {'':<11} NOTE: vague locations - consider "
                      f"hq_is_amsterdam: true with hq_place: {args.place}")
            hits.append((provider, vague, eligible))

        if not hits:
            print("  not on any provider we're allowed to use under that slug.")
            print("  (SmartRecruiters and Recruitee forbid this in robots.txt, so a")
            print("   company on either is out of reach - check its careers page by hand.)")
            continue

        if args.add:
            for provider, vague, _eligible in hits:
                entry = {"provider": provider, "slug": slug,
                         "name": slug.capitalize(),
                         "hq_is_amsterdam": bool(vague)}
                if args.place != "nl":
                    entry["hq_place"] = args.place
                cfg["boards"].append(entry)
                added.append(f"{provider}/{slug}")
                print(f"  added as {provider}/{slug}")

    if added:
        cfg["boards"].sort(key=lambda b: (b.get("provider", "ashby"), b["slug"]))
        with open(BOARDS, "w") as f:
            json.dump(cfg, f, indent=2)
        print(f"\nboards.json now has {len(cfg['boards'])} boards: {', '.join(added)} added.")
        print("Fix the 'name' fields if the capitalisation looks wrong.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
