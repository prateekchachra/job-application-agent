#!/usr/bin/env python3
"""Roles at companies where you already know someone.

The idea is taken from xcarolan/jobhunt (MIT), which does one thing this
watcher did not: it flags the roles where you have a connection.

It is worth copying because of what a real search's own numbers tend to say,
not because the feature is clever. Applications sent cold through the big ATS
boards are competing with everyone else watching the same boards, and the
interviews come disproportionately from routes with fewer readers - a
company's own careers page, a smaller aggregator, and above all a person who
was asked to look. A referral skips the step the other channels are fighting
over. Nothing else in this repo pointed at that channel.

WHERE THE DATA COMES FROM, AND WHERE IT DOES NOT
------------------------------------------------
LinkedIn's **own export**: Settings -> Data privacy -> Get a copy of your
data -> Connections. It arrives as `Connections.csv` with name, company,
position and the date connected.

It is NOT scraped, and that is not a technical limit. linkedin.com/robots.txt
opens with:

    # Notice: The use of robots or other automated means to access LinkedIn
    # without the express permission of LinkedIn is strictly prohibited.
    # See https://www.linkedin.com/legal/user-agreement.

and gives `User-agent: *` a flat `Disallow: /`. That is a stronger
prohibition than jobs.lever.co's (which at least allows `*`) and it points at
the User Agreement, which governs a signed-in session too, not just
crawlers. Driving a logged-in LinkedIn from a browser tool is exactly what
that sentence forbids, and the practical risk is worse than the policy one: a
restricted LinkedIn account in the middle of a job search costs him more than
this feature is worth.

The export is the sanctioned route to the same data, and it is better data -
every connection at once, with company and title, rather than whatever a page
happened to render.

PRIVACY
-------
These are other people's names. So:
  - the CSV is read from ~/Downloads and never copied into the repo,
  - nothing is persisted - there is no state file, the CSV is re-read each
    run, which costs milliseconds,
  - the only output is the report section, and `boards/latest-report.md` is
    gitignored, which matters now that the repo is going public.
Nothing in this module writes a name anywhere that git can see.
"""

import csv
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# Roles shown per company in the report section.
PER_COMPANY = 2

# Where LinkedIn's export lands, in the order worth trying.
DEFAULT_PATHS = (
    "~/Downloads/Connections.csv",
    "~/Downloads/Basic_LinkedInDataExport/Connections.csv",
    "~/Downloads/linkedin/Connections.csv",
)

# Stripped before comparing two company names. A connection's employer is
# typed by a person ("Booking.com", "Booking"), while a board's name comes
# from an ATS slug ("Booking.com IT Services B.V."), so the two only ever
# match after both ends are reduced.
LEGAL_FORMS = (
    "b.v.", "bv", "n.v.", "nv", "s.l.", "sl", "s.a.", "sa", "s.l.u.", "slu",
    "gmbh", "ag", "ltd", "limited", "llc", "inc", "inc.", "corp", "corp.",
    "plc", "oy", "ab", "a/s", "aps", "sp. z o.o.", "sp z oo", "sas", "sarl",
    "srl", "spa", "pty", "holding", "holdings", "group", "international",
    "technologies", "technology", "solutions", "services", "labs",
)

# A connection whose employer is one of these tells us nothing about a
# company, so it must never match a board. "Freelance" at 40 contacts would
# otherwise light up every row.
NOT_A_COMPANY = {
    "", "freelance", "freelancer", "self employed", "selfemployed",
    "self-employed", "independent", "various", "none", "unemployed",
    "open to work", "student", "retired", "consultant", "contractor",
    "stealth", "stealth startup", "startup", "confidential", "private",
}


# Built once: each legal form as a regex that matches it with or without its
# dots and spaces, anchored on word edges. ORDER MATTERS - longest first, so
# "s.l.u." is consumed before "s.l." can take a bite out of it.
_FORM_RE = re.compile(
    r"(?<![a-z0-9])(?:" + "|".join(
        re.escape(f).replace(r"\.", r"\.?").replace(r"\ ", r"\s*")
        for f in sorted(LEGAL_FORMS, key=len, reverse=True)
    ) + r")(?![a-z0-9])", re.I)


def key(name):
    """A company name reduced to something comparable.

    Legal forms come off FIRST, while the dots are still there, then the
    punctuation, then the corporate filler. That order is the whole trick and
    getting it wrong is not a near miss - it is a silent total failure.

    The first version stripped punctuation first, so "Elastic, S.L." became
    "elastic s l" and "Qonto B.V." became "qonto b v", three tokens apiece,
    while the stop-list held the undotted "sl" and "bv". Neither matched its
    own board and the feature just reported fewer hits, with nothing to say
    it had gone wrong. Two of five test contacts were lost that way.
    """
    s = (name or "").lower().strip()
    s = _FORM_RE.sub(" ", s)
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    filler = {f.replace(".", "").replace(" ", "") for f in LEGAL_FORMS}
    words = [w for w in s.split() if w and w not in filler]
    # Keep at least one word: "Holding B.V." must not reduce to nothing and
    # then match every company at once.
    return " ".join(words) or re.sub(r"[^a-z0-9]+", "", (name or "").lower())


def _rows(text):
    """LinkedIn puts three lines of notes above the header. Find the header
    rather than skipping a fixed number of lines, because that preamble has
    changed before and a fixed skip fails silently with zero contacts.
    """
    lines = text.splitlines()
    start = 0
    for i, line in enumerate(lines[:12]):
        low = line.lower()
        if "first name" in low and "company" in low:
            start = i
            break
    return csv.DictReader(io.StringIO("\n".join(lines[start:])))


def load(path=None):
    """(contacts, note). Never raises: a missing export is the normal state."""
    tried = [path] if path else list(DEFAULT_PATHS)
    for p in tried:
        full = os.path.expanduser(p)
        if not os.path.exists(full):
            continue
        try:
            with open(full, encoding="utf-8-sig", errors="replace") as f:
                text = f.read()
        except OSError as e:
            return [], f"could not read {p}: {e}"
        out = []
        for row in _rows(text):
            company = (row.get("Company") or "").strip()
            if key(company) in NOT_A_COMPANY or not company:
                continue
            first = (row.get("First Name") or "").strip()
            last = (row.get("Last Name") or "").strip()
            out.append({
                "name": f"{first} {last}".strip() or "(unnamed)",
                "company": company,
                "company_key": key(company),
                "title": (row.get("Position") or "").strip(),
                "since": (row.get("Connected On") or "").strip(),
            })
        if not out:
            return [], (f"{p} has no usable rows - check it is the "
                        f"Connections export and not another file")
        return out, f"{len(out)} connection(s) from {p}"
    return [], ("no LinkedIn export found. Settings -> Data privacy -> Get a "
                "copy of your data -> Connections, then drop Connections.csv "
                "in ~/Downloads")


# WHY THE MATCH IS EXACT, AND WHAT THAT COSTS
# -------------------------------------------
# Two keys must be equal. No prefix match, no substring, no fuzz. So
# "Booking.com IT Services B.V." does NOT match a board called "Booking.com",
# and that miss is accepted on purpose.
#
# A prefix match is precisely how this repo's worst data bug happened: the
# register walk shortened "Booking Experts B.V." to `booking`, found
# careers.booking.com and recorded 32 of Booking.com's vacancies as Booking
# Experts'. GENERIC_SLUGS exists because of it.
#
# The asymmetry decides it. A miss costs one warm lead he can still find by
# hand. A false positive has him write to a company saying he knows someone
# there who does not work there - which is worse than saying nothing, and he
# would only find out in the reply.


def by_company(contacts):
    """{company_key: [contact, ...]}"""
    out = {}
    for c in contacts:
        out.setdefault(c["company_key"], []).append(c)
    return out


def warm(rows, contacts=None, path=None):
    """The rows at companies where he knows someone, best score first.

    `rows` are scored rows from current.json. A blocked row is dropped: a
    connection does not undo a company he ruled out.
    """
    if contacts is None:
        contacts, _ = load(path)
    index = by_company(contacts)
    if not index:
        return []
    out = []
    for r in rows:
        s = r.get("scored") or {}
        if s.get("blocked"):
            continue
        who = index.get(key(r.get("company")))
        if who:
            out.append({"row": r, "who": who})
    out.sort(key=lambda x: -((x["row"].get("scored") or {}).get("score") or 0))
    return out


def section(rows, contacts=None, path=None, limit=12):
    """The report section. Returns [] when there is no export to read."""
    contacts, note = (contacts, None) if contacts is not None else load(path)
    if not contacts:
        return ["## Where you know someone", "",
                f"_{note}_" if note else "", ""]
    hits = warm(rows, contacts=contacts)
    # Cap per company, as must_apply does. One connection at Elastic turned
    # five test contacts into 85 rows, which is one employer's whole board
    # wearing the shape of a warm pipeline. The point of this section is
    # breadth - how many DOORS are open - so two roles per company, and the
    # count below says the true total.
    per, capped = {}, []
    for h in hits:
        c = key(h["row"].get("company"))
        if per.get(c, 0) >= PER_COMPANY:
            continue
        per[c] = per.get(c, 0) + 1
        capped.append(h)
    lines = ["## Where you know someone", ""]
    if not hits:
        lines += [f"No open role at any of the {len({c['company_key'] for c in contacts})} "
                  f"companies your connections work at.", "",
                  "_That is a real answer, not a gap: it means the warm route "
                  "has nothing today._", ""]
        return lines
    lines += [f"**{len(per)} compan{'y' if len(per) == 1 else 'ies'}** with an "
              f"open role where you already know someone, {len(hits)} role(s) "
              f"in all. A referral is read by someone who was asked to look, "
              f"which is the one thing a cold application cannot buy. This is "
              f"that channel, listed.", ""]
    for h in capped[:limit]:
        r, who = h["row"], h["who"]
        s = r.get("scored") or {}
        lines.append(f"- **{r['company']}** - [{r.get('title')}]({r.get('url')})  ")
        lines.append(f"  {s.get('score', '?')}/6 · {r.get('matched') or '?'}  ")
        names = ", ".join(f"{c['name']}" + (f" ({c['title']})" if c['title'] else "")
                          for c in who[:3])
        more = f" and {len(who) - 3} more" if len(who) > 3 else ""
        lines.append(f"  you know: {names}{more}")
    if len(capped) > limit:
        lines.append(f"- _and {len(capped) - limit} more company/role(s)_")
    lines += ["", "_An introduction is yours to send. Nothing here contacts "
                  "anyone._", ""]
    return lines


def main(argv):
    contacts, note = load(argv[0] if argv else None)
    print(note)
    if not contacts:
        return 1
    index = by_company(contacts)
    print(f"{len(index)} distinct employer(s)")
    try:
        current = json.load(open(os.path.join(HERE, "state", "current.json")))
    except OSError:
        print("no state/current.json yet - run watch.py first")
        return 0
    rows = [r for rs in current.values() for r in rs]
    hits = warm(rows, contacts=contacts)
    print(f"{len(hits)} open role(s) where you know someone\n")
    for h in hits[:30]:
        r = h["row"]
        s = r.get("scored") or {}
        print(f"  {s.get('score','?')}/6  {r['company'][:22]:24} "
              f"{(r.get('title') or '')[:44]:46} "
              f"({len(h['who'])} contact(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
