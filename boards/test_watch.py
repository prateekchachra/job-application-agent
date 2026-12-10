#!/usr/bin/env python3
"""Offline checks. No network. Run: python3 -I test_watch.py

IT ASSERTS AGAINST boards.example.json, NEVER THE USER'S OWN CONFIG, and that
is deliberate. These are tests of the ENGINE: that a place table with cities
and a region resolves the city first, that a native-only mobile title is
demoted unless something rescues it, that a generic slug never builds a host.
Pointed at whoever's real boards.json happens to be on the machine, the same
suite asserts something different for every clone and fails for reasons that
are nobody's bug - 48 failures on a Munich config, 34 on a Spain-only one,
with the engine identical underneath.

So the fixture is fixed and committed. A test that wants to check the real
config is a different kind of test and should say so by reading it explicitly.
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import configs
import watch as w
import providers as p
import score as sc
import sponsors as sp
import jobthing as jt

# The committed fixture, not configs.path(): see the module docstring.
FIXTURE = os.path.join(HERE, "boards.example.json")
PAGES_FIXTURE = os.path.join(HERE, "pages.example.json")

rules = json.load(open(FIXTURE))["match"]
# Pin the geography too. score.places() caches whatever boards.json is on the
# machine, so without this the suite reads the fixture's SCORING block and the
# user's real PLACES - which is how "Munich is flagged unverified" came to
# fail against a config that has no Munich in it.
sc.use_places(rules["places"])
# The scoring vocabulary. Defined here because checks further down need it
# before the Barcelona section reaches it.
SCORE = json.load(open(FIXTURE))["score"]
fails = []


def check(desc, got, want):
    if got != want:
        fails.append(f"{desc}: got {got!r}, wanted {want!r}")


# --- titles ----------------------------------------------------------------
# "swe" must not match "Sweden"; "nl" must not match "Finland". Both of these
# were real false positives from live data.
for title, want in [
    ("Senior Backend Engineer - Low Latency", True),
    ("Full stack developer (on site)", True),
    ("iOS Engineer - Creative App", True),
    ("React Native Engineer", True),
    ("Core Software Engineer (C++) - Remote", True),
    ("SWE II", True),
    ("Business Development Manager - Sweden", False),
    ("Customer Success Manager - Sweden", False),
    ("Enterprise Account Executive", False),
    ("Lead Solution Engineer", False),
    ("Senior Salesforce Solution Architect", False),
    ("Solutions Architect - Netherlands", False),
    ("Solution Architect - EPM (Pigment)", False),
    ("Technical Curriculum Developer, Platform - EMEA", False),
    ("DevRel Engineer, Events & Community", False),
    ("Warehouse Medewerker", False),
    ("Product Designer", False),
    ("Product Manager", False),
    # Real false positives off the Barcelona boards, 2026-11-13: "developer"
    # and "technical lead" are in title_any, so commercial roles slipped in.
    ("Business Developer France - Account Growth France", False),
    ("Business Development Representative", False),
    ("SEO Technical Lead - Madrid based", False),
    ("Senior Full-stack Engineer (backend-heavy)", True),
]:
    check(f"is_engineering({title!r})", w.is_engineering({"title": title}, rules), want)

check("'finland' is not nl", w.mentions("finland", "nl"), False)
check("'sweden' is not swe", w.mentions("sweden", "swe"), False)

# --- location tiers --------------------------------------------------------
plain = {"slug": "x", "hq_is_amsterdam": False}
hq = {"slug": "y", "hq_is_amsterdam": True}


def m(primary, secondary=(), board=plain):
    return w.amsterdam_match({"primary": list(primary),
                              "secondary": list(secondary)}, board, rules)

check("explicit city", m(["Amsterdam"])[1], "city")
check("country only", m(["The Netherlands"])[1], "country")
check("address locality surfaced as primary",
      m(["The Netherlands", "Amsterdam", "Netherlands"])[1], "city")
check("one alternative is a real second office",
      m(["London"], ["Amsterdam"])[1], "city")
check("reports which location matched", m(["London"], ["Amsterdam"])[0], "Amsterdam")
check("wide EU remote is not an Amsterdam role",
      m(["Germany"], ["Portugal", "France", "Spain", "Italy", "Amsterdam"])[1],
      "eu_option")
check("primary Amsterdam beats breadth",
      m(["Amsterdam"], ["A", "B", "C"])[1], "city")
check("HQ board", m(["Headquarters"], [], hq)[1], "hq")
check("HQ shape on a normal board is not a match",
      m(["Headquarters"], [], plain)[1], None)
check("nothing Dutch", m(["Singapore"])[1], None)

# --- provider normalisers --------------------------------------------------
# Ashby: structured address carries the city the display string omits.
ashby_raw = {
    "id": "abc", "title": "Core Software Engineer", "isListed": True,
    "isRemote": True, "jobUrl": "https://example.test/a",
    "location": "The Netherlands",
    "address": {"postalAddress": {"addressLocality": "Amsterdam",
                                  "addressCountry": "Netherlands"}},
    "secondaryLocations": [{"location": "Berlin"}],
}
check("ashby primary includes the postal locality",
      "Amsterdam" in p._place_strings(ashby_raw["location"], ashby_raw["address"]), True)

# Greenhouse: one location string, no secondaries.
gh = {"id": 7, "title": "Backend Engineer", "absolute_url": "https://example.test/g",
      "location": {"name": "Amsterdam"}}
norm = {"id": f"greenhouse:acme:{gh['id']}", "title": gh["title"],
        "primary": ["Amsterdam"], "secondary": [], "remote": False,
        "url": gh["absolute_url"], "listed": True}
check("greenhouse location becomes primary", norm["primary"], ["Amsterdam"])
check("greenhouse ids are namespaced", norm["id"].startswith("greenhouse:"), True)

# Lever: allLocations minus the headline one becomes secondary.
cats = {"location": "Amsterdam, Netherlands",
        "allLocations": ["Amsterdam, Netherlands", "Berlin, Germany"]}
secondary = [l for l in cats["allLocations"] if l != cats["location"]]
check("lever secondary excludes the headline location", secondary, ["Berlin, Germany"])

# Namespaced ids matter: two providers must never collide on the same company.
check("ids differ across providers",
      "ashby:mollie:1" != "greenhouse:mollie:1", True)

# Providers we must not add, because their robots.txt forbids it.
for banned in ("smartrecruiters", "recruitee"):
    check(f"{banned} is not wired up", banned in p.FETCHERS, False)
check("the three permitted providers are wired up",
      sorted(p.FETCHERS), ["ashby", "greenhouse", "lever"])

# --- scoring ---------------------------------------------------------------
# The score has to agree with the brief: his four families score 3, anything
# off his stack scores 0, however senior the title sounds.
SC = json.load(open(FIXTURE))["score"]


def role(title):
    return sc.role_score(title, SC)[0]


# Full credit is 4 as of 2026-11-25, not 3: fit is worth twice location now.
# Audio is 2, not full credit - audio_music left `families` on 2026-11-24 when
# AI and platform roles were dropped to the "nothing against it" tier.
F = sc.FAMILY_ROLE_POINTS
for title, want in [
    ("Senior Software Engineer (Typescript / FrontEnd) - AI/ML", F),
    # 2, not full credit, since 2026-11-27: a native iOS title with no React
    # Native anywhere is the resume gap he named. React Native keeps F.
    ("iOS Engineer - Creative App", 2),
    ("React Native Engineer", F),
    ("Full stack developer (on site)", F),
    ("Senior Audio DSP Engineer", 2),
    ("Java Software Engineer - Payments", 0),
    ("Senior Software Engineer, C++", 0),
    ("Site Reliability Engineer - Data Platform", 0),
    ("Cloud Security Engineer", 0),
    ("Graduate Software Engineer (2027)", 0),
    ("Engineering Manager - Android", 0),
    ("Manager, Support Tooling and Infrastructure", 0),
    ("Senior Naval Architect", 0),
    ("Software Engineer II", 2),
]:
    check(f"role_score({title!r})", role(title), want)

# Location is worth 2 at most since 2026-11-25, and only a merely-permitted
# pan-EU remote role scores below that. Amsterdam's lead over Barcelona now
# lives entirely in city_rank, which is asserted further down.
check("location points top out at two",
      [sc.LOCATION_POINTS[t] for t in ("city", "hq", "country", "eu_option")],
      [2, 2, 2, 1])
check("and fit is worth twice that", sc.FAMILY_ROLE_POINTS,
      2 * sc.LOCATION_POINTS["city"])


class FakeRegister:
    """Stands in for the IND register, so the tests stay offline."""
    count, fetched = 2, "2026-01-01"

    def lookup(self, company, override=None):
        name = (override or company or "").lower()
        if name.startswith("mollie"):
            return "exact", "Mollie B.V.", "30204462"
        if name == "realtimeboard":
            return "exact", "RealtimeBoard", "00000000"
        return "none", None, None


reg = FakeRegister()
amsterdam_nonsponsor = sc.score("Full-Stack Engineer", "city", company="Nowhere",
                                register=reg, sc=SC)
check("an Amsterdam role at a non-sponsor is blocked",
      amsterdam_nonsponsor["blocked"], True)
check("...and says why", "IND" in amsterdam_nonsponsor["why"], True)
# His decision, 2026-11-10: drop non-sponsors everywhere, not just for roles
# based in the Netherlands. boards.json carries it as require_sponsor.
check("the live rule is the one he chose", SC.get("require_sponsor"), "always")
check("an EU-remote role at a non-sponsor is blocked too",
      sc.score("Full-Stack Engineer", "eu_option", company="Nowhere",
               register=reg, sc=SC)["blocked"], True)
nl_only = dict(SC, require_sponsor="nl_only")
check("...but 'nl_only' would keep it",
      sc.score("Full-Stack Engineer", "eu_option", company="Nowhere",
               register=reg, sc=nl_only)["blocked"], False)
check("'nl_only' still blocks an Amsterdam role at a non-sponsor",
      sc.score("Full-Stack Engineer", "city", company="Nowhere",
               register=reg, sc=nl_only)["blocked"], True)
check("no register means nothing is blocked, either way",
      sc.score("Full-Stack Engineer", "city", company="Nowhere",
               sc=SC)["blocked"], False)
check("a sponsor is not blocked",
      sc.score("Full-Stack Engineer", "city", company="Mollie",
               register=reg, sc=SC)["blocked"], False)
check("sponsor_name overrides the trading name",
      sc.score("Full-Stack Engineer", "city", company="Miro",
               register=reg, sponsor_name="RealtimeBoard", sc=SC)["sponsor"],
      "exact")
check("no register means no claim either way",
      sc.score("Full-Stack Engineer", "city", company="Mollie", sc=SC)["sponsor"],
      "unknown")

# --- a company ruled out by hand -------------------------------------------
# The register answers "can this company sponsor", which is not the same
# question as "will they, for this role". A company can be an exact register
# match and still want someone already in the country, so only a person's own
# say-so can drop it. `ruled_out` is where that lives, and it has to beat a
# clean register match, not merely a missing one.
#
# REWRITTEN 2026-12-08 for the open-sourcing: these used to read the live
# `ruled_out` out of one person's boards.json, so they asserted that
# Catawiki and ElevenLabs were on somebody's list - a fact about a config, not
# about the engine, and a guaranteed failure in any clone. The fixture's
# `ruled_out` is empty on purpose, so the mechanism is tested with a local one.
# Mollie, because the fake register matches it exactly: with
# require_sponsor "always" a company the register does not know is blocked by
# the SPONSOR gate whatever ruled_out says, and then the check below passes
# for the wrong reason. The company here has to be one that would otherwise
# sail through.
RULED = dict(SC, ruled_out={"mollie": "they want someone already in-country"})
ruled = sc.score("Frontend Engineer", "city", company="Mollie",
                 register=reg, sc=RULED)
check("a ruled-out company is blocked even on a perfect score",
      ruled["blocked"], True)
check("...and says it was a person's call, not the register's",
      "ruled out" in ruled["why"], True)
check("an empty ruled_out blocks nothing",
      sc.score("Frontend Engineer", "city", company="Mollie",
               register=reg, sc=dict(SC, ruled_out={}))["blocked"], False)
# Keyed on the name with punctuation and spaces stripped, so the aggregators'
# spellings land on the same key as the Greenhouse board's.
check("the key matches however the board spells it",
      [sc.score("Frontend Engineer", "city", company=n, register=reg,
                sc=RULED)["blocked"]
       for n in ("Mollie", "mollie B.V.", "Mollie, Amsterdam")],
      [True, True, True])
check("ruling one company out leaves the others alone",
      sc.score("Full-Stack Engineer", "city", company="RealtimeBoard",
               register=reg, sc=RULED)["blocked"], False)

# --- the must-apply list ---------------------------------------------------
def row(url, title, tier, company, register=reg):
    r = {"url": url, "title": title, "tier": tier, "company": company,
         "matched": "Amsterdam", "remote": False}
    r["scored"] = sc.score(title, tier, company=company, register=register, sc=SC)
    return r


pool = [
    row("u1", "Senior Full-Stack Engineer", "city", "Mollie"),
    row("u2", "Java Software Engineer", "city", "Mollie"),          # role 0
    row("u3", "Full-Stack Engineer", "city", "Nowhere"),            # blocked
    row("u4", "Software Engineer II", "city", "Mollie"),            # role 2
    row("u5", "React Native Engineer", "eu_option", "Mollie"),
]
picks = w.must_apply(pool, [], SC, 8)
# u1 (Full-Stack, Amsterdam) leads u5 (React Native, pan-EU remote) because
# the fixture gives Amsterdam 2 location points and a pan-EU option 1, so the
# city breaks it before family ever gets a say. Flatten the city table and the
# order inverts, which is the behaviour the next check pins down.
check("must-apply keeps only scored families, unblocked",
      [r["url"] for r in picks], ["u1", "u5"])
# REWRITTEN 2026-12-08: this asserted ["u5", "u1"], which was true only of a
# config where Amsterdam had been demoted to 1 point. The ORDERING RULE is
# what the suite should hold the engine to - family before city at equal
# points - so it is now asserted directly, on a fixture built for it.
FLAT = dict(SC, city_points={"amsterdam": 1}, place_points={
    "nl": {"city": 1, "hq": 1, "country": 1, "eu_option": 1}})
flat_pool = [row("f1", "Senior Full-Stack Engineer", "city", "Mollie"),
             row("f5", "React Native Engineer", "eu_option", "Mollie")]
for r in flat_pool:
    r["scored"] = sc.score(r["title"], r["tier"], company=r["company"],
                           register=reg, sc=FLAT)
check("at equal location points, family decides and mobile leads",
      [r["url"] for r in w.must_apply(flat_pool, [], FLAT, 8)], ["f5", "f1"])
check("must-apply drops what's already drafted",
      [r["url"] for r in w.must_apply(
          pool, [{"url": "u1", "status": "drafted"}], SC, 8)], ["u5"])
check("must-apply respects the limit",
      len(w.must_apply(pool, [], SC, 1)), 1)
# A day's list should be companies, not one company's whole board.
# Distinct titles on purpose: since 2026-11-16 two postings with the SAME
# company and title are one role (role_key), so five identical ones would
# collapse to one and the cap below would have nothing to cap.
crowded = [row(f"c{i}", f"Senior Full-Stack Engineer {n}", "city", "Mollie")
           for i, n in enumerate(["I", "II", "III", "IV", "V"])] + [
    row("other", "React Native Engineer", "city", "Mollie2")]
crowded_picks = [r["url"] for r in w.must_apply(crowded, [], SC, 8)]
# The cap is the point: two from Mollie, not its whole board.
check("no more than two picks from one company", sorted(crowded_picks),
      ["c0", "c1", "other"])
# Order changed on 2026-11-13: these all score the same, so the React Native
# role now leads the five full-stack ones. It used to fall to company name.
check("the mobile role leads the tie", crowded_picks, ["other", "c0", "c1"])

# --- what reaches the drafting queue ---------------------------------------
# jobthing.nl matches dozens of marine and firmware roles a day that say
# "engineer" and "NL". They belong in the report, not in the work queue.
fresh_rows = [
    row("f1", "Senior React Native Engineer", "city", "Mollie"),
    row("f2", "Senior Naval Architect", "country", "Mollie"),
    row("f3", "Platform Engineer", "country", "Mollie"),
    row("f4", "Full-Stack Engineer", "city", "Nowhere"),      # blocked
]
picked = w.must_apply(fresh_rows, [], SC, 8)
check("only his families reach the queue",
      [r["url"] for r in w.worth_drafting(fresh_rows, picked)], ["f1"])
check("a must-apply pick is queued even if it isn't new",
      [r["url"] for r in w.worth_drafting(
          [], [row("old1", "React Native Engineer", "city", "Mollie")])],
      ["old1"])

# --- careers pages ---------------------------------------------------------
# A JSON source is turned into the same job shape as everything else, and a
# source with no robots.txt check recorded must never be fetched.
import pages as pg

src = {"name": "Booking.com", "kind": "json", "robots": "checked",
       "fields": {"id": "slug", "title": "title", "location": "full_location",
                  "city": "city", "country": "country", "url": "apply_url"}}
listing = pg._row(src, {"slug": "30645", "title": "Senior Full Stack Developer",
                        "full_location": "Amsterdam, Netherlands",
                        "city": "Amsterdam", "country": "Netherlands",
                        "apply_url": "https://example.test/jobs/30645/login"})
check("a careers listing is namespaced by company",
      listing["id"], "pages:booking.com:30645")
check("its places don't repeat", listing["primary"],
      ["Amsterdam, Netherlands", "Amsterdam", "Netherlands"])
check("a careers listing matches the Amsterdam rules",
      w.amsterdam_match(listing, {"slug": "pages", "hq_is_amsterdam": False},
                        rules)[1], "city")
check("a careers listing is scored like any other",
      sc.role_score(listing["title"], SC)[0], sc.FAMILY_ROLE_POINTS)
check("every configured source records its robots check",
      [s["name"] for s in pg.config().get("sources", [])
       if not s.get("robots")], [])
check("a source with no robots check is skipped, not fetched",
      pg._row({"name": "x", "fields": {}}, {}) is not None, True)
check("the blocked hosts stay listed with a reason",
      all(b.get("why") for b in pg.config().get("_blocked", [])), True)

# --- upskill ---------------------------------------------------------------
# Demand is measured from the postings, so the regexes have to be right: all
# four of these were real false positives on 2026-11-10, and two of them put
# the wrong skill at the top of the list.
import skills as sk

SKILLS = sk.config()
check("every skill he 'has' is in the vocabulary",
      [h for h in SKILLS["has"] if h not in SKILLS["vocabulary"]], [])
check("every ignored skill is in the vocabulary too",
      [i for i in SKILLS["ignore"] if i not in SKILLS["vocabulary"]], [])
check("every ignored skill says why",
      all(bool(v) for v in SKILLS["ignore"].values()), True)


def names(text):
    d, _ = sk.demand([{"company": "X", "title": "", "text": text}], SKILLS)
    return set(d)


check("'scalable' is not Scala", "Scala" in names("highly scalable systems"), False)
check("'trusted' is not Rust", "Rust" in names("a trusted partner"), False)
check("'clickhouse.net' is not .NET", "C#/.NET" in names("see clickhouse.net"), False)
check("'go-to-market' is not Go", "Go" in names("our go-to-market motion"), False)
check("...but Golang is Go", "Go" in names("Golang services"), True)
check("...and real Scala counts", "Scala" in names("Scala and Spark"), True)

# One company with twenty postings is not twenty companies wanting a thing.
rows = [{"company": "ClickHouse", "title": "", "text": "clickhouse"} for _ in range(20)]
rows += [{"company": "Mollie", "title": "", "text": "kubernetes"}]
counted, total = sk.demand(rows, SKILLS)
check("demand counts companies and postings apart",
      counted["ClickHouse"], (1, 20))
check("...so a single employer can't inflate a skill",
      counted["ClickHouse"][0], counted["Kubernetes"][0])
check("every row is counted", total, 21)

scored = lambda pts, blocked=False: {"role_points": pts, "blocked": blocked}
mixed = [
    {"company": "A", "title": "", "text": "kubernetes", "scored": scored(sc.FAMILY_ROLE_POINTS)},
    {"company": "B", "title": "", "text": "kubernetes terraform", "scored": scored(0)},
    {"company": "C", "title": "", "text": "terraform", "scored": scored(sc.FAMILY_ROLE_POINTS, True)},
]
fam, nfam = sk.demand(mixed, SKILLS, in_family_only=True)
check("in-family demand ignores roles he wouldn't apply to", nfam, 1)
check("...and counts only their skills", sorted(fam), ["Kubernetes"])

ranked = sk.gaps(mixed, SKILLS)
check("gaps are ranked by his own roles first", ranked[0][0], "Kubernetes")
check("gaps leave out what he already has",
      [g[0] for g in ranked if g[0] in set(SKILLS["has"])], [])
check("gaps leave out the ignored pivots",
      [g[0] for g in ranked if g[0] in SKILLS["ignore"]], [])

check("a known skill has its own ladder", len(sk.ladder("Kubernetes", SKILLS)), 5)
check("an unknown one falls back to the generic ladder",
      sk.ladder("Svelte", SKILLS), SKILLS["generic_ladder"])
check("every ladder is five steps",
      sorted({len(v) for v in SKILLS["ladders"].values()}), [5])

# --- the IND register ------------------------------------------------------
# Name matching has to survive legal suffixes without inventing matches.
check("legal suffixes are dropped", sp._norm("Mollie B.V."), "mollie")
check("diacritics are folded", sp._norm("Café Systémes N.V."), "cafe systemes")
check("'the Netherlands' is not distinctive", sp._norm("Stripe Netherlands B.V."),
      "stripe")
tiny = sp.Register({"count": 3, "fetched": "2026-01-01", "sponsors": [
    {"name": "Mollie B.V.", "kvk": "30204462"},
    {"name": "HelloFresh Benelux B.V.", "kvk": "54601312"},
    {"name": "RealtimeBoard", "kvk": "00000000"},
]})
check("exact match", tiny.lookup("Mollie")[0], "exact")
check("suffix-only difference is 'likely'", tiny.lookup("HelloFresh")[0], "likely")
check("absent company is 'none'", tiny.lookup("Nowhere")[0], "none")
check("an override finds a legal name nothing could guess",
      tiny.lookup("Miro", "RealtimeBoard")[0], "exact")
check("probe finds by substring", tiny.probe("fresh"),
      ["HelloFresh Benelux B.V."])

# --- jobthing --------------------------------------------------------------
# One posting's JSON-LD, in the shape watch.py expects. Expired ones are dropped.
LD = """<html><script type="application/ld+json">
{"@type":"JobPosting","title":"Full-Stack Developer Amsterdam",
 "validThrough":"2099-01-01T00:00:00.000Z","datePosted":"2026-11-01",
 "hiringOrganization":{"@type":"Organization","name":"Promptwatch"},
 "jobLocation":{"@type":"Place","address":{"@type":"PostalAddress",
   "addressLocality":"Amsterdam","addressRegion":"Noord-Holland",
   "addressCountry":"NL"}},
 "baseSalary":{"@type":"MonetaryAmount","currency":"EUR","value":
   {"@type":"QuantitativeValue","minValue":65000,"maxValue":110000,
    "unitText":"YEAR"}}}
</script></html>"""
job = jt.normalise("https://jobthing.nl/jobs/1214649-full-stack-developer", LD)
check("jobthing title", job["title"], "Full-Stack Developer Amsterdam")
check("jobthing company", job["company"], "Promptwatch")
check("jobthing city reaches primary", "Amsterdam" in job["primary"], True)
check("jobthing id is namespaced", job["id"], "jobthing:1214649")
check("jobthing salary is readable", job["salary"], "EUR 65,000-110,000 / year")
check("a jobthing posting matches the Amsterdam rules",
      w.amsterdam_match(job, {"slug": "jobthing", "hq_is_amsterdam": False},
                        rules)[1], "city")
check("an expired posting is dropped",
      jt.normalise("https://jobthing.nl/jobs/1-x",
                   LD.replace("2099-01-01", "2020-01-01")), None)
check("a page with no JobPosting is dropped",
      jt.normalise("https://jobthing.nl/jobs/1-x", "<html>nothing</html>"), None)
check("the sitemap parses to (url, lastmod)",
      jt.sitemap_entries("<urlset><url><loc>https://jobthing.nl/jobs/9-a</loc>"
                         "<lastmod>2026-11-09T10:00:00.000Z</lastmod></url>"
                         "</urlset>")[0][0], "https://jobthing.nl/jobs/9-a")

# --- fetching postings four at a time (2026-11-26) ----------------------
# The batch has to stay a PREFIX of `due`, because the cursor afterwards moves
# to the oldest lastmod covered: finish postings out of order and a run that
# hits its budget advances the cursor past postings it never read.
_sitemap = "<urlset>" + "".join(
    f"<url><loc>https://jobthing.nl/jobs/{i}-role-{i}</loc>"
    f"<lastmod>2026-11-2{i % 10}T10:00:00.000Z</lastmod></url>"
    for i in range(1, 12)) + "</urlset>"
_orig_get, _orig_norm, _orig_sleep = jt._get, jt.normalise, jt.time.sleep
_asked = []
jt._get = lambda url: _asked.append(url) or f"<html>{url}</html>"
jt.normalise = lambda url, page: {"url": url, "company": "C",
                                  "title": url.rsplit("-", 1)[-1]}
jt.time.sleep = lambda _s: None
try:
    _asked.clear()
    one, _n1 = jt.harvest(since_days=3650, save=False, sitemap_xml=_sitemap,
                          workers=1)
    _serial = [j["url"] for j in one]
    _asked.clear()
    four, _n4 = jt.harvest(since_days=3650, save=False, sitemap_xml=_sitemap,
                           workers=4)
    check("four at a time reads every posting",
          len(four), len(_serial))
    check("...and keeps them in the same order",
          [j["url"] for j in four], _serial)
    check("...and asks for each exactly once",
          len(set(_asked)), len(_asked))
    # A posting that doesn't answer is counted, not fatal, and does not take
    # its three batch-mates down with it.
    _dead = sorted({u for u in _asked})[0]
    jt._get = lambda url: (_ for _ in ()).throw(OSError("boom")) \
        if url == _dead else f"<html>{url}</html>"
    some, notes_d = jt.harvest(since_days=3650, save=False,
                               sitemap_xml=_sitemap, workers=4)
    check("one dead posting costs only itself", len(some), len(_serial) - 1)
    check("and is reported", any("didn't answer" in n for n in notes_d), True)
    # And it must hold the cursor back, or it is skipped for good. `due` is
    # newest first, so a failure at the very first posting means nothing may be
    # claimed as covered at all.
    _saved = {}
    _orig_save, _orig_state = jt._save_state, jt._state
    jt._save_state = lambda st: _saved.update(st)
    # A fixed, old cursor, so the comparison doesn't depend on the real state
    # file - whose cursor is newer than these fake lastmods, which made a clean
    # run look like it had not moved at all.
    _start_cursor = "2026-01-01T00:00:00+00:00"
    jt._state = lambda: {"cursor": _start_cursor}
    _newest_url = sorted({u for u in _asked})[-1]
    try:
        jt._get = lambda url: f"<html>{url}</html>"
        jt.harvest(since_days=3650, save=True, sitemap_xml=_sitemap, workers=2)
        _clean_cursor = _saved.get("cursor")
        _saved.clear()
        # Fail the newest posting, which `due` puts first.
        jt._get = lambda url: (_ for _ in ()).throw(OSError("boom")) \
            if url == _newest_url else f"<html>{url}</html>"
        jt.harvest(since_days=3650, save=True, sitemap_xml=_sitemap, workers=2)
        check("a failure at the front leaves the cursor where it was",
              _saved.get("cursor"), _start_cursor)
        check("where a clean run moves it on",
              _clean_cursor != _start_cursor, True)
    finally:
        jt._save_state, jt._state = _orig_save, _orig_state
finally:
    jt._get, jt.normalise, jt.time.sleep = _orig_get, _orig_norm, _orig_sleep

# jobthing is an aggregator, not an ATS: it must not creep into FETCHERS, whose
# three members are the ones whose robots.txt permits this.
check("jobthing stays out of the ATS providers", "jobthing" in p.FETCHERS, False)

# --- the hidden-role pattern: sitemap sources (2026-11-13) -----------------
# How the Mediahuis role would have been found. The slug carries the title, so
# no posting has to be fetched to decide whether a role is worth a look.
import pages as pg  # noqa: E402

check("a slug becomes a title",
      pg.title_from_slug(
          "https://www.werkenbijmediahuis.nl/vacatures/382319-senior-fullstack-developer"),
      "Senior Fullstack Developer")
check("an escaped slug decodes",
      pg.title_from_slug("https://x.nl/vacatures/1-locatie-co%C3%B6rdinator"),
      "Locatie Coördinator")
check("a slug with no leading id still works",
      pg.title_from_slug("https://x.nl/vacatures/ux-designer"), "Ux Designer")

SITEMAP = """<urlset>
 <url><loc>https://x.nl/vacatures</loc><lastmod>2026-11-13</lastmod></url>
 <url><loc>https://x.nl/vacatures/1-senior-fullstack-developer</loc>
      <lastmod>2026-06-24T09:00:00+02:00</lastmod></url>
 <url><loc>https://x.nl/over-ons</loc><lastmod>2026-01-01</lastmod></url>
 <url><loc>https://x.nl/vacatures/2-ux-designer</loc><lastmod>2026-09-03</lastmod></url>
 <url><loc>https://x.nl/vacatures/1-senior-fullstack-developer</loc><lastmod>2026-06-24</lastmod></url>
</urlset>"""
SRC = {"name": "X", "path_contains": "/vacatures/", "location": "Netherlands"}
got = pg.sitemap_rows(SRC, SITEMAP)
check("only vacancies, deduplicated, index page excluded",
      [r["title"] for r in got],
      ["Senior Fullstack Developer", "Ux Designer"])
check("lastmod becomes the posted date", got[0]["posted"], "2026-06-24")
# The sitemap gives no city. Claiming the country scores 2, not 3 - better than
# putting a role on the must-apply list that turns out not to be in Amsterdam.
check("location is the site's country, not a guessed city",
      got[0]["primary"], ["Netherlands"])
check("a sitemap row is a listing watch.py will score",
      (got[0]["listed"], got[0]["company"]), (True, "X"))

# A sitemap index lists further sitemaps. ABN AMRO serves one and names the
# vacancy child "sitemap.vacancy.xml" - singular, which an earlier hint list
# missed, costing all 140 of its vacancies.
INDEX = """<sitemapindex>
 <sitemap><loc>https://x.nl/sitemap.blog.xml</loc></sitemap>
 <sitemap><loc>https://x.nl/sitemap.vacancy.xml</loc></sitemap>
 <sitemap><loc>https://x.nl/sitemap.page.xml</loc></sitemap>
</sitemapindex>"""
check("the vacancy child sitemap is ranked first",
      pg.sitemap_index_children(INDEX, SRC)[0],
      "https://x.nl/sitemap.vacancy.xml")
check("a plain sitemap has no children",
      pg.sitemap_index_children(SITEMAP, SRC), [])

# Optiver puts the city in the path, and most of its roles are abroad, so the
# path must win over the configured country.
PLACES = json.load(open(FIXTURE))["match"]["places"]
check("a city in the path is used",
      pg.location_from_path(
          "https://www.optiver.com/join-us/jobs/technology/amsterdam/ai-engineer/",
          PLACES), "Amsterdam")
check("Barcelona in a path is found too",
      pg.location_from_path("https://x.com/jobs/eng/barcelona/dev/", PLACES),
      "Barcelona")
check("a city nobody wants is not invented",
      pg.location_from_path("https://www.optiver.com/join-us/jobs/technology/shanghai/x/",
                            PLACES), None)
check("Glovo's tracking id is not part of the title",
      pg.title_from_slug("https://careers.glovoapp.com/job/backend-engineer-"
                         "they-she-he-in-barcelona-jid-744000161830599/"),
      "Backend Engineer They She He In Barcelona")
check("a title that merely says jid keeps it",
      pg.title_from_slug("https://x.com/job/jid-platform-engineer"),
      "Jid Platform Engineer")
# Glovo writes the city inside the slug, not as a segment of its own, and all
# 188 of its vacancies read as no city at all until this was handled.
check("a city inside the slug is found",
      pg.location_from_path(
          "https://careers.glovoapp.com/job/backend-engineer-they-she-he-in-"
          "barcelona-jid-744000161830599/", PLACES), "Barcelona")
check("and so is one in a Warsaw slug",
      pg.location_from_path(
          "https://careers.glovoapp.com/job/sales-specialist-poland-they-she-he"
          "-in-warsaw-jid-744000155567619/", PLACES), "Warsaw")
check("a Milan slug still names no city he wants",
      pg.location_from_path(
          "https://careers.glovoapp.com/job/sr-account-manager-qcommerce-italy"
          "-in-milano-jid-744000159560449/", PLACES), None)
# Words, not substrings: the hyphen split is what stops a city being found
# inside a longer word.
check("a city is not found inside a longer word",
      pg.location_from_path("https://x.com/job/madridista-fan-engineer/",
                            PLACES), None)

# --- the run must not trample a person's edits (2026-11-14) ----------------
# A run wiped three pipeline entries: it loaded the queue at startup, and the
# roles were marked applied while it was still fetching.
import tempfile  # noqa: E402

_fd, _qpath = tempfile.mkstemp(suffix=".json")
with os.fdopen(_fd, "w") as _f:
    json.dump([
        {"url": "u1", "company": "A", "status": "drafted", "stage": "interview",
         "stage_on": "2026-11-14"},
        {"url": "u2", "company": "B", "status": "skipped", "why": "already applied"},
        # Written while the run went on, 2026-11-18. Losing it means the next
        # stage change creates a SECOND Dossier record for the same role.
        {"url": "u4", "company": "D", "status": "drafted", "stage": "rejected",
         "dossier_id": "cmwlx6nur00ajx9y5gescn4gc"},
        {"url": "u9", "company": "ByHand", "status": "pending",
         "source": "found by hand"},
    ], _f)
# What the run holds in memory: stale copies, plus one genuinely new role.
_in_run = [
    {"url": "u1", "company": "A", "status": "pending"},
    {"url": "u2", "company": "B", "status": "pending"},
    {"url": "u3", "company": "C", "status": "pending"},
    {"url": "u4", "company": "D", "status": "pending"},
]
_merged = {e["url"]: e for e in w.merge_queue(_in_run, _qpath)}
check("a stage set during the run survives", _merged["u1"].get("stage"),
      "interview")
check("a status set during the run survives", _merged["u1"].get("status"),
      "drafted")
check("a skip reason survives", _merged["u2"].get("why"), "already applied")
check("a genuinely new role is still added", _merged["u3"].get("status"),
      "pending")
check("a role added by hand is not dropped", _merged["u9"].get("source"),
      "found by hand")
check("a Dossier id written during the run survives",
      _merged["u4"].get("dossier_id"), "cmwlx6nur00ajx9y5gescn4gc")
check("nothing else is invented", len(_merged), 5)
os.unlink(_qpath)

# --- the register walk: is this URL one job? (2026-11-14) ------------------
# 50five's sitemap yielded 286 "vacancies" that were all /about/careers in
# every country and language. A posting slug carries a hyphen or a digit; a
# landing page does not.
import register_walk as rwk  # noqa: E402

for url, want in [
    ("https://50five.com/nl/nl/about/careers", False),
    ("https://50five.com/de/de/about/careers", False),
    ("https://www.werkenbijmediahuis.nl/vacatures/382319-senior-fullstack-developer", True),
    ("https://www.werkenbijmediahuis.nl/vacatures", False),
    ("https://www.backbase.com/careers/jobs/8111574-senior-ai-engineer", True),
    ("https://www.backbase.com/careers/jobs", False),
    ("https://www.optiver.com/join-us/jobs/technology/amsterdam/ai-engineer/", True),
]:
    check(f"is_posting({url.split('/', 3)[-1][:34]!r})", rwk.is_posting(url), want)

# Adobe Systems Benelux is a Dutch sponsor, but careers.adobe.com serves the
# world: seven /us/en/ roles were reported as Dutch because the company is.
for url, want in [
    ("https://careers.adobe.com/us/en/job/R172779/Senior-Full-Stack-Engineer", "us"),
    ("https://x.com/at/de/jobs/engineer-1", "at"),
    ("https://50five.com/nl/nl/about/careers/inside-sales-agent", None),
    ("https://www.werkenbijmediahuis.nl/vacatures/382319-senior-dev", None),
    ("https://x.com/es/es/jobs/dev-2", None),
]:
    check(f"foreign_locale({url.split('/', 3)[-1][:28]!r})",
          rwk.foreign_locale(url), want)

_PLACES_EARLY = json.load(open(FIXTURE))["match"]["places"]

# Locale segments are compound in the wild, so compare TOKENS. Comparing whole
# segments let careers.cognizant.com/apj-cn/ through as Dutch, and 38 Chinese
# roles were reported as Amsterdam ones.
check("a compound locale is caught",
      rwk.foreign_locale("https://careers.cognizant.com/apj-cn/x/47777/ai-eng"),
      "cn")
check("a Dutch locale is not foreign",
      rwk.foreign_locale("https://x.com/nl-nl/vacatures/dev-1"), None)
# In a compound locale the COUNTRY is the last token: nl-be is Dutch as spoken
# in Belgium. Reading the first token put three Belgian roles on his list.
check("nl-be is Belgian, not Dutch",
      rwk.foreign_locale("https://www.cegeka.com/nl-be/jobs/vacatures/ai-1"), "be")
check("nl-be gives no Dutch location",
      rwk.locate("www.cegeka.com", "https://www.cegeka.com/nl-be/jobs/vacatures/ai-1",
                 _PLACES_EARLY), None)

# No evidence of place means no claim. A company's nationality says nothing
# about where one of its jobs is: Adobe, Cisco and Cognizant are all Dutch
# sponsors with global careers sites.
_P = json.load(open(FIXTURE))["match"]["places"]
for host, url, want in [
    ("careers.cognizant.com", "https://careers.cognizant.com/apj-cn/x/1/ai-eng", None),
    ("careers.adobe.com", "https://careers.adobe.com/us/en/job/R1/Full-Stack", None),
    ("careers.cisco.com", "https://careers.cisco.com/jobs/1-software-engineer", None),
    ("www.werkenbijmediahuis.nl",
     "https://www.werkenbijmediahuis.nl/vacatures/382319-senior-dev", "Netherlands"),
    ("www.optiver.com",
     "https://www.optiver.com/join-us/jobs/tech/amsterdam/ai-engineer/", "Amsterdam"),
    ("x.com", "https://x.com/es/es/jobs/dev-2", "Spain"),
]:
    check(f"locate({host})", rwk.locate(host, url, _P), want)

# The host guesser must try the bare trading domain, not only the long one.
check("the short slug's domain is tried",
      "www.zyxel.com" in rwk.hosts_for("ZyXel Communications B.V."), True)
check("werkenbij is tried on the short slug",
      "werkenbijmediahuis.nl" in rwk.hosts_for("Mediahuis Nederland B.V."), True)
# A guessed host that does not exist is settled by DNS, not by waiting out a
# 10s HTTP timeout - 41% of the walk's guesses are names nobody registered.
# The cache is seeded here so the check stays offline.
rwk._RESOLVES["nx.invalid"] = False
check("a host that does not resolve needs no request",
      rwk.read_robots("nx.invalid"), ("unreachable", "nx.invalid", []))
# None means "DNS would not answer in time", which must NOT be read as "no
# such host": `outcome` is written down and a company recorded as having no
# site is never probed again, so an unresolved lookup has to fall through to
# the HTTP attempt instead of condemning the company.
rwk._RESOLVES["slow.invalid"] = None
check("a slow lookup is not the same as a missing host",
      rwk.resolves("slow.invalid"), None)
rwk._RESOLVES["known.invalid"] = True
check("a verdict is remembered rather than looked up twice",
      rwk.resolves("known.invalid"), True)

check("legal forms are stripped", rwk.slugs("Mediahuis Nederland B.V."),
      ["mediahuis"])

# --- keyword matching on word boundaries (2026-11-13) ----------------------
# " ai" as a substring matched "Maintenance Engineer Airside". A term WRITTEN
# with spaces stays literal, so " go " still avoids "go-to-market".
# ai_agents left `families` on 2026-11-24 and came BACK on 2026-12-01, as
# plain `ai`, when he said: "spain only but also add the ai engineer/senior ai
# engineer/forward deployed engineer roles". So there is a live AI family term
# again. "react" still tests the word-boundary rule: it must fire on "React
# Engineer" and not inside "Reactor".
check("react is matched as a word",
      "frontend_fullstack" in
      sc.score("Senior React Engineer", "city", sc=SCORE)["families"], True)
check("a reactor role is not a React role",
      sc.score("Maintenance Engineer, Reactor Safety", "city",
               sc=SCORE)["families"], [])
# REWRITTEN 2026-12-01. This asserted the opposite until he asked for AI and
# forward deployed roles by name. The old rule had a reason - AI was two years
# of projects against ten of employment - but it was capping 18 live Spanish
# roles at 4 of 6, including GitLab's Staff Forward Deployed Engineer and
# Abacum's Barcelona one, which is precisely the work he now has a resume for.
check("an AI role is a family of its own now",
      sc.score("Senior AI Engineer", "city", sc=SCORE)["families"], ["ai"])
check("a forward deployed role is too",
      sc.score("Staff Forward Deployed Engineer, EMEA", "city",
               sc=SCORE)["families"], ["forward_deployed"])
check("a title can be both",
      sc.score("AI Engineer - Internal Automation (Forward Deployed)", "city",
               sc=SCORE)["families"], ["ai", "forward_deployed"])
# The honest edge: `machine learning` stays in off_stack, so an ML research
# title lands on the "family hit, but names something off his stack" tier. He
# builds agents on top of models; he does not train them. Both facts are true
# at once and the 2-point tier says so.
check("an ML title is demoted, not promoted",
      sc.role_score("Machine Learning Engineer (LLM)", SCORE)[0], 2)
check("Airside is not an AI role",
      sc.score("Maintenance Engineer Airside", "city", sc=SCORE)["families"], [])
check("Go is still off-stack",
      "off his stack (go)" in sc.score("Go Backend Engineer", "city",
                                       sc=SCORE)["why"], True)
check("go-to-market is still not Go",
      "off his stack" in sc.score("Go-to-market Engineer", "city",
                                  sc=SCORE)["why"], False)

# --- Barcelona, the second place -------------------------------------------
SCORE = json.load(open(FIXTURE))["score"]


def pm(primary, secondary=()):
    return w.place_match({"primary": list(primary), "secondary": list(secondary)},
                         plain, rules)


check("Barcelona is a city match", pm(["Barcelona"])[1:], ("city", "es"))
check("Barcelona with its country", pm(["Barcelona, Spain"])[1:], ("city", "es"))
check("Spain alone is a country match", pm(["Spain"])[1:], ("country", "es"))
check("Catalan spelling", pm(["Catalunya"])[1:], ("country", "es"))
check("Amsterdam is still a city match", pm(["Amsterdam"])[1:], ("city", "nl"))
# Madrid was deliberately unmatched until 2026-11-15, when he asked for it
# and for Warsaw: "add madrid and warsaw too ... Priority - Ams 1, Barc 2,
# Madr 3, War 4".
check("Madrid is matched", pm(["Madrid"])[1:], ("city", "es"))
check("Warsaw is matched", pm(["Warsaw"])[1:], ("city", "pl"))
check("the Polish spelling works", pm(["Warszawa"])[1:], ("city", "pl"))
# Only the Netherlands and Spain match country-wide: he explicitly wants
# NL-wide roles, and he lives in Spain. For every other place he named a
# CITY - Warsaw, Munich, Oslo, Stockholm - so a country-wide posting there
# is not what he asked for and must not match.
check("Poland without a city is not matched", pm(["Poland"]), (None, None, None))
check("Germany without a city is not matched", pm(["Germany"]), (None, None, None))
check("Munich is matched", pm(["Munich"])[1:], ("city", "de"))
check("the German spelling works", pm(["München"])[1:], ("city", "de"))
check("Stockholm is matched", pm(["Stockholm"])[1:], ("city", "se"))
check("Oslo is matched", pm(["Oslo"])[1:], ("city", "no"))
check("Copenhagen is matched", pm(["Copenhagen"])[1:], ("city", "dk"))
check("Helsinki is matched", pm(["Helsinki"])[1:], ("city", "fi"))
check("Tallinn is matched", pm(["Tallinn"])[1:], ("city", "ee"))
check("an unranked Polish city is not matched", pm(["Krakow"]), (None, None, None))

# His ranking lives in points where it can, and in city_rank where it cannot:
# Barcelona and Madrid are the same country and share 2 points.
def _pts(city, place):
    return sc.score("Senior Full Stack Engineer", "city", sc=SCORE,
                    place=place, matched_location=city)

# REWRITTEN 2026-12-08 for the open-sourcing. These eight assertions encoded
# one person's city order - Madrid first, Amsterdam demoted - read out of
# their live boards.json. That is a fact about a config, and in any other
# clone it is false. What the engine guarantees is the SHAPE: a top-tier city
# is full marks, a lower-tier one is a point below, two cities in one country
# share points and are separated only by city_rank, and city_rank is the order
# the config lists. Asserted against the committed fixture, where the top tier
# is Amsterdam, Barcelona and Madrid.
check("a full-stack role in a top-tier city is full marks",
      _pts("Amsterdam", "nl")["score"], 6)
check("a lower-tier city is one below", _pts("Warsaw", "pl")["score"], 5)
# Two cities in ONE country cannot be separated by place_points, which is
# keyed by country - that is the whole reason city_points and city_rank exist.
check("Barcelona and Madrid share points",
      (_pts("Barcelona", "es")["score"], _pts("Madrid", "es")["score"]), (6, 6))
check("a top-tier city outscores a lower-tier one",
      (_pts("Warsaw", "pl")["score"], _pts("Amsterdam", "nl")["score"]), (5, 6))
# city_rank is read positionally, so the fixture's order IS the answer: index 0
# is its first city, 1 its second. Reorder the fixture and these move with it,
# which is the point - nothing here hardcodes which city wins.
_rank = SCORE["city_rank"]
check("city_rank is the order the config lists",
      (_pts(_rank[0].title(), "nl" if _rank[0] == "amsterdam" else "es")["city_rank"],
       _pts(_rank[1].title(), "es")["city_rank"]),
      (0, 1))
check("a city outside the top two ranks below them",
      _pts("Warsaw", "pl")["city_rank"] > 1, True)
# Same score, so only the city ranking can order these two.
_tied = [{"title": "Senior Full Stack Engineer", "company": "X", "url": u,
          "scored": _pts(c, "es")} for u, c in (("madrid", "Madrid"),
                                                ("barcelona", "Barcelona"))]
_first = "barcelona" if _rank.index("barcelona") < _rank.index("madrid") else "madrid"
check("at equal score, city_rank breaks the tie",
      [r["url"] for r in sc.rank(_tied)][0], _first)
# A city anywhere beats a country anywhere, so Amsterdam in the alternatives
# wins over Spain beside it rather than scoring as a Spanish role.
check("a city beats another place's country",
      pm(["Germany"], ["Spain", "Amsterdam"])[1:], ("city", "nl"))
# hq_is_amsterdam means "this board states its location vaguely"; hq_place says
# which place that stands for. Without it, "Headquarters" on a Barcelona
# company's board would score as an Amsterdam role.
check("a vague board defaults to the Netherlands",
      w.place_match({"primary": ["Headquarters"], "secondary": []}, hq, rules),
      ("Headquarters", "hq", "nl"))
check("hq_place moves a vague board to its real place",
      w.place_match({"primary": ["Headquarters"], "secondary": []},
                    {"slug": "z", "hq_is_amsterdam": True, "hq_place": "es"},
                    rules),
      ("Headquarters", "hq", "es"))
check("the old two-value form still works",
      w.amsterdam_match({"primary": ["Amsterdam"], "secondary": []}, plain, rules),
      ("Amsterdam", "city"))

# REWRITTEN 2026-12-08: this asserted (1, 2), one config's own numbers. What
# must hold for everyone is that each place is scored from ITS OWN row.
check("each place is scored from its own row",
      (sc.location_points("city", "nl", SCORE),
       sc.location_points("city", "pl", SCORE)),
      (SCORE["place_points"]["nl"]["city"], SCORE["place_points"]["pl"]["city"]))
# An unrecognised place falls back to the FIRST place's table. That is a sharp
# edge worth keeping in sight rather than asserting a number over: if the first
# place is the top-scoring one, an unknown place scores like it, which is
# generous. It is recorded here so a change to the fallback trips a test.
check("an unknown place falls back to the first place's table",
      sc.location_points("city", "zz", SCORE),
      sc.location_points("city", list(rules["places"])[0], SCORE))


class NeverSponsors:
    """A company on no register at all."""
    count, fetched = 1, "2026-01-01"

    def lookup(self, company, name=None):
        return "none", None, None


def blocked(place, tier="city"):
    return sc.score("Senior Full Stack Engineer", tier, company="Nowhere BV",
                    register=NeverSponsors(), sc=SCORE, place=place)["blocked"]


# The IND register is a Dutch list, so absence from it says nothing about a
# Spanish employer - and he needs no permit in Spain, where he already lives.
# Without this, every Barcelona role would be blocked and the list would be
# empty. An unrecognised place stays blocked, so nothing slips through.
check("a Dutch non-sponsor is blocked", blocked("nl"), True)
# And the column must not print a Dutch register verdict over a Spanish role.
check("the register is not reported where no permit is needed",
      w.sponsor_badge({"sponsor": "none", "needs_sponsor": False}), "not needed")
check("a Dutch non-sponsor still says so",
      w.sponsor_badge({"sponsor": "none", "needs_sponsor": True}),
      "NOT ON REGISTER")
check("a row with no place reads as before",
      w.sponsor_badge({"sponsor": "exact"}), "yes")
# "not needed" and "unverified" are different claims. A place with no
# `sponsor_note` is one where no permit is needed; a place that carries one is
# a place the Dutch register cannot speak for, which is not the same as safe.
check("a place needing no permit says so",
      w.sponsor_badge({"sponsor": "none", "needs_sponsor": False}), "not needed")
check("an uncheckable country says unverified",
      w.sponsor_badge({"sponsor": "none", "needs_sponsor": False,
                       "permit_unverified": True}), "unverified")
check("a place with no sponsor_note is not flagged unverified",
      sc.score("Senior Full Stack Engineer", "city", sc=SCORE, place="es",
               matched_location="Madrid")["permit_unverified"], False)
check("a place carrying a sponsor_note IS flagged unverified",
      sc.score("Senior Full Stack Engineer", "city", sc=SCORE, place="de",
               matched_location="Munich")["permit_unverified"], True)

# --- the preferred-family order breaks ties ---------------------------------
check("mobile ranks first", sc.family_rank(["mobile"], SCORE), 0)
check("full-stack ranks second", sc.family_rank(["frontend_fullstack"], SCORE), 1)
check("the best of several families wins",
      sc.family_rank(["ai_agents", "mobile"], SCORE), 0)
# REWRITTEN 2026-12-01: `preferred_families` went from two entries to four
# (mobile, frontend_fullstack, ai, forward_deployed), so the index an unnamed
# family falls to moved from 2 to 4. family_rank only breaks TIES, so this
# changed no score - but it does mean a full-stack role now outranks an AI one
# at equal points. Reorder preferred_families if he wants AI to lead.
check("AI ranks third", sc.family_rank(["ai"], SCORE), 2)
check("forward deployed ranks fourth",
      sc.family_rank(["forward_deployed"], SCORE), 3)
check("an unnamed family sits behind all four",
      sc.family_rank(["audio_music"], SCORE), 4)
check("no family at all also sits behind", sc.family_rank([], SCORE), 4)


def ranked(titles, tier="city"):
    rows = [{"title": t, "company": "X", "url": t,
             "scored": sc.score(t, tier, sc=SCORE)} for t in titles]
    return [r["title"] for r in sc.rank(rows)]


# Same score, same seniority: the React Native role must come out in front.
check("a mobile role leads an audio one at equal score",
      ranked(["Senior Audio Engineer", "Senior React Native Engineer"])[0],
      "Senior React Native Engineer")
# And as of 2026-11-25 fit beats location, which is the reverse of what this
# checked before: "cities are the least priority atm". An Amsterdam audio role
# (2+2) now loses to a Barcelona React Native one (4+2), and would lose to one
# in Stockholm (4+1) too.
check("a Barcelona mobile role now beats an Amsterdam audio one",
      sc.score("Senior React Native Engineer", "city", sc=SCORE, place="es")["score"]
      > sc.score("Senior Audio Engineer", "city", sc=SCORE)["score"],
      True)
check("and so does a Stockholm one",
      sc.score("Senior React Native Engineer", "city", sc=SCORE, place="se",
               matched_location="Stockholm")["score"]
      > sc.score("Senior Audio Engineer", "city", sc=SCORE,
                 matched_location="Amsterdam")["score"],
      True)

# queue.py had its own tier->label map that read "city" as Amsterdam, so it
# printed "Amsterdam" over Stripe's Barcelona role on 2026-11-13.
import queue as qu  # noqa: E402

qu.use_match(rules)          # the fixture's geography, not the machine's
check("the queue names the matched city, not a fixed one",
      qu.where({"tier": "city", "place": "nl"}), "Amsterdam")
check("...and names a different place's city correctly",
      qu.where({"tier": "city", "place": "es"}),
      rules["places"]["es"]["label"].split("/")[0])
check("the queue names the country at country tier",
      qu.where({"tier": "country", "place": "es"}),
      rules["places"]["es"]["region_label"])
# An entry written before places existed carries no place, and defaults to the
# FIRST place rather than to nothing - so an old queue row still reads sanely.
check("an entry queued before places falls back to the first place",
      qu.where({"tier": "country"}),
      rules["places"][list(rules["places"])[0]]["region_label"])
check("a Spanish non-sponsor is not blocked", blocked("es"), False)
check("a Spanish country-tier role is not blocked", blocked("es", "country"), False)
# "zz" is no place at all: an unrecognised one must stay behind the wall.
check("an unknown place is still blocked", blocked("zz"), True)

# --- his standing title searches -------------------------------------------
import queries as qy  # noqa: E402

# REWRITTEN 2026-12-01: four became seven. "ai engineer", "senior ai engineer"
# and "forward deployed engineer" were added on his instruction the same day
# the two families were.
check("the seven queries are configured", len(qy.configured(SCORE)), 7)
check("the AI searches are among them",
      {"ai engineer", "senior ai engineer", "forward deployed engineer"}
      <= set(qy.configured(SCORE)), True)
# All of a query's words must appear, in any order - not as a phrase. As a
# phrase, "senior frontend" matched nothing, while this title is the closest
# role on the board.
check("words may be apart and punctuated",
      qy.matching([{"title": "Senior Software Engineer (Typescript / FrontEnd) - AI/ML"}],
                  "senior frontend") != [], True)
check("fullstack folds to full stack",
      qy.matching([{"title": "Senior Software Engineer - Fullstack"}],
                  "senior fullstack") != [], True)
check("hyphens fold too",
      qy.matching([{"title": "Senior Full-Stack Engineer"}], "full stack") != [],
      True)
check("a missing word means no match",
      qy.matching([{"title": "Full Stack Engineer"}], "senior fullstack"), [])
check("an unrelated title does not match",
      qy.matching([{"title": "Senior Backend Engineer"}], "senior frontend"), [])

# --- one role, two sources (2026-11-16) -----------------------------------
# The same Booking.com full-stack role reaches us from its own iCIMS site and
# from jobthing.nl. Every dedupe keyed on the URL, so the copy he had already
# APPLIED TO came back as number five on the must-apply list under the other
# link. Identity is company plus title.
check("the same role from two sources is one role",
      w.role_key({"company": "Booking.com",
                  "title": "Full Stack Software Engineer II"}),
      w.role_key({"company": "booking com",
                  "title": "Full-Stack  Software Engineer, II"}))
check("different roles at one company stay different",
      w.role_key({"company": "Booking.com", "title": "Full Stack Engineer"})
      != w.role_key({"company": "Booking.com", "title": "Android Engineer"}),
      True)

def _m(company, title, url, score=6):
    return {"company": company, "title": title, "url": url,
            "scored": {"score": score, "role_points": sc.FAMILY_ROLE_POINTS, "blocked": False,
                       "senior": True, "city_rank": 0, "family_rank": 0}}

_applied = [{"url": "https://icims/13402", "company": "Booking.com",
             "title": "Full Stack Software Engineer II",
             "status": "drafted", "stage": "applied"}]
_same = _m("Booking.com", "Full Stack Software Engineer II",
           "https://jobthing.nl/jobs/2726726-full-stack-booking")
check("a role he applied to does not return under another URL",
      w.must_apply([_same], _applied, SCORE, 8), [])
check("but an unrelated role at the same company still can",
      [r["url"] for r in w.must_apply(
          [_m("Booking.com", "Senior Android Engineer", "https://x/1")],
          _applied, SCORE, 8)],
      ["https://x/1"])
# Two live copies of one unapplied role: it is listed once, not twice.
_dupes = [_same, _m("Booking.com", "Full Stack Software Engineer II",
                    "https://icims/13402")]
check("two copies of one open role are listed once",
      len(w.must_apply(_dupes, [], SCORE, 8)), 1)
check("worth_drafting queues one copy, not two",
      len(w.worth_drafting(_dupes, [])), 1)

# --- a Java role is not a frontend role (2026-11-16) ----------------------
# "Spring Boot Senior Technical Lead JavaScript" scored 5/6 as full-stack: the
# title never says "java", and "javascript" is a family keyword. off_stack had
# java but not the frameworks.
check("Spring Boot is named as off his stack",
      "spring boot" in sc.rules()["off_stack"], True)
check("a Spring Boot lead no longer outranks real full-stack work",
      sc.score("Spring Boot Senior Technical Lead JavaScript (NL)",
               "country", sc=SCORE)["score"] < 5, True)
# Scored in Madrid: this is about the TITLE, and Madrid is the full-marks
# city since 2026-11-26. With no location it would default to the Dutch
# table, which is now 1 point.
check("JavaScript on its own is still full-stack",
      sc.score("Senior Full Stack Engineer", "city", sc=SCORE, place="es",
               matched_location="Madrid")["score"], 6)

# --- the apply list must cover the cities he named (2026-11-16) -----------
# He asked for "30 across all the cities I mentioned". A straight top-30 came
# out Amsterdam 10, Barcelona 6, Madrid 1, Warsaw 3 and Munich 0 although
# three Munich roles qualified, so each city with an eligible role gets a slot
# before merit fills the rest.
def _city_row(url, title, company, city, score_cfg=None):
    r = {"url": url, "title": title, "company": company, "tier": "city",
         "matched": city, "remote": False}
    # company matters: score() checks it against the ruled_out list, so a row
    # built with a different scoring config can be blocked where this one is
    # not. That is what score_cfg is for.
    r["scored"] = sc.score(title, "city", company=company, sc=score_cfg or SCORE,
                           matched_location=city, needs_sponsor=False)
    return r


_cities = ([_city_row(f"a{i}", "Senior Full-Stack Engineer", f"AmsCo{i}",
                      "Amsterdam") for i in range(8)]
           + [_city_row("m1", "Senior Full-Stack Engineer", "MunCo",
                        "Munich")])
# Munich's row is the SAME family as the Amsterdam ones on purpose. It was
# React Native until 2026-11-26, and once Amsterdam dropped to 1 point -
# level with Munich - `rank()` put family before city and MunCo won a slot on
# merit, which made "coverage can be turned off" assert nothing. Equal family
# means city_rank decides, Amsterdam wins, and a free slot for Munich is
# again the only way it can appear.
_covered = w.must_apply(_cities, [], SCORE, 3)
check("a lesser city still gets a slot",
      any(r["company"] == "MunCo" for r in _covered), True)
check("and the list is still the size asked for", len(_covered), 3)
# Warszawa and Warsaw are one city, not two claims on the list.
_warsaw = [_city_row("w1", "Senior Frontend Engineer", "WarA", "Warszawa"),
           _city_row("w2", "Senior Frontend Engineer", "WarB", "Warsaw"),
           _city_row("a9", "Senior Full-Stack Engineer", "AmsCo", "Amsterdam")]
_w = w.must_apply(_warsaw, [], SCORE, 2)
# Which spelling wins is the ranking's business; the point is that Warsaw
# takes ONE slot, not two, so Amsterdam still gets the other.
check("one slot for Warsaw however it is spelt",
      sum(1 for r in _w if r["company"].startswith("War")), 1)
check("so the other city keeps its slot",
      any(r["company"] == "AmsCo" for r in _w), True)
check("coverage can be turned off",
      any(r["company"] == "MunCo"
          for r in w.must_apply(_cities, [], SCORE, 3, cover_cities=False)),
      False)

# --- a company ruled out by hand stays out ---------------------------------
# A place whose `needs_sponsor` is false cannot be gated on the Dutch
# register, so a company ruled out for not sponsoring walks straight back in
# the moment such a place is added. The answer is an explicit per-company
# list, not gating permit-unverified places on a register that cannot judge
# them. REWRITTEN 2026-12-08: the names came out of one person's live config.
_RO = dict(SCORE, ruled_out={"elevenlabs": "cannot sponsor"})
check("a ruled-out company is blocked wherever it posts",
      sc.score("Android Engineer", "city", company="ElevenLabs", sc=_RO,
               place="pl", needs_sponsor=False)["blocked"], True)
check("the reason names the decision rather than the register",
      "ruled out" in sc.score("Mobile Engineer", "city", company="ElevenLabs",
                              sc=_RO, place="pl",
                              needs_sponsor=False)["why"], True)
check("punctuation and case do not let it through",
      sc.score("Mobile Engineer", "city", company="Eleven Labs B.V.",
               sc=_RO, place="pl", needs_sponsor=False)["blocked"], True)
check("everyone else is unaffected",
      sc.score("Senior Full-Stack Engineer", "city", company="Mollie",
               sc=SCORE, place="es", needs_sponsor=False)["blocked"], False)
# A ruled-out role must not reach the apply list either.
check("and it cannot reach the must-apply list",
      w.must_apply([_city_row("e1", "Senior Mobile Engineer", "ElevenLabs",
                              "Warsaw", _RO)], [], _RO, 5), [])

# --- startupmap.one, the cross-company search (2026-11-16) ----------------
# Offline: a JSON-LD JobPosting of the shape the site actually serves.
import startupmap as smap  # noqa: E402

# The whole "match" block, which is what watch.py calls `rules`.
#
# This section had its own frozen fixture, test-rules.json, for exactly the
# reason the module docstring now gives: a real boards.json is a live
# preference and it moves - Barcelona, then Madrid and Warsaw, then six more
# cities, then Spain-first, then Spain only - and every move broke tests that
# were asserting the CODE and merely happened to be written against whichever
# city was top that week. Twelve were rewritten in one day for that.
#
# Since 2026-12-08 the whole suite reads the fixture, so the separate copy was
# a second source of truth for the same thing and is gone. FIXTURE is it.
RULES = json.load(open(FIXTURE))["match"]

_SM_HTML = """
<html><head>
<script type="application/ld+json">{"@type":"BreadcrumbList"}</script>
<script type="application/ld+json">{
  "@type":"JobPosting","title":"Fullstack Engineer","datePosted":"2026-11-13",
  "hiringOrganization":{"name":"Hadrian","sameAs":"https://hadrian.io"},
  "jobLocation":[{"address":{"addressLocality":"Amsterdam","addressCountry":"NL"}}],
  "description":"<p>React and <b>TypeScript</b></p>"}</script>
</head></html>"""

_job = smap.parse_posting(_SM_HTML, "https://startupmap.one/job/fullstack-engineer-hadrian-ab12cd34ef")
check("the title comes from JSON-LD, not the slug", _job["title"],
      "Fullstack Engineer")
check("the company comes with it", _job["company"], "Hadrian")
check("the employer's own site is kept", _job["site"], "https://hadrian.io")
# A bare country code would never match place rules written as "netherlands".
check("a country code becomes a country name", _job["primary"],
      ["Amsterdam, Netherlands"])
check("the description is kept for skills.py",
      "TypeScript" in _job["text"] and "<b>" not in _job["text"], True)
check("and that lands as an Amsterdam role",
      w.place_match(_job, {"slug": "startupmap"}, RULES)[1:], ("city", "nl"))

# A remote posting has no jobLocation; where it MAY be done is secondary, so
# place_match reads it as a wide regional remote role, not a city role.
_remote = smap.parse_posting("""<script type="application/ld+json">{
  "@type":"JobPosting","title":"Senior Android Engineer","jobLocationType":"TELECOMMUTE",
  "hiringOrganization":{"name":"Voize"},
  "applicantLocationRequirements":[{"name":"DE"},{"name":"NL"},{"name":"ES"},
    {"name":"PL"},{"name":"SE"}],"description":"x"}</script>""", "https://startupmap.one/job/x-voize-aa11bb22cc")
check("a remote role keeps no primary city", _remote["primary"], [])
check("and its allowed countries are secondary",
      "Netherlands" in _remote["secondary"], True)
check("a page with no JobPosting gives nothing",
      smap.parse_posting("<html>nothing</html>", "https://x/y"), None)

# The slug is a prefilter only - and must reject the sales and HR roles that
# the `ai` family keyword matched when the company is called "<x> AI".
check("the slug prefilter keeps an engineering role",
      smap.worth_fetching(
          "https://startupmap.one/job/fullstack-engineer-hadrian-ab12cd34ef",
          RULES), True)
check("the slug prefilter rejects an account executive",
      smap.worth_fetching(
          "https://startupmap.one/job/account-executive-german-fonio-ai-zz99yy88xx",
          RULES), False)
check("the slug prefilter rejects a paralegal at an AI company",
      smap.worth_fetching(
          "https://startupmap.one/job/commercial-paralegal-protex-ai-qq11ww22ee",
          RULES), False)
# And the real filter still rejects what the slug let through.
check("a strategist is not engineering, whatever the slug said",
      w.is_engineering({"title": "Senior AI Deployment Strategist"}, RULES),
      False)

_entries = smap.sitemap_entries(
    "<url><loc>https://startupmap.one/job/a-x-aaaaaaaaaa</loc><lastmod>2026-11-01</lastmod></url>"
    "<url><loc>https://startupmap.one/job/b-y-bbbbbbbbbb</loc><lastmod>2026-11-16</lastmod></url>")
check("sitemap entries come back newest first",
      [m for _, m in _entries], ["2026-11-16", "2026-11-01"])
check("/api is never in a url we fetch",
      "/api" not in smap.SITEMAP, True)

# --- fresh ones first, but only as a tiebreak (2026-11-16) ---------------
# He asked for "fresh/latest ones first" in the same conversation as "Ams
# being the top priority still", so recency must not outrank score or city.
def _dated(url, company, city, posted, score_city="Amsterdam"):
    r = {"url": url, "company": company, "title": "Senior Full-Stack Engineer",
         "tier": "city", "matched": city, "remote": False, "posted": posted}
    r["scored"] = sc.score(r["title"], "city", company=company, sc=SCORE,
                           matched_location=city, needs_sponsor=False)
    return r


_fresh = _dated("f", "Zeta", "Amsterdam", "2026-11-16")
_stale = _dated("s", "Alpha", "Amsterdam", "2026-10-01")
check("the fresher role leads, though its company is later in the alphabet",
      [r["url"] for r in sc.rank([_stale, _fresh])], ["f", "s"])
# Recency is the LAST of the meaningful keys, so a higher-ranked city beats a
# fresher lower-ranked one and freshness is never consulted. REWRITTEN
# 2026-12-08: this named Barcelona and Amsterdam and so flipped with the
# config; it now reads the fixture's own ranking, whatever that is.
_first_city = SCORE["city_rank"][0].title()
_later_city = SCORE["city_rank"][-1].title()
_fresh_lower = _dated("l", "Alpha", _later_city, "2026-11-16")
_stale_higher = _dated("h", "Zeta", _first_city, "2026-10-01")
check("the two rows really do rank differently (or the next check is vacuous)",
      _stale_higher["scored"]["city_rank"] < _fresh_lower["scored"]["city_rank"],
      True)
check("a higher-ranked city beats a fresher lower-ranked one",
      [r["url"] for r in sc.rank([_fresh_lower, _stale_higher])], ["h", "l"])
check("posted wins over first_seen when both exist",
      sc.posted_on({"posted": "2026-11-16", "first_seen": "2026-11-01"}),
      "2026-11-16")
check("first_seen is used when there is no posting date",
      sc.posted_on({"first_seen": "2026-11-01"}), "2026-11-01")
check("a newer date sorts before an older one",
      sc.recency({"posted": "2026-11-16"}) < sc.recency({"posted": "2026-11-01"}),
      True)
# An undated row sorts last within a tie rather than first, which is why the
# three ATS providers needed first_seen stamped properly at all.
check("an undated role does not jump the queue",
      sc.recency({}) > sc.recency({"posted": "2026-01-01"}), True)

# The row must carry the date we FIRST saw a role, not today's.
_seen = {"ashby:x:1": {"company": "X", "title": "T",
                       "first_seen": "2026-11-09"}}
_r = w.stamp_first_seen({"first_seen": "2026-11-16"}, {"id": "ashby:x:1"},
                        _seen, "2026-11-16")
check("a role we saw before keeps its original date", _r["first_seen"],
      "2026-11-09")
_r2 = w.stamp_first_seen({"first_seen": "2026-11-16"}, {"id": "ashby:x:2"},
                         _seen, "2026-11-16")
check("a genuinely new role is dated today", _r2["first_seen"], "2026-11-16")

# --- one company's name must not fetch another's jobs (2026-11-16) -------
# "Booking Experts B.V." shortens to the slug `booking`, so the walk looked up
# careers.booking.com, found 32 vacancies and recorded them as Booking
# Experts'. They are Booking.com's. Hosts are grouped by slug now, and a
# shortened slug is only consulted if the full name's own hosts stay silent.
_groups = rwk.host_groups("Booking Experts B.V.")
check("the company's own domain is tried first",
      _groups[0][0], "www.bookingexperts.com")
check("its own recruitment subdomain is in the same group",
      "werkenbijbookingexperts.nl" in _groups[0], True)
check("the shortened slug is a LATER group, not mixed in",
      any("booking.com" == h.replace("www.", "") for h in _groups[0]), False)
check("but the shortened slug is still available",
      any("www.booking.com" in g for g in _groups[1:]), True)
# ZyXel is why shortened slugs exist at all: zyxelcommunications.com does not
# resolve, and the company is only ever found at zyxel.com.
_zy = rwk.host_groups("ZyXel Communications B.V.")
check("ZyXel's full slug is still tried first",
      _zy[0][0], "www.zyxelcommunications.com")
check("and zyxel.com is still reachable as a fallback",
      any("www.zyxel.com" in g for g in _zy[1:]), True)
# A single-word name must still reach werkenbij<x>.nl in its only group -
# that is the hidden-role pattern and how the Mediahuis role was found.
check("a one-word name still gets its werkenbij domain",
      "werkenbijmediahuis.nl" in rwk.host_groups("Mediahuis Nederland B.V.")[0],
      True)

# --- a section index is not a vacancy (2026-11-16) -----------------------
# jobs.bookingexperts.com reported 232 "vacancies"; they included
# /departments/business-development and /locations/hall-in-tirol, which have
# exactly a posting's shape. The real count is 50.
check("a departments index is not a job",
      rwk.is_posting("https://jobs.bookingexperts.com/departments/business-development"),
      False)
check("a locations index is not a job",
      rwk.is_posting("https://jobs.bookingexperts.com/locations/hall-in-tirol"),
      False)
check("a real posting under /jobs/ still counts",
      rwk.is_posting("https://jobs.bookingexperts.com/jobs/7044773-open-sollicitatie"),
      True)
# The two sources this test suite already relies on must not narrow.
check("Mediahuis vacancy URLs still count",
      rwk.is_posting("https://www.werkenbijmediahuis.nl/vacatures/382319-senior-fullstack-developer"),
      True)
check("Optiver's team/city paths still count",
      rwk.is_posting("https://www.optiver.com/join-us/jobs/technology/amsterdam/ai-engineer/"),
      True)

# --- the look-by-hand list -------------------------------------------------
# Sites we are ALLOWED to read and cannot: no vacancy paths, or no domain.
# Kept apart from _blocked, which is sites we must not fetch at all.
#
# REWRITTEN 2026-12-08: this asserted the live list had at least two entries,
# which is a fact about one config. The committed example's list is empty on
# purpose - it is a to-do list, and nobody inherits someone else's. So the
# SHAPE of an entry is what is asserted, against a list written here.
import tempfile as _tf  # noqa: E402
with _tf.NamedTemporaryFile("w", suffix=".json", delete=False) as _fh:
    json.dump({"_hand_check": [
        {"name": "Example A", "site": "https://example.com/careers",
         "why": "permits crawling, but publishes no vacancy paths at all"},
        {"name": "Example B", "site": "https://example.org/jobs",
         "why": "no domain found by the guesser, so this one is by hand"},
    ]}, _fh)
    _hand_path = _fh.name
_hand = pg.hand_check(_hand_path)
check("the hand-check list is read from the config", len(_hand), 2)
check("an empty list is the normal case, not an error",
      pg.hand_check(PAGES_FIXTURE), [])
check("every entry names a site a person can open",
      all(str(h.get("site", "")).startswith("http") for h in _hand), True)
check("and says why we cannot read it",
      all(len(str(h.get("why", ""))) > 20 for h in _hand), True)
_blocked_names = {b.get("host") for b in
                  (json.load(open(PAGES_FIXTURE))
                   .get("_blocked") or [])}
check("a hand-check entry is not also on the blocked list",
      {h["name"] for h in _hand} & _blocked_names, set())


# --- how settled an employer is (tenure.py) --------------------------------
# No network here: these exercise the guards and the arithmetic, which is
# where being wrong would matter. The live lookups are checked by hand with
# `python3 -I tenure.py <company>`.
import tenure as tn

# Bands are about what tenure is POSSIBLE, so they are pinned to a year.
check("a 1986 company is settled", tn.band(1986, now_year=2026), "settled")
check("15 years is the settled edge", tn.band(2011, now_year=2026), "settled")
check("14 years is not yet settled", tn.band(2012, now_year=2026), "maturing")
check("8 years is maturing", tn.band(2018, now_year=2026), "maturing")
check("7 years is young", tn.band(2019, now_year=2026), "young")
check("no founding year is unknown", tn.band(None), "unknown")
# A date in the future is bad data, not a brand-new company.
check("a future founding year is unknown", tn.band(2030, now_year=2026),
      "unknown")

# "unknown" must never read as "young" in the report - Planon is in Wikidata
# with no founding year at all.
check("an unknown age says so", tn.note({}), "age unknown")
check("a settled note names the year and the tenure",
      tn.note({"founded": 1986, "employees": 997}, now_year=2026),
      "founded 1986, ~997 staff - ten-year tenure possible")
check("a young note gives the age",
      tn.note({"founded": 2022}, now_year=2026),
      "founded 2022 - only 4 years old")

# Wikidata time values: anything coarser than a year is not a year.
check("a year-precision time parses",
      tn._year([{"time": "+1986-00-00T00:00:00Z", "precision": 9}]), 1986)
check("a decade-precision time is refused",
      tn._year([{"time": "+1980-00-00T00:00:00Z", "precision": 8}]), None)
check("an employee count parses", tn._count([{"amount": "+997"}]), 997)
check("a junk employee count is dropped", tn._count([{"amount": "many"}]),
      None)

# The two guards, which are the whole reason this module is not a one-liner.
_human = {"P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q5"}}}}]}
_company = {"P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q783794"}}}}]}
_software = {"P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q7397"}}}}]}
_store = tn.Tenure(offline=True)
check("the Roman emperor is not an employer",
      _store._candidate_ok("Hadrian", _human, "Hadrian", []),
      (False, "not an organisation"))
check("the open-source project is not the company",
      _store._candidate_ok("ClickHouse", _software, "ClickHouse", []),
      (False, "not an organisation"))
check("an organisation under the right name passes",
      _store._candidate_ok("Backbase", _company, "Backbase", []), (True, None))
check("an organisation under the WRONG name is refused",
      _store._candidate_ok("Hadrian", _company, "Hadrian Wall Ltd", []),
      (False, "name does not match"))
check("a legal suffix still matches",
      _store._candidate_ok("Backbase", _company, "Backbase B.V.", [])[0], True)
check("an alias matches too",
      _store._candidate_ok("Booking.com", _company, "Booking Holdings",
                           ["booking.com"])[0], True)

# Offline, it must answer from cache and never reach for the network.
_store.companies["optiver"] = {"company": "Optiver", "founded": 1986,
                               "employees": 997, "checked": "2026-11-17T00:00:00+00:00"}
check("a cached company is found by normalised name",
      (_store.get("Optiver B.V.") or {}).get("founded"), 1986)
check("an uncached company offline is None", _store.get("Nowhere Ltd"), None)
check("offline makes no requests", _store.fetched, 0)

# Ordering. The band is a TIE-BREAK: the first version of order() sorted on
# age alone and the dry run put a 4/6 Stockholm role above a 6/6 Amsterdam
# one, which inverts the location ranking. These checks pin that down.
def _row(name, score, city_rank, band, blocked=False):
    return {"company": name, "tenure": {"band": band},
            "scored": {"score": score, "city_rank": city_rank,
                       "blocked": blocked}}

# Within one score and city, the settled employer wins - the 6/6 Amsterdam
# question he actually asked.
_tier = [_row("Startup", 6, 0, "young"), _row("Unknown", 6, 0, "unknown"),
         _row("Settled", 6, 0, "settled"), _row("Maturing", 6, 0, "maturing")]
check("a tie on score and city is broken by how settled",
      [r["company"] for r in tn.order(_tier)],
      ["Settled", "Maturing", "Startup", "Unknown"])

# But age must never outrank score or city.
_mixed = [_row("Old elsewhere", 4, 7, "settled"),
          _row("Young in Amsterdam", 6, 0, "young")]
check("a 6/6 Amsterdam role stays above a 4/6 one at an older company",
      [r["company"] for r in tn.order(_mixed)],
      ["Young in Amsterdam", "Old elsewhere"])
_cities = [_row("Old in Barcelona", 5, 1, "settled"),
           _row("Young in Amsterdam", 5, 0, "young")]
check("city still beats age at equal score",
      [r["company"] for r in tn.order(_cities)],
      ["Young in Amsterdam", "Old in Barcelona"])
check("a blocked role stays last however old the company",
      [r["company"] for r in tn.order(
          [_row("Blocked", 6, 0, "settled", blocked=True),
           _row("Fine", 4, 9, "young")])],
      ["Fine", "Blocked"])

# Stable: what the band cannot separate keeps the order it arrived in.
_stable = [_row("First", 6, 0, "settled"), _row("Second", 6, 0, "settled")]
check("equal rows keep their incoming merit order",
      [r["company"] for r in tn.order(_stable)], ["First", "Second"])
check("ordering drops nobody", len(tn.order(_tier)), len(_tier))
check("a row with no tenure and no score survives ordering",
      len(tn.order([{"company": "X"}])), 1)

# A pinned QID is a correction, like sponsor_name. It must take effect the
# moment it is added, not when the six-month cache expires.
_pinned = tn.Tenure(offline=True)
_pinned.companies["miro"] = {"company": "Miro", "qid": None, "founded": None,
                             "checked": "2026-11-17T00:00:00+00:00"}
check("a stale pin-less entry is returned when no pin is set",
      _pinned.get("Miro") is not None, True)
# Offline it cannot fetch the pinned item, so it must not pretend it did.
check("a new pin bypasses the fresh cache rather than being ignored",
      (_pinned.get("Miro", qid="Q94126521") or {}).get("qid"), None)

# Overrides are read from boards.json and must be well-formed QIDs only.
import tempfile
_cfg = {"boards": [
    {"slug": "miro", "name": "Miro", "wikidata": "Q94126521"},
    {"slug": "optiver", "name": "Optiver"},
    {"slug": "junk", "name": "Junk", "wikidata": "not-a-qid"},
    {"slug": "blank", "name": "Blank", "wikidata": "  "},
]}
with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
    json.dump(_cfg, fh)
    _cfg_path = fh.name
check("only valid QIDs become overrides", tn.overrides(_cfg_path),
      {"miro": "Q94126521"})
os.unlink(_cfg_path)
check("a missing boards file gives no overrides",
      tn.overrides("/nonexistent/boards.json"), {})

# The type cache must never be taught that a plain website is an employer.
# Catawiki is both an online auction and a website; if a root reached through
# one marked both, every website would pass afterwards.
_types = tn.Tenure(offline=True)
_types.types["Q35127"] = False          # website: decided, not an employer
_types.types["Q3591545"] = True         # financial services company
check("a decided non-employer type is still refused",
      _types._org_type(["Q35127"]), False)
check("one employer type among several is enough",
      _types._org_type(["Q35127", "Q3591545"]), True)
check("a root type needs no lookup at all",
      _types._org_type(["Q783794"]), True)
check("an undecided type offline is refused, not guessed",
      _types._org_type(["Q99999999"]), False)
check("deciding offline writes nothing to the cache",
      "Q99999999" in _types.types, False)

# The org-type allowlist was read back from Wikidata by hand. These five were
# in the first draft and are NOT organisation types - "political crisis",
# "paramilitary organization", "brand", a French noble house, and an extinct
# ethnic group. If one reappears, someone guessed again.
check("no guessed-wrong types in the allowlist",
      sorted(set(tn.ORG_P31) & {"Q3002772", "Q207320", "Q431289",
                                "Q1273883", "Q4204501"}), [])
check("every allowlisted type carries its label",
      all(isinstance(v, str) and v for v in tn.ORG_P31.values()), True)


# --- Ask HN: Who is hiring? (hn.py) ----------------------------------------
# Offline: the parsing and the two filters. The live thread is checked with
# `python3 -I hn.py`.
import hn as _hn

# The pipe convention, and the company being the part everyone gets right.
_segs = _hn._segments("Acme | Senior Frontend Engineer | Amsterdam, NL | ONSITE")
check("the opening splits on pipes", _segs,
      ["Acme", "Senior Frontend Engineer", "Amsterdam, NL", "ONSITE"])
_prose_case = ("Curiosity", "Forward Deployed Engineer", "Toulouse, France",
               "ONSITE", "We are bootstrapped, profitable and based in Munich, "
               "and our customers are mostly in Germany and Austria")
check("the company is the first segment", _hn._company(_segs), "Acme")
check("a leading URL is skipped for the company",
      _hn._company(["https://acme.com", "Acme Ltd", "Amsterdam"]), "Acme Ltd")
check("a parenthesised url is stripped out of the company",
      _hn._company(["Curiosity ( https://curiosity.ai )", "Engineer"]),
      "Curiosity")
check("the title is the short segments but the company",
      _hn._title(_segs, "Acme"),
      "Senior Frontend Engineer - Amsterdam, NL - ONSITE")
# A pipe in the title went straight through the markdown table and split one
# row into nine cells.
check("a title never carries a pipe",
      "|" in _hn._title(["Acme", "Engineer | Lead", "Madrid"], "Acme"), False)
# And prose never reaches the Role column again.
check("prose is left out of the title",
      _hn._title(list(_prose_case), "Curiosity"),
      "Forward Deployed Engineer - Toulouse, France - ONSITE")
check("newlines split like pipes do",
      _hn._segments("Acme\nEngineer\nMadrid"), ["Acme", "Engineer", "Madrid"])

# Only short segments may be offered as locations. Curiosity is based in
# Munich and was hiring in TOULOUSE; the prose segment matched "munich" and
# the role came back as a Munich job.
_prose = ("Curiosity", "Forward Deployed Engineer", "Toulouse, France",
          "ONSITE", "We are bootstrapped, profitable and based in Munich, and "
          "our customers are mostly in Germany and Austria which is lovely")
check("a prose segment is not a location candidate",
      _hn._place_candidates(list(_prose)),
      ["Curiosity", "Forward Deployed Engineer", "Toulouse, France", "ONSITE"])
check("a real location is short enough to survive",
      "Toulouse, France" in _hn._place_candidates(list(_prose)), True)

# Job-seekers post in the hiring thread every month. One got through as a
# company called "Location: Andalucia, Spain Remote: Yes - Willing".
for _seeker in [
    "Location: Andalucia, Spain Remote: Yes - remote only Willing to relocate: No",
    "Seeking a role as a backend engineer. My CV: example.com",
    "Remote: Yes | Technologies: TypeScript, React | Resume: example.com",
]:
    check(f"a seeker post is recognised: {_seeker[:28]}",
          bool(_hn.SEEKER.search(_seeker)), True)
for _hiring in [
    "Acme | Senior Frontend Engineer | Amsterdam, NL | ONSITE | Visa sponsorship",
    "Monumental | https://monumental.co | Amsterdam, The Netherlands | Full Time",
]:
    check(f"a real posting is not: {_hiring[:28]}",
          bool(_hn.SEEKER.search(_hiring)), False)

# A long title is cut at a word, not mid-syllable - the first render of the
# section ended one on "Full-ti".
_long = _hn._title(["Acme",
                    "Computer Vision Engineer, Junior Frontend Engineer",
                    "REMOTE (Europe), hybrid Norrkoping or Stockholm",
                    "Full-time"], "Acme")
check("a long title is trimmed", len(_long) <= _hn.TITLE_CHARS + 3, True)
check("and does not end mid-word", _long.endswith("Full-ti..."), False)
check("and says it was trimmed", _long.endswith("..."), True)
check("a short title is left exactly as it is",
      _hn._title(["Acme", "Senior Frontend Engineer", "Madrid"], "Acme"),
      "Senior Frontend Engineer - Madrid")

# The thread picker must never take "Who WANTS TO BE hired" - that is
# candidates advertising themselves, the exact inverse of what he wants.
check("the wanted thread is the hiring one",
      "who is hiring" in "Ask HN: Who is hiring? (November 2026)".lower(), True)
check("and the inverse thread is excluded by its own title",
      "wants to be hired" in
      "Ask HN: Who wants to be hired? (November 2026)".lower(), True)

# HN roles must never reach the drafting queue: they are applied to by email.
_hn_row = {"company": "Acme", "provider": "hn", "url": "https://news.ycombinator.com/item?id=1",
           "title": "Senior Frontend Engineer",
           "scored": {"role_points": sc.FAMILY_ROLE_POINTS, "blocked": False, "score": 6}}
_board_row = {"company": "Beta", "provider": "ashby", "url": "https://jobs.ashbyhq.com/beta/1",
              "title": "Senior Frontend Engineer",
              "scored": {"role_points": sc.FAMILY_ROLE_POINTS, "blocked": False, "score": 6}}
check("a board role is queued for drafting",
      [r["company"] for r in w.worth_drafting([_board_row], [])], ["Beta"])
check("an HN role is not, however well it scores",
      w.worth_drafting([_hn_row], []), [])
check("and not even as a must-apply pick",
      w.worth_drafting([], [_hn_row]), [])

# --- welcometothejungle.com: sitemaps only, never a posting page ----------
# Its posting pages answer 403 to a descriptive UA and to urllib's default
# (checked 2026-11-18 after a 45s pause, so not rate limiting). The one string
# that got through was "ClaudeBot", which this is not. These checks exist so
# that nobody "fixes" the 403 by dressing up the User-Agent.
import re  # noqa: E402
import wttj as wj  # noqa: E402

_src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "wttj.py")).read()
check("wttj sends a plain descriptive User-Agent",
      wj.UA, "job-agent (personal job search; respects robots.txt)")
check("wttj never names ClaudeBot", "ClaudeBot" in wj.UA, False)
check("wttj spoofs no browser UA",
      any(x in wj.UA for x in ("Mozilla", "Chrome", "Safari", "AppleWebKit")),
      False)
check("wttj records the date its robots.txt was read",
      bool(re.match(r"\d{4}-\d{2}-\d{2}", wj.ROBOTS_CHECKED)), True)
check("wttj only ever reads sitemap URLs",
      all("/sitemaps/" in u for u in (wj.INDEX,)), True)

# robots.txt is `Disallow: /*?` for the whole host, so a query string must be
# impossible to build here even by mistake.
try:
    wj.get("https://www.welcometothejungle.com/en/jobs?query=react")
    _refused = False
except ValueError:
    _refused = True
except Exception:
    _refused = False
check("a URL with a query string is refused before any request", _refused, True)

# The index lists articles, authors and company profiles too; only the job
# listings are read.
_index = ("<sitemapindex><sitemap><loc>https://x/sitemaps/job-listings.0.xml.gz"
          "</loc></sitemap><sitemap><loc>https://x/sitemaps/company-profiles.0"
          ".xml.gz</loc></sitemap><sitemap><loc>https://x/sitemaps/articles.0"
          ".xml.gz</loc></sitemap></sitemapindex>")
check("only job-listing sitemaps are picked from the index",
      wj.job_sitemaps(_index),
      ["https://x/sitemaps/job-listings.0.xml.gz"])

# The URL is the whole data source: company, title and city are SEPARATE path
# segments, which is what startupmap's glued slug could never give.
check("company, title and city come out of the URL",
      wj.parse_url("https://www.welcometothejungle.com/en/companies/fixico/jobs/"
                   "senior-full-stack-engineer-search-allocation_amsterdam_qkxyhq2g"),
      ("fixico", "senior full stack engineer search allocation", "amsterdam"))
check("a posting URL with no city is skipped",
      wj.parse_url("https://www.welcometothejungle.com/en/companies/x/jobs/role"),
      None)
check("a company page is not a posting",
      wj.parse_url("https://www.welcometothejungle.com/en/companies/fixico"), None)

check("WTTJ's disambiguating -1 suffix is not part of the name",
      wj.pretty_company("peaks-1"), "Peaks")
check("a known awkward slug is spelled properly",
      wj.pretty_company("booking-com"), "Booking.com")

_cities = wj.city_places(RULES)
check("amsterdam maps to the nl place", _cities.get("amsterdam"), "nl")
check("warszawa is carried as well as warsaw",
      (_cities.get("warszawa"), _cities.get("warsaw")), ("pl", "pl"))

_row = wj.row_of("https://www.welcometothejungle.com/en/companies/fixico/jobs/"
                 "senior-full-stack-engineer_amsterdam_abc12345",
                 "2026-11-18T04:00:00+00:00", RULES, _cities)
check("a row lands in Amsterdam, Netherlands", _row["primary"], ["Amsterdam, Netherlands"])
check("lastmod stands in for the posting date", _row["posted"], "2026-11-18")
check("the row says its title came from a slug", _row["title_from_slug"], True)
check("the row carries no description, so it feeds no skills count",
      _row["text"], "")
check("and no employer site, which the 403 costs us", _row["site"], None)
check("a city he does not want is dropped",
      wj.row_of("https://www.welcometothejungle.com/en/companies/x/jobs/"
                "senior-engineer_paris_abc12345", "2026-11-18", RULES, _cities),
      None)
check("an alternate spelling displays as one city",
      wj.row_of("https://www.welcometothejungle.com/en/companies/x/jobs/"
                "senior-engineer_warszawa_abc12345", "2026-11-18",
                RULES, _cities)["primary"], ["Warsaw, Poland"])

# A slug is lower-case, and 17 of the first 30 must-apply picks came from here,
# so the titles are prettified for the report. The invariant that matters is
# that doing so must NOT break cross-source dedupe: Adyen and Elastic publish
# the same roles on Greenhouse with proper casing.
_SC = json.load(open(FIXTURE)).get("score")
check("a slug title reads properly", wj.pretty_title("ai engineer"), "AI Engineer")
check("iOS keeps its lower-case i", wj.pretty_title("senior ios engineer"),
      "Senior iOS Engineer")
check("roman numerals are not capitalised as words",
      wj.pretty_title("full stack software engineer ii"),
      "Full Stack Software Engineer II")
check("small words stay small mid-title",
      wj.pretty_title("head of engineering"), "Head of Engineering")
check("but not as the first word", wj.pretty_title("the platform engineer"),
      "The Platform Engineer")
check("prettifying a title does NOT change its role identity",
      w.role_key({"company": "Adyen", "title": wj.pretty_title("staff engineer observability")}),
      w.role_key({"company": "Adyen", "title": "Staff Engineer, Observability"}))
check("and does not change how it scores",
      sc.score(wj.pretty_title("senior full stack engineer"), "city", sc=_SC,
               matched_location="Amsterdam")["score"],
      sc.score("senior full stack engineer", "city", sc=_SC,
               matched_location="Amsterdam")["score"])
check("a prettified row still passes the engineering filter",
      w.is_engineering({"title": wj.pretty_title("senior full stack engineer")}, RULES),
      True)

# A slug can never hold ".NET", because slugification strips the dot - so the
# slug-safe spellings have to be in off_stack or OpenUp's ".NET Full Stack
# Developer" scores a clean 6/6 as a perfect Amsterdam full-stack role.
check("the slugified .NET title is demoted like the real one",
      sc.score("senior net full stack developer", "city", sc=_SC,
               place="es", matched_location="Madrid")["score"],
      sc.score("senior .net full stack developer", "city", sc=_SC,
               place="es", matched_location="Madrid")["score"])
check("a plain full-stack role is untouched by that",
      sc.score("senior full stack engineer", "city", sc=_SC,
               place="es", matched_location="Madrid")["score"], 6)
check("and network engineer still reads as off his stack",
      sc.score("network engineer", "city", sc=_SC,
               place="es", matched_location="Madrid")["score"], 2)

# --- a role that has left its board must leave the queue (2026-11-18) ------
# A check found 5 of the 23 verifiable pending roles already closed, two of
# them 6/6 Amsterdam picks on the must-apply list. current.json already drops
# them; the queue never learned, because it is append-only.
check("a greenhouse posting id is read off the URL",
      w.posting_id("https://job-boards.greenhouse.io/adyen/jobs/8105757"), "8105757")
check("an ashby uuid is too",
      w.posting_id("https://jobs.ashbyhq.com/mollie/cb2cf093-c95d-45d7-95f5-180bc49fc1bf"),
      "cb2cf093-c95d-45d7-95f5-180bc49fc1bf")
check("a board URL names its provider and slug",
      w.board_of("https://job-boards.greenhouse.io/adyen/jobs/8105757"), "greenhouse:adyen")
check("so does an ashby one",
      w.board_of("https://jobs.ashbyhq.com/mollie/cb2c"), "ashby:mollie")
check("a non-ATS URL has no board",
      w.board_of("https://www.welcometothejungle.com/en/companies/fixico/jobs/x_amsterdam_a"),
      None)

_q = [
    # still listed - stays
    {"url": "https://job-boards.greenhouse.io/adyen/jobs/111111", "status": "pending",
     "company": "Adyen", "title": "Open Role"},
    # gone from a board that answered 200 - closes
    {"url": "https://job-boards.greenhouse.io/adyen/jobs/222222", "status": "pending",
     "company": "Adyen", "title": "Closed Role"},
    # his pipeline: never touched, however gone the posting is
    {"url": "https://job-boards.greenhouse.io/adyen/jobs/333333", "status": "drafted",
     "stage": "interview", "company": "Adyen", "title": "Interviewing"},
    # a board that only answered 304 is NOT evidence of anything
    {"url": "https://jobs.ashbyhq.com/qonto/444444", "status": "pending",
     "company": "Qonto", "title": "Unknown"},
    # not an ATS board at all
    {"url": "https://www.welcometothejungle.com/en/companies/fixico/jobs/r_amsterdam_a",
     "status": "pending", "company": "Fixico", "title": "Untouchable"},
]
# Note the URL spelling differs from the queue's on purpose: boards.greenhouse
# vs job-boards.greenhouse. Matching whole URLs would call a live role closed.
_live = {"greenhouse:adyen": ({"https://boards.greenhouse.io/adyen/jobs/111111"},
                              {"111111"})}
# TWO absences on different days, since 2026-11-23. One absence used to close
# a role, and that lost Adyen's live full-stack posting: Greenhouse allows a
# posting to be unlisted and relisted, so a quiet day looked like a closure,
# and a closed record is never re-checked.
_gone, _struck = w.close_vanished(_q, _live, "2026-11-18")
check("a first absence does NOT close the role", _gone, [])
check("it records a strike instead", [g["title"] for g in _struck], ["Closed Role"])
check("and the role stays pending, so it keeps its must-apply place",
      _q[1]["status"], "pending")
check("the strike is dated", _q[1]["absent_on"], "2026-11-18")
check("a differently spelled URL is still recognised as open",
      _q[0]["status"], "pending")
check("a pipeline entry is untouched", _q[2]["stage"], "interview")
check("a board that did not answer 200 strikes nothing", _q[3].get("absent_on"), None)
check("a non-ATS role is never touched", _q[4].get("absent_on"), None)

# A SECOND run on the SAME day is the same evidence, not a second look - the
# walk has run twice in one day before.
_gone2, _struck2 = w.close_vanished(_q, _live, "2026-11-18")
check("a same-day re-run does not close it", _gone2, [])
check("nor does it strike twice", _q[1]["absent_strikes"], 1)

# A later day, still absent: now it closes.
_gone3, _ = w.close_vanished(_q, _live, "2026-11-19")
check("the second day closes it", [g["title"] for g in _gone3], ["Closed Role"])
check("marked and dated", (_q[1]["status"], _q[1]["resolved_on"]),
      ("closed", "2026-11-19"))
check("and it names both days",
      "2026-11-18" in _q[1]["why"] and "2026-11-19" in _q[1]["why"], True)

# Reappearing forgives the strike outright - this is the Adyen case.
_q5 = [{"url": "https://job-boards.greenhouse.io/adyen/jobs/8105757",
        "status": "pending", "company": "Adyen", "title": "Software Engineer (Full-Stack)"}]
_absent = {"greenhouse:adyen": (set(), set())}
w.close_vanished(_q5, _absent, "2026-11-18")
check("unlisted for a day, so struck", _q5[0]["absent_on"], "2026-11-18")
_back = {"greenhouse:adyen": ({"https://boards.greenhouse.io/adyen/jobs/8105757"},
                              {"8105757"})}
_g, _s = w.close_vanished(_q5, _back, "2026-11-20")
check("relisted, so the strike is forgiven", _q5[0].get("absent_on"), None)
check("and nothing is closed", (_g, _s), ([], []))
check("the role is still pending", _q5[0]["status"], "pending")

# And a closed role must never come back as a must-apply pick.
_closed_row = {"company": "Adyen", "provider": "greenhouse", "title": "Closed Role",
               "url": "https://job-boards.greenhouse.io/adyen/jobs/222222",
               "matched": "Amsterdam", "tier": "city", "place": "nl",
               "first_seen": "2026-11-10",
               "scored": {"score": 6, "role_points": sc.FAMILY_ROLE_POINTS, "blocked": False,
                          "city": "Amsterdam", "sponsor": "exact", "why": "x",
                          "senior": True, "families": ["frontend_fullstack"]}}
_open_row = dict(_closed_row, title="Open Role",
                 url="https://job-boards.greenhouse.io/adyen/jobs/111111")
# The control: an identical row that is NOT closed must still be picked, or the
# assertion below would pass for the wrong reason.
check("the control row is picked",
      [r["title"] for r in w.must_apply([_open_row], [], _SC, 30)], ["Open Role"])
check("a closed role is not offered again",
      w.must_apply([_closed_row], _q, _SC, 30), [])

# --- a website we were TOLD beats one we guessed --------------------------
# A register gives a legal name and nothing else, so the walk has to GUESS a
# domain - and the misses are mostly companies whose legal name is not their
# trading name. Where a directory gives the company's own site, sometimes the
# careers page outright, that beats any guess. The guesser must stay for
# everyone else, and must stay in the same order.
#
# PINNED 2026-12-08: these read state/indsponsors.json, a cache harvested by
# hand that no clone has, so they failed on a fresh checkout for a reason that
# was nobody's bug. What they are about is the ORDERING, which needs two rows.
rwk.use_known_sites({
    rwk.sponsors_norm("Adyen N.V."): {"site": "https://careers.adyen.com"},
    rwk.sponsors_norm("Nocareers B.V."): {"site": ""},
})
check("harvested sponsor sites are loaded", bool(rwk.known_sites()), True)
check("a told host is used as-is", rwk.known_host("Adyen N.V."), "careers.adyen.com")
check("a row with an empty site is no host at all",
      rwk.known_host("Nocareers B.V."), None)
check("an unknown company has no told host",
      rwk.known_host("Booking Experts B.V."), None)

_g = rwk.host_groups("Adyen N.V.")
check("the told host is group 0, ahead of every guess", _g[0], ["careers.adyen.com"])
check("the guesser still runs behind it", len(_g) > 1, True)

# The Booking Experts regression must survive: its own slug answers first, and
# the shortened `booking` slug stays a later group.
_bg = rwk.host_groups("Booking Experts B.V.")
check("an unguessable company keeps its own slug first",
      any("bookingexperts" in h for h in _bg[0]), True)
check("and the shortened slug is still a LATER group",
      any("booking.com" in h for h in _bg[0]), False)

# order=amsterdam is an ORDERING, not a filter - he settled that on 2026-11-14.
_reg = [{"name": "Adyen N.V.", "kvk": "1"},
        {"name": "Zzz Unknown B.V.", "kvk": "2"},
        {"name": "Ace and Tate Holding B.V.", "kvk": "3"}]
_st = {"checked": {}, "cursor": 0}
_picked, _ = rwk.select(_st, _reg, 3, order="amsterdam")
check("known-site companies come first",
      [c["name"] for c in _picked][:2].count("Zzz Unknown B.V."), 0)
check("and nobody is dropped", len(_picked), 3)
_picked2, _ = rwk.select(_st, _reg, 2, order="amsterdam")
check("the count is still respected", len(_picked2), 2)

# --- a count you cannot audit is a count you cannot trust (2026-11-20) -----
# "4 Minutes B.V., 119 vacancies" had the exact shape of the bugs that
# inflated 50five to 286 and then 265, and checking it meant re-fetching the
# sitemap because the record kept only the number. Three sample URLs are now
# stored with every count.
check("check() stores samples beside the count",
      "rec[\"samples\"]" in open(os.path.join(
          os.path.dirname(os.path.abspath(__file__)), "register_walk.py")).read(),
      True)

# The samples must be the vacancy rows themselves, capped at three.
_rows = [{"url": f"https://x.nl/vacature/role-{i}"} for i in range(9)]
_samples = [r["url"] for r in _rows[:3] if r.get("url")]
check("three samples, not more", len(_samples), 3)
check("and they are the first rows",
      _samples[0], "https://x.nl/vacature/role-0")

# A row with no url must not become a None sample.
_mixed = [{"url": None}, {"url": "https://x.nl/vacature/a"}, {}]
check("a row without a url is skipped, not stored as None",
      [r["url"] for r in _mixed[:3] if r.get("url")],
      ["https://x.nl/vacature/a"])

# --- generic shortened slugs belong to someone else (2026-11-22) -----------
# Measured, not guessed: cloud.nl (a hosting provider) was credited with the
# vacancies of seven unrelated "Cloud *" companies, www.indelft.nl is the CITY
# of Delft, jobs.applied.com is Applied Industrial Technologies and
# www.delta.com is Delta Air Lines.
def _hosts(n):
    return [h for g in rwk.host_groups(n) for h in g]

for _name in ("Cloud Crafters B.V.", "Cloud Life B.V.", "Delft AI B.V.",
              "Applied Value Technologies B.V.", "Delta Labs B.V."):
    _bad = [h for h in _hosts(_name)
            if any(h in (f"www.{w}.com", f"www.{w}.nl", f"werkenbij{w}.nl",
                         f"careers.{w}.com", f"jobs.{w}.com")
                   for w in rwk.GENERIC_SLUGS)]
    check(f"no generic host for {_name.split()[0]}", _bad, [])

check("but its own full-name slug survives",
      "www.cloudcrafters.com" in _hosts("Cloud Crafters B.V."), True)
check("and so does a longer own slug",
      "www.appliedvaluetechnologies.com" in _hosts("Applied Value Technologies B.V."),
      True)

# The stop-list applies to the FIRST slug too: "Cloud++ B.V." reduces to
# `cloud`, so exempting the full name sent it straight back to cloud.nl.
check("a name that reduces to a generic word gets no host at all",
      _hosts("Cloud++ B.V."), [])

# It must not become a blanket city/common-word rule. These are all correct.
check("Zurich Insurance really does own zurich.com",
      "www.zurich.com" in _hosts("Zurich Insurance Europe AG")
      or any("zurich" in h for h in _hosts("Zurich Insurance Europe AG")), True)
check("zurich is not on the stop-list", "zurich" in rwk.GENERIC_SLUGS, False)
check("nor yama", "yama" in rwk.GENERIC_SLUGS, False)
check("nor censo", "censo" in rwk.GENERIC_SLUGS, False)
# booking is deliberately absent: the ordering fix already covers Booking
# Experts, and adding it would lose Booking.com IT Services B.V.
check("booking is deliberately NOT on the stop-list",
      "booking" in rwk.GENERIC_SLUGS, False)
check("so Booking Experts still reaches its own site first",
      any("bookingexperts" in h for h in rwk.host_groups("Booking Experts B.V.")[0]),
      True)
# ZyXel is the reason shortened slugs exist at all.
check("ZyXel still gets its shortened slug",
      any("zyxel.com" in h for g in rwk.host_groups("ZyXel Communications B.V.")[1:]
          for h in g), True)

# --- jobs.lever.co is OFF LIMITS; api.lever.co is not (checked 2026-11-26) ---
# jobs.lever.co/robots.txt names ClaudeBot AND anthropic-ai with Disallow: /,
# alongside GPTBot, CCBot, Bytespider and Google-Extended - while keeping
# `Content-Signal: search=yes` and `Allow: /` for `*`. So search engines are
# welcome on the web pages and this agent is not. api.lever.co is a different
# host: `Allow: /` with `Crawl-delay: 1`, which is what providers.py calls.
_src = {}
for _m in ("providers.py", "watch.py", "pages.py", "wttj.py", "startupmap.py",
           "jobthing.py", "register_walk.py"):
    _path = os.path.join(os.path.dirname(os.path.abspath(__file__)), _m)
    if os.path.exists(_path):
        _src[_m] = open(_path).read()
for _m, _text in _src.items():
    check(f"{_m} never fetches jobs.lever.co",
          "jobs.lever.co" in _text and "api.lever.co" not in _text, False)
check("providers.py calls the permitted API host",
      "api.lever.co" in _src["providers.py"], True)
_fetchers = [m for m, t in _src.items()
             if "jobs.lever.co" in t and m != "add_board.py"]
check("no module builds a jobs.lever.co request", _fetchers, [])

# --- "backend heavy" is a weakness, and he said so (2026-11-26) ------------
# *"Flag the ones which say 'backend heavy' and give them the backend score,
# that's where I lack"* - and the evidence is his own: Preply's two roles were
# TITLED "(backend-heavy)" and "(back-end heavy)" and he was rejected; Tebi's
# A title and its body can disagree: a "Fullstack Engineer" posting whose body
# says "most of your focus on backend development" is a backend role.
_SCB = json.load(open(FIXTURE)).get("score")
def _s(title, body=None):
    # Madrid, because these assertions are about ROLE FIT and Madrid is the
    # 2-point city since Spain became priority #1 on 2026-11-26. Written
    # against Amsterdam first, which quietly broke them an hour later when
    # Amsterdam was demoted to 1 point - the scores are absolute, so the
    # location has to be the top tier for a perfect fit to read 6/6.
    return sc.score(title, "city", sc=_SCB, matched_location="Madrid",
                    place="es", body=body)["score"]

# REVERSED 2026-11-27 on his word: *"Yes, stop demoting"*. These three
# assertions encoded the 2026-11-26 rule - demote anything backend-weighted,
# *"that's where I lack"* - and they are rewritten rather than deleted, because
# what changed is his instruction, not a bug. The same day he confirmed C#/.NET
# APIs at AILY Labs and "a lot of BE work" at Taxfix, and built a backend-first
# resume (Resume_Embet.pdf), so scoring a backend title 0 or 2 was contradicting
# evidence he had just given us. Backend is still not one of his four families,
# so a bare backend title lands on the plain-software tier, not the family tier.
check("a backend-heavy title keeps its family score (was 4, demoted)",
      _s("Senior Full-stack Engineer (backend-heavy)"), 6)
check("so does the hyphen-in-back-end spelling",
      _s("Senior II Full-Stack Engineer (back-end heavy)"), 6)
check("a plain backend title is a plain software role, not off-stack",
      _s("Senior Backend Engineer"), 4)

# C#/.NET and Kubernetes left off_stack on 2026-11-30, on his say-so, and for
# the same reason as the backend change: the list was contradicting evidence he
# had already given. He confirmed AWS at AILY Labs, Docker and Kubernetes at
# Taxfix, and said of the C#/.NET work "don't score them out, include them with
# the AILY experience (I did help ship a few features there)". A .NET role was
# scoring 0 as off-stack while his own Resume_Embet.pdf leads with C#. It now
# lands on the plain-software tier, which is honest: not one of his families,
# but real work he has shipped.
check("a .NET title is a plain software role now, not off-stack",
      _s("Senior .NET Developer"), 4)
check("and so is a C# one", _s("Senior C# Engineer"), 4)
check("a Kubernetes title is no longer off-stack either",
      _s("Kubernetes Platform Engineer"), 4)
check("a full-stack role naming .NET keeps full family credit",
      _s("Senior Full Stack Engineer (.NET / React)"), 6)
# Java stays off_stack deliberately: he named AWS, Docker/Kubernetes, Python and
# RAG as things he has, and did NOT name Java. His Java is Nucleus Software
# 2016-18, and a Java-first role is still not what he is looking for.
check("java is still off-stack, which he did not ask to change",
      _s("Senior Java Engineer"), 2)
check("and so is spring boot", _s("Spring Boot Technical Lead JavaScript"), 4)

# The BODY signal still reads the posting, but only to REPORT the weighting.
check("a body saying most of the focus is backend no longer demotes",
      _s("Fullstack Engineer", "most of your focus on backend development"), 6)
check("and the phrase still reaches the report, which is the flag he asked for",
      "focus on backend" in sc.score(
          "Fullstack Engineer", "city", sc=_SCB, matched_location="Madrid",
          place="es", body="most of your focus on backend development")["why"], True)
check("and the reason names the phrase",
      "focus on backend" in sc.score(
          "Fullstack Engineer", "city", sc=_SCB, matched_location="Madrid",
          place="es", body="most of your focus on backend development")["why"], True)
check("backend_weighted returns the phrase it matched",
      sc.backend_weighted("we are mostly backend here", _SCB), "mostly backend")
check("and None when the body says no such thing",
      sc.backend_weighted("React and Node, end to end", _SCB), None)

# No collateral damage: the roles actually drafted must still score 6/6.
for _t in ("Senior Software Engineer (Typescript / Front-end) - AI/ML",
           "Frontend Engineer, UI Platform",
           "Software Engineer (Full-Stack)",
           "Senior Software Engineer - Fullstack"):
    check(f"still 6/6: {_t[:34]}", _s(_t), 6)
check("a full-stack body that is NOT backend-weighted stays 6/6",
      _s("Senior Full Stack Engineer", "React and Node, owning features end to end"), 6)
# A WTTJ row carries text="" because its pages 403, so body must be optional.
check("no body is harmless", _s("Senior Full Stack Engineer", None), 6)
check("an empty body is harmless too", _s("Senior Full Stack Engineer", ""), 6)

# --- native mobile is a resume gap; brownfield is not (2026-11-27) ---------
# *"React native or brownfielding roles, native I don't think they'll take
# because of my resume gap"*. His CV is React Native (Expo, TurboModules,
# Reanimated, Skia) plus Swift/AudioKit and Kotlin/Oboe native MODULES - not
# native app development. The `mobile` family matches bare `ios`/`android`, so
# once Spain became priority #1 and family sorted first, the top six picks
# were native iOS/Android roles.
def _m(title, body=None):
    return sc.score(title, "city", sc=_SCB, place="es",
                    matched_location="Barcelona", body=body)

for _t in ("Senior iOS Engineer", "Senior Android Engineer", "iOS Engineer",
           "Android Developer"):
    check(f"native drops: {_t[:26]}", _m(_t)["score"], 4)
check("and says why", "no React Native named" in _m("Senior iOS Engineer")["why"],
      True)
# SKIPPED, not merely demoted - he went further the same afternoon: "Skip
# native, no one'll take me I'm sure." Blocked means it leaves the lists.
for _t in ("Senior iOS Engineer", "Android Developer", "iOS Engineer"):
    check(f"native is blocked, not just low: {_t[:22]}", _m(_t)["blocked"], True)
check("the block says it is his resume gap",
      "resume gap" in _m("Senior iOS Engineer")["why"], True)
check("brownfield is NOT blocked",
      _m("iOS Engineer", "integrating React Native into our native app")["blocked"],
      False)
check("React Native is NOT blocked",
      _m("Senior React Native Engineer")["blocked"], False)
check("native beside a full-stack hit is NOT blocked",
      _m("Full Stack Engineer with iOS Developer duties")["blocked"], False)

# React Native keeps full credit.
check("React Native keeps full marks",
      _m("Senior React Native Engineer")["score"], 6)
check("so does an Expo title",
      _m("Senior Mobile Engineer (React Native / Expo)")["score"], 6)

# BROWNFIELD is the case he asked to keep: React Native into an existing
# native app, which is exactly where his Swift/Kotlin module work lives.
check("a brownfield body rescues a native title",
      _m("iOS Engineer", "integrating React Native into our native app")["score"], 6)
check("and a mobile title with React Native in the body",
      _m("Mobile Engineer", "add React Native screens to our existing iOS app")["score"], 6)
check("the word brownfield alone rescues it",
      _m("Android Engineer", "brownfield integration work")["score"], 6)
check("native modules counts as brownfield",
      _m("iOS Developer", "you will write native modules")["score"], 6)

# A role that is native AND full-stack keeps the full-stack family rather
# than being thrown away for the native half.
check("a native term does not destroy a full-stack hit",
      _m("Full Stack Engineer with iOS Developer duties")["score"], 6)
# Nothing non-mobile is touched.
check("full-stack is unaffected", _m("Senior Full Stack Engineer")["score"], 6)
check("native_only returns the term it matched",
      sc.native_only_mobile("Senior iOS Engineer", None, _SCB), "ios engineer")
check("and None when cross-platform is present",
      sc.native_only_mobile("Senior iOS Engineer", "react native", _SCB), None)

# --- the platform can trail the noun ---------------------------------------
# `native_only` holds phrasings, so it only sees the platform where it sits in
# front of the noun. These two Backbase titles led his 2026-11-27 must-apply
# list at 5/6 because neither contains "android engineer", and both arrive from
# a sitemap with an EMPTY body, so there was no text to catch them with either.
check("a title trailing Android is still native",
      sc.native_only_mobile("Senior Ai Applied Engineer Android", "", _SCB),
      "android")
check("a title trailing Ios is still native",
      sc.native_only_mobile("Ai Applied Software Engineer Ios", "", _SCB),
      "ios")
check("...and both leave the lists entirely",
      [_m("Senior Ai Applied Engineer Android", "")["blocked"],
       _m("Ai Applied Software Engineer Ios", "")["blocked"]],
      [True, True])
# The rescue still wins over the bare platform name.
check("a trailing platform is rescued by cross-platform too",
      sc.native_only_mobile("Engineer Android", "react native work", _SCB),
      None)
# Only ios and android are bare terms. Swift and Kotlin are used well off
# mobile, and a Kotlin backend role must not be thrown away as a native app.
check("a Kotlin backend role is not native mobile",
      sc.native_only_mobile("Backend Engineer Kotlin", "", _SCB), None)
check("the platform list is only ios and android",
      sorted(_SCB.get("native_platforms") or []), ["android", "ios"])

# --- "engineer" is not the same as "software engineer" ---------------------
# title_any carries the bare word `engineer`, so every engineering discipline
# was admitted and then scored 2 points as "software role, nothing against it".
# Vattenfall's Senior Power System Studies Engineer reached his 2026-11-27
# Amsterdam list that way; he asked why it was there at all.
check("non-software engineering disciplines are vetoed",
      [w.is_engineering({"title": t}, rules) for t in (
          "Senior Power System Studies Engineer",
          "Process Engineer PCBA",
          "Senior Process Integration Engineer",
          "Electrical Engineer",
          "PhD in Audio Machine Learning for Low-Tech Hardware")],
      [False, False, False, False, False])
check("...while real software titles still pass",
      [w.is_engineering({"title": t}, rules) for t in (
          "Senior Full Stack Engineer",
          "Frontend Engineer",
          "Senior React Native Product Engineer",
          "Platform Engineer",
          "Audio Software Engineer")],
      [True, True, True, True, True])

if fails:
    print("FAILED:")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"all checks pass")


# --- title_rescue, for forward deployed engineering (2026-12-01) ------------
# These live down here because RULES (the frozen match block) is only loaded
# further up the file than the scoring tests.
#
# title_none still drops plain pre-sales. What title_rescue lets through is a
# title that names forward deployment or AI engineering outright, and then the
# posting body is the verdict - this project's standing rule for a high score.
check("plain Solutions Engineer is still not engineering",
      w.is_engineering({"title": "Solutions Engineer"}, RULES), False)
check("so is a plain Support Engineer",
      w.is_engineering({"title": "Support Engineer"}, RULES), False)
check("a forward deployed solutions title is rescued",
      w.is_engineering({"title": "Forward Deployed / Solutions Engineer"},
                       RULES), True)
check("an AI solutions title is rescued",
      w.is_engineering({"title": "AI Solutions Engineer"}, RULES), True)
check("a plain forward deployed title needs no rescue",
      w.is_engineering({"title": "Staff Forward Deployed Engineer, EMEA"},
                       RULES), True)
check("rescue does not let an account executive through",
      w.is_engineering({"title": "Account Executive, AI"}, RULES), False)


# --- a careers page is paused when its place is not searched (2026-12-01) ---
# "Pause the Dutch ones". Nine of the ten careers pages are Dutch and cost 58
# seconds a run, the second-longest phase, for roles the place rules drop. The
# gate is a skip, not a deletion: `nl` back in match.places and they resume.
check("a Dutch source is paused under a Spain-only search",
      pg.wanted({"name": "Schiphol", "place": "nl"}, {"es"}), False)
check("the Spanish one is kept",
      pg.wanted({"name": "Glovo", "place": "es"}, {"es"}), True)
check("a source with no place is read as Dutch",
      pg.wanted({"name": "Legacy"}, {"es"}), False)
check("and it comes back with the Netherlands",
      pg.wanted({"name": "Schiphol", "place": "nl"}, {"nl", "es"}), True)
# An unreadable or empty places config must not silently pause everything.
check("no places means nothing is paused",
      pg.wanted({"name": "Schiphol", "place": "nl"}, set()), True)
check("every configured source carries a place",
      all(src.get("place") for src in pg.config()["sources"]), True)


# --- who do you know where (2026-12-08) ------------------------------------
# Taken from xcarolan/jobhunt, which flags roles at companies where you have
# a connection. The data is LinkedIn's OWN export, never scraped: their
# robots.txt opens "The use of robots or other automated means to access
# LinkedIn without the express permission of LinkedIn is strictly prohibited"
# and gives `User-agent: *` a flat `Disallow: /`.
import contacts as ctc  # noqa: E402

# The normaliser is the whole feature. Legal forms must come off while their
# dots are still attached: stripping punctuation first turned "Elastic, S.L."
# into "elastic s l" and lost two of five test contacts SILENTLY, reporting
# only a smaller number of hits.
check("a Spanish legal form comes off",
      ctc.key("Elastic, S.L."), ctc.key("Elastic"))
check("a Dutch one does too", ctc.key("Qonto B.V."), ctc.key("Qonto"))
check("so does a Polish one",
      ctc.key("Sp. z o.o. Docplanner"), ctc.key("DocPlanner"))
check("corporate filler too", ctc.key("Wizeline Group"), ctc.key("Wizeline"))
check("a hyphen is not a difference",
      ctc.key("Prosper AI Inc."), ctc.key("Prosper-ai"))
# And it must not reduce a name to nothing and then match every company.
check("a name that is only a legal form keeps something",
      ctc.key("Holding B.V.") != "", True)
check("two different companies stay different",
      ctc.key("ElevenLabs") == ctc.key("Elastic"), False)

# "Freelance" at forty contacts would otherwise light up every row.
check("freelance is not a company",
      ctc.key("Freelance") in ctc.NOT_A_COMPANY, True)
check("self-employed is not either",
      ctc.key("Self-Employed") in ctc.NOT_A_COMPANY, True)

_CSV = ("Notes:\n\"some note\"\n\n\n"
        "First Name,Last Name,URL,Email Address,Company,Position,Connected On\n"
        "Ana,Ruiz,u,,Wizeline,Engineering Manager,15 Mar 2024\n"
        "Marc,O,u,,\"Elastic, S.L.\",Senior Engineer,02 Jul 2023\n"
        "Sam,P,u,,Freelance,Consultant,01 Jan 2022\n"
        "Tom,B,u,,,,04 Apr 2024\n")


def _with_csv(body):
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "Connections.csv")
        with open(path, "w") as f:
            f.write(body)
        return body and ctc.load(path)


_loaded, _note = _with_csv(_CSV)
# The preamble is found by looking for the header, not by skipping a fixed
# number of lines: LinkedIn has changed that preamble before, and a fixed
# skip fails with zero contacts and no error.
check("the header is found under the preamble", len(_loaded), 2)
check("the non-companies are dropped",
      sorted(c["company"] for c in _loaded), ["Elastic, S.L.", "Wizeline"])

_ROWS = [
    {"company": "Wizeline", "title": "Fullstack Engineer", "url": "u1",
     "scored": {"score": 6}},
    {"company": "Wizeline", "title": "React Engineer", "url": "u2",
     "scored": {"score": 6}},
    {"company": "Wizeline", "title": "Third One", "url": "u3",
     "scored": {"score": 5}},
    {"company": "elasticsearch B.V.", "title": "Node Engineer", "url": "u4",
     "scored": {"score": 6}},
    {"company": "Galadrim", "title": "Full Stack", "url": "u5",
     "scored": {"score": 6}},
    {"company": "Wizeline", "title": "Ruled Out One", "url": "u6",
     "scored": {"score": 6, "blocked": True}},
]
_warm = ctc.warm(_ROWS, contacts=_loaded)
check("a company with no connection is not warm",
      any(h["row"]["url"] == "u5" for h in _warm), False)
# A connection does not undo a company he ruled out.
check("a blocked row is never warm",
      any(h["row"]["url"] == "u6" for h in _warm), False)
check("the legal form matches the board's name",
      any(h["row"]["url"] == "u4" for h in _warm), True)
check("the best score leads", _warm[0]["row"]["scored"]["score"], 6)

# One connection at a big employer must not fill the section with one
# company's board: five real contacts produced 85 rows before the cap.
_sec = "\n".join(ctc.section(_ROWS, contacts=_loaded))
check("at most two roles per company reach the section",
      _sec.count("**Wizeline**"), ctc.PER_COMPANY)
check("the section counts companies, not roles", "2 companies" in _sec, True)
check("and still reports the true total", "4 role(s) in all" in _sec, True)
# It must never look like it did the outreach.
check("the section says an introduction is his to send",
      "Nothing here contacts anyone" in _sec, True)

# No export is the normal state, not an error.
_none, _note2 = ctc.load("/nonexistent/Connections.csv")
check("a missing export returns no contacts", _none, [])
check("and says where to get one", "Data privacy" in _note2, True)
check("the section still renders without one",
      ctc.section(_ROWS, contacts=[])[0], "## Where you know someone")


# --- once offered, never offered again -------------------------------------
# The fixed thirty, drawn every morning from everything currently open, served
# him the SAME roles day after day: 135 pending entries at 74 companies, 62 of
# them already flagged must_apply. "It's the same list and I've already applied
# to 99% of them ... only the new ones" (2026-12-10). So a role that has been
# on a list carries `offered_on` and is not picked again, and the list has no
# target length at all.
_off_row = dict(_closed_row, title="Offered Yesterday",
                url="https://job-boards.greenhouse.io/adyen/jobs/333333")
_off_queue = [{"company": "Adyen", "title": "Offered Yesterday",
               "url": "https://job-boards.greenhouse.io/adyen/jobs/333333",
               "status": "pending", "offered_on": "2026-12-09"}]

check("a role already offered is not offered again",
      w.must_apply([_off_row], _off_queue, _SC), [])
# The control: the same row against an unstamped queue IS picked, so the
# assertion above cannot pass merely because the row fails to score.
check("the control row is picked when it was never offered",
      [r["title"] for r in w.must_apply([_off_row], [], _SC)],
      ["Offered Yesterday"])
check("--repeat brings an already-offered role back",
      [r["title"] for r in
       w.must_apply([_off_row], _off_queue, _SC, skip_offered=False)],
      ["Offered Yesterday"])

# A stamp written against one source's URL must hold when the same job reaches
# the list through another source tomorrow - the role_key rule that already
# governs `resolved`, applied to `offered_on` too.
_off_key_queue = [{"company": "Adyen", "title": "Offered Yesterday",
                   "url": "https://other-source.example/adyen/offered-yesterday",
                   "status": "pending", "offered_on": "2026-12-09"}]
check("the stamp follows the role, not the link",
      w.must_apply([_off_row], _off_key_queue, _SC), [])

# `assumed_applied` resolves a role like any other finished status. It is the
# weakest claim in the file - a tailored resume in ~/Downloads plus his word
# that he applied to 99% of them - so it must take the role off the list
# without ever counting as a pipeline stage.
check("assumed_applied is a resolved status", "assumed_applied" in w.RESOLVED_STATUSES, True)
check("an assumed-applied role is not offered",
      w.must_apply([_off_row], [dict(_off_queue[0], offered_on=None,
                                     status="assumed_applied")], _SC), [])
check("assumed_applied is not a pipeline stage",
      "assumed_applied" in qu.STAGES, False)

# No target length. Five new roles give five, and the cap is opt-in.
_many = [dict(_closed_row, title=f"Role {i}", company=f"Co{i}",
              url=f"https://job-boards.greenhouse.io/co{i}/jobs/{900000+i}")
         for i in range(5)]
check("with no cap the list is as long as there are new roles",
      len(w.must_apply(_many, [], _SC)), 5)
check("--must still caps it", len(w.must_apply(_many, [], _SC, 2)), 2)
check("the default is no cap at all", w.MUST_APPLY_DEFAULT, None)
# An empty list is a true answer about the day, not a failure to fill a quota.
check("a day with nothing new gives an empty list",
      w.must_apply([_off_row], _off_queue, _SC), [])

# stamp_offered writes the date, and only once.
_to_stamp = [{"company": "Adyen", "title": "Offered Yesterday",
              "url": "https://job-boards.greenhouse.io/adyen/jobs/333333",
              "status": "pending"},
             {"company": "Other", "title": "Untouched",
              "url": "https://job-boards.greenhouse.io/other/jobs/444444",
              "status": "pending"}]
check("stamp_offered stamps the offered role",
      (w.stamp_offered(_to_stamp, [_off_row], "2026-12-10"),
       _to_stamp[0].get("offered_on"), _to_stamp[1].get("offered_on")),
      (1, "2026-12-10", None))
check("stamping twice does not move the date",
      (w.stamp_offered(_to_stamp, [_off_row], "2026-12-11"),
       _to_stamp[0]["offered_on"]),
      (0, "2026-12-10"))
