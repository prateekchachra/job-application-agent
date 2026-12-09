#!/usr/bin/env python3
"""What to learn next, measured from the postings rather than guessed.

Every posting these sources return now carries its own description (the three
ATS APIs hand it over in the listing request; jobthing.nl has it in JSON-LD).
That makes "which technologies does Amsterdam actually ask for" a countable
question instead of an opinion.

Two counts, because they answer different things:

  in his families   roles he would actually apply to - scored 3 for role fit
                    and not visa-blocked. This decides what to learn, because
                    learning Java to get a Java job he doesn't want is wasted.
  the wider market  every match. A small in-family sample needs a tiebreaker.

Companies, not postings: ClickHouse has twenty roles open and names ClickHouse
in all of them, which says nothing about the market. `ignore` in skills.json
drops that kind of noise and the language pivots that aren't worth his time,
each with the reason written down.

`has` is what his CV evidences - nothing else. Everything in demand that isn't
in `has` and isn't ignored is a gap, and the gaps get a five-step ladder, one
step a morning.

  python3 -I skills.py              # today's step, and the ranking behind it
  python3 -I skills.py --demand     # the full table
  python3 -I skills.py --advance    # mark today's step done, move to the next
  python3 -I skills.py --pick Go    # switch focus
  python3 -I skills.py --reset
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import configs
import score as scoring  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = configs.path("skills.json")
STATE = os.path.join(HERE, "state", "skills.json")
CURRENT = os.path.join(HERE, "state", "current.json")


def config():
    with open(CONFIG) as f:
        return json.load(f)


def _state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"day": 0, "skill": None, "step": 0, "done": []}


def _save(st):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f, indent=2)
    os.replace(tmp, STATE)


def demand(rows=None, cfg=None, in_family_only=False):
    """{skill: (companies, postings)} counted over the given rows."""
    cfg = cfg or config()
    if rows is None:
        rows = [r for items in json.load(open(CURRENT)).values() for r in items]
    posts = []
    for r in rows:
        s = r.get("scored") or {}
        if in_family_only and (s.get("role_points") != scoring.FAMILY_ROLE_POINTS
                               or s.get("blocked")):
            continue
        posts.append((r.get("company") or "?",
                      f"{r.get('title') or ''} {r.get('text') or ''}".lower()))
    out = {}
    for name, pats in (cfg.get("vocabulary") or {}).items():
        rx = re.compile("|".join(pats))
        cos, n = set(), 0
        for company, text in posts:
            if rx.search(text):
                cos.add(company)
                n += 1
        if n:
            out[name] = (len(cos), n)
    return out, len(posts)


def gaps(rows=None, cfg=None):
    """[(skill, in_family_companies, market_companies, postings)], best first."""
    cfg = cfg or config()
    has = set(cfg.get("has") or [])
    ignore = cfg.get("ignore") or {}
    family, _ = demand(rows, cfg, in_family_only=True)
    market, _ = demand(rows, cfg, in_family_only=False)
    out = []
    for name, (cos, n) in market.items():
        if name in has or name in ignore:
            continue
        out.append((name, family.get(name, (0, 0))[0], cos, n))
    # What roles he wants ask for first; the wider market breaks ties.
    out.sort(key=lambda x: (-x[1], -x[2], -x[3], x[0]))
    return out


def ladder(skill, cfg=None):
    cfg = cfg or config()
    return (cfg.get("ladders") or {}).get(skill) or cfg.get("generic_ladder") or []


def today(rows=None, cfg=None, advance=False):
    """The day's goal. (skill, step_number, text, why, next_up, state)."""
    cfg = cfg or config()
    st = _state()
    ranked = gaps(rows, cfg)
    if not ranked:
        return None

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if advance and st.get("skill"):
        st["done"].append({"skill": st["skill"], "step": st["step"] + 1,
                           "on": stamp})
        st["step"] += 1
        st["day"] = st.get("day", 0) + 1

    # Finished a ladder, or nothing chosen yet: take the top gap not yet done.
    finished = {d["skill"] for d in st.get("done", [])
                if d["step"] >= len(ladder(d["skill"], cfg))}
    if not st.get("skill") or st["step"] >= len(ladder(st["skill"], cfg)):
        nxt = next((g[0] for g in ranked if g[0] not in finished), ranked[0][0])
        st["skill"], st["step"] = nxt, 0

    steps = ladder(st["skill"], cfg)
    text = steps[min(st["step"], len(steps) - 1)]
    row = next((g for g in ranked if g[0] == st["skill"]), None)
    why = ""
    if row:
        _, fam, mkt, posts = row
        why = (f"named by {fam} of the companies with roles you'd actually apply "
               f"to, and by {mkt} companies across {posts} postings in all"
               if fam else
               f"named by {mkt} companies across {posts} postings, though none "
               f"of them in your families yet")
    upcoming = [g[0] for g in ranked if g[0] != st["skill"]][:3]
    if advance:
        _save(st)
    return st["skill"], st["step"] + 1, len(steps), text, why, upcoming


def section(rows=None, cfg=None):
    """The report's Upskill block, as markdown lines."""
    got = today(rows, cfg)
    if not got:
        return []
    skill, step, total, text, why, upcoming = got
    lines = [f"## Upskill - {skill}, step {step} of {total}", "",
             f"**Today:** {text}", ""]
    if why:
        lines += [f"Why {skill}: {why}.", ""]
    if upcoming:
        lines += [f"After this ladder: {', '.join(upcoming)}.", ""]
    lines += ["_`python3 -I skills.py --advance` when it's done; "
              "`--pick <skill>` to switch._", ""]
    return lines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demand", action="store_true")
    ap.add_argument("--advance", action="store_true")
    ap.add_argument("--pick")
    ap.add_argument("--reset", action="store_true")
    a = ap.parse_args()
    cfg = config()

    if a.reset:
        _save({"day": 0, "skill": None, "step": 0, "done": []})
        print("reset.")
        return 0
    if a.pick:
        names = set(cfg.get("vocabulary") or {})
        if a.pick not in names:
            print(f"{a.pick!r} isn't in skills.json's vocabulary.", file=sys.stderr)
            return 1
        st = _state()
        st["skill"], st["step"] = a.pick, 0
        _save(st)
        print(f"focus is now {a.pick}, step 1.")

    if a.demand:
        family, nfam = demand(cfg=cfg, in_family_only=True)
        market, nall = demand(cfg=cfg, in_family_only=False)
        has = set(cfg.get("has") or [])
        ignore = cfg.get("ignore") or {}
        print(f"{nfam} postings in a scored family, {nall} matches in all\n")
        print(f"{'skill':<22}{'yours':>10}{'market':>8}{'posts':>7}  ")
        for name, (cos, n) in sorted(market.items(),
                                     key=lambda kv: (-kv[1][0], -kv[1][1])):
            tag = ("HAS" if name in has else
                   f"ignored: {ignore[name]}" if name in ignore else "gap")
            print(f"  {name:<20}{family.get(name, (0,))[0]:>10}{cos:>8}{n:>7}  {tag}")
        return 0

    got = today(advance=a.advance)
    if not got:
        print("no gaps found - is state/current.json populated?")
        return 0
    skill, step, total, text, why, upcoming = got
    print(f"\n{skill} - step {step} of {total}\n")
    print(f"  {text}\n")
    if why:
        print(f"  why: {why}")
    if upcoming:
        print(f"  after this: {', '.join(upcoming)}")
    if a.advance:
        print("\n  marked done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
