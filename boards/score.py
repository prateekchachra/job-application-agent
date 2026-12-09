#!/usr/bin/env python3
"""How well a posting fits, as a number with its reasons attached.

The brief lives in config.yaml in prose; the keywords that make it
machine-readable live in boards.json under "score". Three parts:

  role      4 one of the families the CV actually evidences - there is no
              point scoring a family you cannot write a resume for
            2 a plain software role with nothing against it - that is where
              AI and platform roles land
            0 off his stack (Java, C++, security, SRE, data platform...),
              too junior, or a management post
  location  2 the role is in one of his cities (or an Amsterdam-HQ board), or
              the Netherlands with the city unstated
            1 anywhere else he named, or a pan-EU remote role that merely
              permits one of them
  sponsor   whether the company is on the IND register of recognised sponsors.

Role is worth twice what location is, and that is the whole shape of it. He
set it on 2026-11-25: "React Native/Frontend/fullstack roles that suit my
resume are TOP PRIORITY, cities are the least priority atm, score the highest
for resume". So a React Native role in Stockholm (4+1=5) now outranks an AI
role in Amsterdam (2+2=4), which is the inversion he asked for - before that
morning location was worth as much as fit and Amsterdam won every tie.

Location keeps a point of spread, not three: Amsterdam and the other cities he
named are 2, the further ones and pan-EU remote are 1. His ranked order of
cities survives in `city_rank`, which breaks ties in rank() WITHOUT touching
the score - that is why the points can be this coarse. The tables are per
place, in boards.json under "score"."place_points" and "score"."city_points".

The sponsor part is not added to the score, because it isn't a matter of fit:
a company that can't sponsor him is a wall, not a worse match. Those roles are
marked `blocked`, and watch.py keeps them off the must-apply list and out of the
drafting queue.

How far that goes is his call, and he made it on 2026-11-10: **drop them
everywhere**. `require_sponsor` in boards.json says so - "always" blocks every
tier, "nl_only" would block only roles based in the Netherlands and leave
pan-EU remote ones in, on the grounds that he lives in Madrid already and may
need no Dutch permit for those. He chose "always": a company that can't sponsor
him can't give him the move to Amsterdam he's doing this for. sponsors.py has
the matching detail.

That whole argument is about the Netherlands, and only the Netherlands. He
lives in Madrid, so a role in Spain needs no permit from anybody, and the IND
register - a Dutch list - says nothing about a Spanish employer. Each place in
boards.json records `needs_sponsor` for exactly this reason: without it every
Barcelona company would be marked `blocked` for being absent from a register it
was never on, and the Barcelona list would come out empty. A place the config
doesn't know is assumed to need sponsorship, so an unrecognised one is never
quietly let through.

  python3 -I score.py "Senior Full-Stack Engineer" --tier city --company Mollie
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import configs

HERE = os.path.dirname(os.path.abspath(__file__))
# The Netherlands table, and the fallback for a place with none of its own.
LOCATION_POINTS = {"city": 2, "hq": 2, "country": 2, "eu_option": 1}
# What a role in one of the two families on his CV is worth. Read this rather
# than writing 4: watch.py, skills.py and register_walk.py all gate their lists
# on "is this full credit?", and when the number was 3 and hardcoded, four
# call sites had to be found by grep to change it.
FAMILY_ROLE_POINTS = 4
# Tiers where the role sits in the place itself, rather than merely allowing it.
NL_TIERS = ("city", "hq", "country")
DEFAULT_SPONSOR_RULE = "always"
DEFAULT_PLACE = "nl"

_PLACES = None


def rules(cfg=None):
    cfg = cfg or json.load(open(configs.path("boards.json")))
    return cfg.get("score", {})


def use_places(spec):
    """Pin the place table, for a test or a caller holding its own config.

    `places()` caches whatever boards.json is on the machine, which makes
    anything downstream of it - `permit_unverified`, the sponsor badge -
    untestable: a suite can pass `sc=` for the scoring block and still be
    reading one person's real geography. This is the seam. Pass None to go
    back to reading the file.
    """
    global _PLACES
    _PLACES = spec


def places(cfg=None):
    """The ranked places from boards.json, as {key: spec}. Order matters."""
    global _PLACES
    if cfg is not None:
        return (cfg.get("match") or {}).get("places") or {}
    if _PLACES is None:
        try:
            full = json.load(open(configs.path("boards.json")))
            _PLACES = (full.get("match") or {}).get("places") or {}
        except Exception:
            _PLACES = {}
    return _PLACES


def permit_unverified(place):
    """Does this place need a permit we have no register to check?

    `needs_sponsor: false` means two very different things. For Spain it means
    he needs nothing, because he lives there. For Germany, Poland and the
    Nordics it means the IND register - a Dutch list - cannot judge the
    question, while he, not being an EU citizen, would still need a permit.
    Reporting both as "not needed" would be misleading, so the place carries a
    `sponsor_note` and these roles are labelled unverified instead.
    """
    spec = places().get(place or DEFAULT_PLACE) or {}
    return bool(spec.get("sponsor_note"))


def needs_permit(place):
    """Does a role in this place need sponsorship? Unknown places: yes.

    Erring towards yes keeps an unrecognised place behind the same wall as the
    Netherlands, rather than quietly presenting roles he couldn't take.
    """
    if not place or place == DEFAULT_PLACE:
        return True
    spec = places().get(place)
    if spec is None:
        return True
    return bool(spec.get("needs_sponsor", True))


def ruled_out(company, sc):
    """The recorded reason for dropping this employer outright, or None.

    A company ruled out by hand must not keep reappearing because a new place
    was added - which is exactly what happened: a company dropped for not
    sponsoring walked straight back in the day a second country was wired,
    because that place's `needs_sponsor` is false and the Dutch register - the
    only one here - cannot judge a company in another country. The fix is NOT to gate
    permit-unverified places on that register: a German or Polish company's
    absence from it says nothing, and gating on it would block every role in
    those countries. It is this explicit, per-company list, held in
    boards.json under "score"."ruled_out", keyed on the company name with
    punctuation and spaces removed.
    """
    if not company:
        return None
    name = re.sub(r"[^a-z0-9]+", "", company.lower())
    for key, why in ((sc or {}).get("ruled_out") or {}).items():
        if key and key in name:
            return why
    return None


def city_of(matched, sc):
    """Which ranked city the matched location names, if any."""
    text = f" {(matched or '').lower()} "
    for city in ((sc or {}).get("city_rank") or []):
        if city and city in text:
            return city
    return None


def city_rank(matched, sc):
    """How near the front his city ranking puts this role. Lower is better.

    His order, 2026-11-15: Amsterdam, Barcelona, Madrid, Warsaw. Barcelona and
    Madrid are the same country, so a per-place table cannot separate them -
    and only 3 points exist for location, which cannot express four ranks
    without changing the score out of 6. So points stay coarse and this breaks
    the tie, the same way family_rank does.
    """
    order = (sc or {}).get("city_rank") or []
    city = city_of(matched, sc)
    return order.index(city) if city in order else len(order)


def location_points(tier, place=None, sc=None, matched=None):
    """Points for where the role is - at most 2, half of what fit is worth.

    A named city gets its own score from `city_points`. Since 2026-11-25 that
    table is nearly flat: Amsterdam, Barcelona and Madrid all score 2, the
    further cities he named and a merely-permitted pan-EU remote role score 1.
    Amsterdam no longer outscores Barcelona - it outranks it, in `city_rank`,
    which sorts roles the score has tied. One point is the widest gap any
    location can open, and fit is worth four, so no city can outweigh fit.
    Without a recognised city it falls back to the place's table, then to the
    Dutch one.
    """
    sc = sc or {}
    if tier in ("city", "hq"):
        city = city_of(matched, sc)
        points = (sc.get("city_points") or {}).get(city)
        if points is not None:
            return points
    table = (sc.get("place_points") or {}).get(place or DEFAULT_PLACE)
    if table and tier in table:
        return table[tier]
    # An unrecognised place falls back to the DUTCH table, which is what the
    # docstring has always claimed. It used to reach LOCATION_POINTS instead,
    # and that was harmless only while the two agreed: on 2026-11-26 the Dutch
    # table dropped to 1 and the hardcoded default stayed at 2, so an unknown
    # place would have scored HIGHER than Amsterdam itself.
    dutch = (sc.get("place_points") or {}).get(DEFAULT_PLACE)
    if dutch and tier in dutch:
        return dutch[tier]
    return LOCATION_POINTS.get(tier, 0)


_WORD_CACHE = {}


def _matches(text, term):
    """Does `term` appear in `text` (which is padded with spaces)?

    A term WRITTEN WITH surrounding spaces is matched literally, because the
    spacing is the author's way of pinning it: `" go "` in off_stack must not
    fire on "go-to-market". Any other term is matched on word boundaries, so
    `"ai"` catches "Senior AI Engineer" without catching "Maintenance Engineer
    Airside" - which it did, as a plain substring, until 2026-11-13.
    """
    if term != term.strip():
        return term in text
    pat = _WORD_CACHE.get(term)
    if pat is None:
        pat = _WORD_CACHE[term] = re.compile(
            r"(?<!\w)" + re.escape(term.strip()) + r"(?!\w)")
    return bool(pat.search(text))


def _hits(text, terms):
    return [t for t in terms if _matches(text, t)]


def families(title, sc):
    text = f" {(title or '').lower()} "
    return [name for name, terms in (sc.get("families") or {}).items()
            if _hits(text, terms)]


def family_rank(fams, sc):
    """How near the front a role's families put it. Lower is better.

    Both full-credit families score the same 4 points, which leaves a React
    Native role and a generic full-stack one indistinguishable by score. He
    asked on 2026-11-13 to keep mobile and full-stack on top, so
    `preferred_families` in boards.json orders them and this breaks the tie.
    Mobile leads it as of 2026-11-25, when he put React Native first in
    "React Native/Frontend/fullstack roles that suit my resume are TOP
    PRIORITY" - his CV is a React Native CV. This does not change the score,
    and since that morning it sorts AHEAD of city rank in rank().
    """
    preferred = (sc.get("preferred_families") or [])
    ranks = [preferred.index(f) for f in (fams or []) if f in preferred]
    return min(ranks) if ranks else len(preferred)


def backend_weighted(body, sc):
    """The phrase a posting uses when it says most of the work is backend.

    His ask, 2026-11-26: *"Flag the ones which say 'backend heavy' and give
    them the backend score, that's where I lack"* - and the evidence is his:
    **Preply's two roles were titled "(backend-heavy)" and "(back-end heavy)"
    and he was rejected from one**; Tebi's Senior Backend Engineer rejected
    him; Hadrian's "Fullstack Engineer" turned out to be *".NET backend and
    Next.js frontend, with most of your focus on backend development"* and was
    skipped by hand.

    **This is the first thing here that reads the posting BODY, and it is a
    deliberate exception.** CLAUDE.md records a decision NOT to demote a
    posting because its text names an `off_stack` term, because ".NET" among
    twenty nice-to-haves says nothing about the job. The difference is that
    these phrases are not technology mentions - they are the posting
    **stating its own weighting**. "Most of your focus on backend
    development" is the employer telling you the split. That is exactly the
    signal a keyword can carry, which is why it earns the exception that a
    bare technology name does not.

    Returns the matched phrase, or None.
    """
    hay = f" {(body or '').lower()} "
    for phrase in sc.get("backend_weighted") or []:
        if phrase.strip() and _matches(hay, phrase):
            return phrase.strip()
    return None


def native_only_mobile(title, body, sc):
    """True when a mobile role is NATIVE app work with no React Native in it.

    His rule, 2026-11-27: *"React native or brownfielding roles, native I
    don't think they'll take because of my resume gap"* - and he is right
    about the gap. His CV is **React Native** (Expo, TurboModules, Reanimated,
    Skia) plus **Swift/AudioKit and Kotlin/Oboe native MODULES**. That is not
    native app development, and "Senior iOS Engineer" at Monzo wants
    Swift/SwiftUI depth he cannot evidence.

    This mattered the moment Spain became priority #1: the `mobile` family
    matches bare `ios`, `android`, `swift` and `kotlin`, and family sorts
    before city, so **the top six must-apply picks became native iOS/Android
    roles** - Wizeline, Monzo twice, Trainline, Porsche Digital.

    A cross-platform signal anywhere - title or body - rescues it, because
    that is the brownfield case he asked to keep: adding React Native to an
    existing native app is precisely where his module work lives.

    `native_only` is a list of PHRASINGS, which only catches the platform where
    it sits before the noun. Two Backbase roles led straight past it into his
    2026-11-27 must-apply list - "Senior Ai Applied Engineer Android" and "Ai
    Applied Software Engineer Ios" - because neither contains "android
    engineer", and both come from a sitemap with an empty body, so there was no
    text to catch them with either. `native_platforms` closes that by matching
    the bare platform name, on the TITLE alone: a body is free to mention iOS
    and Android while describing a React Native job, but a title that names one
    is about that platform.
    """
    hay = f" {(title or '').lower()} {(body or '').lower()} "
    if any(_matches(hay, good) for good in sc.get("cross_platform") or []):
        return None
    for term in sc.get("native_only") or []:
        if term.strip() and _matches(hay, term):
            return term.strip()
    head = f" {(title or '').lower()} "
    for term in sc.get("native_platforms") or []:
        if term.strip() and _matches(head, term):
            return term.strip()
    return None


def role_score(title, sc, body=None):
    """(points, families, reasons).

    `body`, when given, is the posting's own text, read ONLY for an explicit
    backend-weighting phrase (see backend_weighted).
    """
    text = f" {(title or '').lower()} "
    junior = _hits(text, sc.get("too_junior") or [])
    if junior:
        return 0, [], [f"too junior ({junior[0].strip()})"]
    mgmt = _hits(text, sc.get("management") or [])
    if mgmt:
        return 0, [], [f"management ({mgmt[0].strip()})"]
    off = _hits(text, sc.get("off_stack") or [])
    fams = families(title, sc)
    if off and not fams:
        return 0, [], [f"off his stack ({off[0].strip()})"]
    if off and fams:
        # "Full Stack Engineer, Java" - a family hit, but the stack named isn't
        # one of his. Worth seeing, not worth leading with.
        return 2, fams, [f"{'/'.join(fams)}, but names {off[0].strip()}"]
    native = native_only_mobile(title, body, sc)
    if native and fams == ["mobile"]:
        # Mobile was the only reason this scored at all, and it is native.
        return 2, fams, [f"native mobile ({native}), no React Native named"]
    if native and "mobile" in fams:
        fams = [f for f in fams if f != "mobile"]
    # Backend weighting is REPORTED, never scored down, since 2026-11-27:
    # *"Yes, stop demoting"*. He confirmed C#/.NET APIs at AILY Labs and "a lot
    # of BE work" at Taxfix the same day, and built a backend-leaning resume
    # (Resume_Embet.pdf) that leads with "Senior Backend / Full-Stack Engineer".
    # His 2026-11-26 instruction had been the opposite - demote them, *"that's
    # where I lack"* - so this reverses it on his word. The flag he asked for in
    # that same message survives: the phrase still reaches the report, so he can
    # see what a posting says about the split and judge it himself.
    heavy = backend_weighted(body, sc) if body else None
    if fams:
        why = '/'.join(fams)
        return FAMILY_ROLE_POINTS, fams, [
            f'{why}, and the posting says "{heavy}"' if heavy else why]
    if heavy:
        return 2, [], [f'software role; the posting says "{heavy}"']
    return 2, [], ["software role, nothing against it"]


def score(title, tier, company=None, register=None, sponsor_name=None, sc=None,
          place=None, needs_sponsor=None, matched_location=None, body=None):
    """A dict: score, parts, families, sponsor, blocked, why.

    `place` is a key from boards.json's "match"."places" ("nl", "es"); None
    means the Netherlands, so every existing caller scores exactly as before.
    `needs_sponsor` overrides the place's own setting, for a caller that has
    already read it. `matched_location` is the location text the posting
    gave, used to tell Amsterdam from Barcelona from Madrid; it is NOT
    called `matched`, because this function already binds that name to the
    sponsor-register match and shadowing it silently broke the city rank.
    """
    sc = sc if sc is not None else rules()
    loc = location_points(tier, place, sc, matched_location)
    role, fams, why = role_score(title, sc, body=body)
    text = f" {(title or '').lower()} "
    senior = bool(_hits(text, sc.get("seniority_bonus") or []))

    conf, matched, kvk = "unknown", None, None
    if register is not None and company:
        conf, matched, kvk = register.lookup(company, sponsor_name)

    dropped = ruled_out(company, sc)
    rule = sc.get("require_sponsor", DEFAULT_SPONSOR_RULE)
    permit = needs_permit(place) if needs_sponsor is None else bool(needs_sponsor)
    blocked = (conf == "none" and permit
               and (rule == "always" or tier in NL_TIERS))
    # Native-only mobile is SKIPPED, not merely demoted - his call on
    # 2026-11-27: *"Skip native, no one'll take me I'm sure."* It reached
    # role_score as a 2-point demotion first; he went further the same
    # afternoon. Blocked, so it leaves the lists entirely rather than sitting
    # mid-table. Only when mobile was the ONLY reason it scored: a native term
    # beside a full-stack hit keeps the full-stack family and is not blocked.
    native_skip = (native_only_mobile(title, body, sc)
                   if fams == ["mobile"] or not fams else None)
    if native_skip and fams == ["mobile"]:
        blocked = True
        why = why + [f"skipped: native mobile ({native_skip}), his resume gap"]
    if dropped:
        # His own decision outranks the register either way.
        blocked = True
        why = why + [f"ruled out: {dropped}"]
    elif blocked:
        why = why + ["not on the IND sponsor register"]
    elif conf == "none" and not permit and permit_unverified(place):
        why = why + ["permit needed but unverifiable - no register for this country"]
    elif conf == "none" and not permit:
        # Deliberately SILENT since 2026-12-01. He asked why the report still
        # carried IND sponsor material under a Spain-only search, and this
        # clause was 24 of the 30 must-apply rows saying the same thing. With
        # every searched place needing no sponsorship it carries no
        # information at all; it only earned its keep when the list mixed
        # Dutch roles in. If a place that needs a permit comes back, the two
        # branches above still speak up, and they are the informative ones.
        pass
    elif conf == "none":
        why = why + ["no Dutch sponsorship (fine if he stays in Madrid)"]

    return {
        "score": loc + role,
        "city": city_of(matched_location, sc),
        "city_rank": city_rank(matched_location, sc),
        "family_rank": family_rank(fams, sc),
        "place": place or DEFAULT_PLACE,
        "needs_sponsor": permit,
        "permit_unverified": permit_unverified(place),
        "location_points": loc,
        "role_points": role,
        "families": fams,
        "senior": senior,
        "sponsor": conf,
        "sponsor_name": matched,
        "sponsor_kvk": kvk,
        "blocked": blocked,
        "ruled_out": dropped,
        "why": "; ".join(why),
    }


def posted_on(row):
    """The best date we have for this role: when it was posted, else when we
    first saw it. The three ATS APIs give no posting date at all, so for 46 of
    the boards `first_seen` is the only date there is."""
    return row.get("posted") or row.get("first_seen") or ""


def recency(row):
    """Sort value for "fresh/latest ones first" - lower is newer.

    He asked for this on 2026-11-16. It is a TIEBREAK, not a new priority: he
    said in the same breath that Amsterdam is still first, so score and city
    rank are untouched and this only orders roles they have already tied -
    where the fallback used to be the company's name in the alphabet, which
    was arbitrary. A stale posting is likelier to be filled, so among equals
    the newest is the one worth his time.
    """
    date = posted_on(row)
    digits = re.sub(r"[^0-9]", "", date)[:8]
    return -int(digits) if len(digits) == 8 else 0


def rank(rows, limit=None):
    """Best first: unblocked, then score, then his preferred families, then
    his city ranking, then seniority, then freshest.

    Family came AFTER city until 2026-11-25, on the grounds that location was
    the first thing he ranked. That morning he reversed it - "cities are the
    least priority atm" - so fit now sorts first and city only separates roles
    that tie on both score and family, such as two React Native roles in
    Barcelona and Madrid. Freshness comes last of the meaningful keys and
    replaced an alphabetical fallback."""
    out = sorted(rows, key=lambda r: (
        r["scored"]["blocked"],
        -r["scored"]["score"],
        r["scored"].get("family_rank", 99),
        r["scored"].get("city_rank", 99),
        not r["scored"]["senior"],
        recency(r),
        r.get("company") or "",
        r.get("title") or "",
    ))
    return out[:limit] if limit else out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("title")
    ap.add_argument("--tier", default="city",
                    choices=list(LOCATION_POINTS) + ["none"])
    ap.add_argument("--company")
    ap.add_argument("--no-register", action="store_true")
    a = ap.parse_args()
    reg = None
    if a.company and not a.no_register:
        import sponsors
        reg = sponsors.get()
    print(json.dumps(score(a.title, a.tier, a.company, reg), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
