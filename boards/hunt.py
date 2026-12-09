#!/usr/bin/env python3
"""Find the companies nobody else is looking at.

The 27 boards in boards.json are the companies everyone already knows. The long
tail is elsewhere: companies with no public ATS board, or on a board nobody
thinks to check. jobthing.nl aggregates ~4,300 live Dutch postings including
exactly those, so a deep pass over it, filtered by the same rules watch.py uses
and cross-checked against the IND sponsor register, surfaces them.

This is a one-off research pass, not part of the daily run: it fetches far more
pages than a morning check should, and it never touches the daily cursor in
state/jobthing.json.

  python3 -I hunt.py --days 30              # a month of postings
  python3 -I hunt.py --days 60 --max 3000   # deeper
  python3 -I hunt.py --out long-tail.md     # where to write

Find-and-report only.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import configs
import jobthing
import score as scoring
import sponsors
import watch

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--max", type=int, default=2500)
    ap.add_argument("--minutes", type=int, default=20,
                    help="wall-clock budget; jobthing.nl slows down under a "
                         "long crawl, and waiting it out is rude")
    ap.add_argument("--out", default=os.path.join(HERE, "long-tail.md"))
    a = ap.parse_args()

    cfg = json.load(open(configs.path("boards.json")))
    rules, sc = cfg["match"], cfg.get("score", {})
    known = {(b.get("name") or b["slug"]).lower() for b in cfg["boards"]}
    register = sponsors.get()

    print(f"harvesting jobthing.nl, {a.days} days, up to {a.max} pages, "
          f"{a.minutes} min budget...", flush=True)
    jobs, notes = jobthing.harvest(since_days=a.days, max_pages=a.max,
                                  save=False, max_seconds=a.minutes * 60,
                                  progress=25)
    for n in notes:
        print(n, flush=True)

    board = {"slug": "jobthing", "hq_is_amsterdam": False}
    rows = []
    for job in jobs:
        if not watch.is_engineering(job, rules):
            continue
        matched, tier = watch.amsterdam_match(job, board, rules)
        if not matched:
            continue
        company = job.get("company") or "?"
        s = scoring.score(job.get("title"), tier, company=company,
                          register=register, sc=sc)
        rows.append({"company": company, "title": job.get("title"),
                     "url": job.get("url"), "matched": matched, "tier": tier,
                     "remote": job.get("remote"), "salary": job.get("salary"),
                     "posted": job.get("posted"), "known": company.lower() in known,
                     "scored": s})

    rows = scoring.rank(rows)
    new = [r for r in rows if not r["known"]]
    companies = {}
    for r in new:
        companies.setdefault(r["company"], []).append(r)

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# The long tail - companies not on the 27 boards",
        "",
        f"From jobthing.nl, {a.days} days of postings, read {today}. "
        f"{len(jobs)} live postings parsed, {len(rows)} matched the brief, "
        f"{len(new)} of those at companies not already watched, across "
        f"{len(companies)} companies.",
        "",
        "`sponsor` is the IND register of recognised sponsors: `yes` means the "
        "company itself can sponsor a visa. `NOT ON REGISTER` is not proof it "
        "can't - it may hire through a parent - but it is the first thing to "
        "check.",
        "",
    ]
    strong = [r for r in new if r["scored"]["score"] >= 5
              and not r["scored"]["blocked"]]
    if strong:
        lines += ["## Worth a look first", "",
                  "| Company | Role | Score | Sponsor | Where | Salary | Link |",
                  "| --- | --- | --- | --- | --- | --- | --- |"]
        for r in strong[:40]:
            s = r["scored"]
            lines.append(
                f"| {r['company']} | {r['title']} | {s['score']} "
                f"| {watch.SPONSOR_BADGE.get(s['sponsor'], '?')} "
                f"| {r['matched']}{', remote' if r['remote'] else ''} "
                f"| {r['salary'] or '-'} | {r['url']} |")
        lines.append("")

    lines += ["## Every new company found", ""]
    for company, rs in sorted(companies.items(),
                              key=lambda kv: -max(r["scored"]["score"]
                                                  for r in kv[1])):
        s = rs[0]["scored"]
        badge = watch.SPONSOR_BADGE.get(s["sponsor"], "?")
        lines.append(f"- **{company}** - sponsor: {badge}; "
                     f"{len(rs)} matching role(s), best {max(r['scored']['score'] for r in rs)}/6")
        for r in rs[:4]:
            lines.append(f"  - [{r['title']}]({r['url']}) "
                         f"- {r['scored']['score']}/6, {r['matched']}")
    lines += ["", "_Find-and-report only. Nothing has been applied to._"]

    with open(a.out, "w") as f:
        f.write("\n".join(lines) + "\n")
    print(f"\n{len(new)} role(s) at {len(companies)} new companies -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
