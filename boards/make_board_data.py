#!/usr/bin/env python3
"""The data behind the board page, as JSON.

The board used to be hand-written HTML, which meant it was stale the morning
after. This writes the roles and the pipeline out of the queue, so the page
renders from data and only this file has to be republished each day.

  python3 -I make_board_data.py                    # to stdout
  python3 -I make_board_data.py -o /tmp/board-data.json
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import queue as q

HERE = os.path.dirname(os.path.abspath(__file__))
REPORT = os.path.join(HERE, "latest-report.md")
WALK = os.path.join(HERE, "state", "register-walk.json")


def report_meta():
    """The first line of the latest report that says what was checked when."""
    try:
        with open(REPORT) as f:
            head = f.read(2000)
    except OSError:
        return {"checked": None, "headline": None}
    m = re.search(r"^Checked (.+?)\. (.+)$", head, re.M)
    return {"checked": m.group(1) if m else None,
            "headline": m.group(2) if m else None}


def walk_meta():
    try:
        with open(WALK) as f:
            st = json.load(f)
    except (OSError, ValueError):
        return None
    checked = st.get("checked") or {}
    outcomes = {}
    for rec in checked.values():
        outcomes[rec.get("outcome")] = outcomes.get(rec.get("outcome"), 0) + 1
    return {"checked": len(checked), "outcomes": outcomes,
            "roles": sum(len(r.get("engineering") or []) for r in checked.values())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--out")
    a = ap.parse_args()

    entries = q.load()
    for e in entries:
        e["where"] = q.where(e)

    pipeline = [e for e in entries if e.get("stage")]
    pending = [e for e in entries if e.get("status") == "pending"
               and not e.get("stage")]
    skipped = [e for e in entries if e.get("status") == "skipped"
               and not e.get("stage")]

    def key(e):
        return (-(e.get("score") or 0), 0 if e.get("must_apply") else 1,
                (e.get("company") or "").lower())

    data = {
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "report": report_meta(),
        "walk": walk_meta(),
        "stages": q.PIPELINE + q.CLOSED,
        "pipeline": sorted(pipeline, key=lambda e: (
            q.STAGES.index(e["stage"]) if e["stage"] in q.STAGES else 99,
            (e.get("company") or "").lower())),
        "pending": sorted(pending, key=key),
        "skipped": skipped,
        "counts": {"pipeline": len(pipeline), "pending": len(pending),
                   "skipped": len(skipped)},
    }
    out = json.dumps(data, indent=1, ensure_ascii=False)
    if a.out:
        with open(a.out, "w") as f:
            f.write(out)
        print(f"{a.out}: {len(pending)} pending, {len(pipeline)} in the pipeline")
    else:
        print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
