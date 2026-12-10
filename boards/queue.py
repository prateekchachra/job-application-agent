#!/usr/bin/env python3
"""The drafting queue, and the application tracker.

Roles that watch.py found and that still need a tailored draft written to
`drafts/<company>-<role>.md`. The daily run has no one to approve anything, so
it queues what it finds and /job-hunt drains the queue in a session like this.

Since 2026-11-23 this file is also the ONLY record of what he has applied to:
Dossier is out, his call.

  python3 -I queue.py                    # what's pending
  python3 -I queue.py --all              # pending and done
  python3 -I queue.py --done <url>       # mark one drafted
  python3 -I queue.py --skip <url> --why "too junior"
  python3 -I queue.py --prune            # drop done/skipped entries

Marking progress (#2026-11-13, he asked for this to be easier):

  python3 -I queue.py --applied <url>    # he sent it
  python3 -I queue.py --stage <url> interview
  python3 -I queue.py --stage <url> next  # one step along the pipeline
  python3 -I queue.py --pipeline          # everything past 'applied', by stage

A URL is tedious to paste, so --applied, --stage and --done also take any
unambiguous fragment of the company or title: `--applied acme` works,
and an ambiguous one lists the candidates rather than guessing.

The stage names came from Dossier - applied (which Dossier called SENT),
screening, interview, offer, accepted, rejected, declined - but **Dossier is
out as of 2026-11-23, his call**, so this file is now the only tracker. The
"Dossier: SENT" line each command prints is vestigial; ignore it.
"""
import argparse, json, os, sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))

sys.path.insert(0, HERE)
import configs
QUEUE = os.path.join(HERE, "state", "to-draft.json")
BOARDS = configs.path("boards.json")

_PLACES = None


_MATCH = None


def _match():
    """boards.json's whole "match" block, cached."""
    global _MATCH
    if _MATCH is None:
        try:
            _MATCH = (json.load(open(BOARDS)).get("match") or {})
        except Exception:
            _MATCH = {}
    return _MATCH


def use_match(block):
    """Pin the match block, for a test or a caller holding its own config.

    Same seam as score.use_places, and for the same reason: `_match()` caches
    whatever boards.json is on the machine, so a test asserting that a queue
    row reads "Barcelona" was really asserting what one person's config said.
    Pass None to go back to reading the file.
    """
    global _MATCH
    _MATCH = block


def places():
    """The ranked places from boards.json, so a label names the right city."""
    return _match().get("places") or {}


def where(entry):
    """Where this role is, in words.

    This used to be a flat tier->label map that read "city" as Amsterdam. Once
    Barcelona was added (2026-11-12) that printed "Amsterdam" over Stripe's
    Barcelona role, so the label has to come from the entry's own place.
    """
    tier = entry.get("tier")
    spec = places().get(entry.get("place") or "nl") or {}
    # Name the city we actually matched. Spain holds both Barcelona and Madrid
    # since 2026-11-15, so the place's label alone would read
    # "Barcelona/Madrid" over a role that is plainly in one of them.
    label = (spec.get("label") or "?").split("/")[0]
    text = (entry.get("matched") or "").lower()
    labels = (_match() or {}).get("city_labels") or {}
    for city in spec.get("cities") or []:
        if city and city in text:
            # Alternate spellings display as one city: Warszawa is Warsaw.
            label = labels.get(city) or city.capitalize()
            break
    if tier == "city":
        return label
    if tier == "hq":
        return f"{label} (HQ)"
    if tier == "country":
        return spec.get("region_label") or "?"
    if tier == "eu_option":
        return "EU-remote"
    return "?"


def load():
    try:
        with open(QUEUE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def save(q):
    os.makedirs(os.path.dirname(QUEUE), exist_ok=True)
    tmp = QUEUE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(q, f, indent=2)
    os.replace(tmp, QUEUE)


# The pipeline, in order. The names came from Dossier, which is out since
# 2026-11-23. "drafted" and "skipped" sit outside it: a draft isn't progress.
PIPELINE = ["applied", "screening", "interview", "offer", "accepted"]
CLOSED = ["rejected", "declined"]
STAGES = PIPELINE + CLOSED
# What Dossier's set_application_status wants for each.
DOSSIER_STATUS = {"applied": "SENT", "screening": "SCREENING",
                  "interview": "INTERVIEW", "offer": "OFFER",
                  "accepted": "ACCEPTED", "rejected": "REJECTED",
                  "declined": "DECLINED", "drafted": "DRAFT"}


def find(q, needle):
    """One entry by url, or by any unambiguous fragment of company or title.

    Pasting a 90-character Ashby URL to mark a role applied is the kind of
    friction that stops it being done at all, so a fragment is enough.
    Returns (entry, None) or (None, message).
    """
    exact = next((x for x in q if x.get("url") == needle), None)
    if exact:
        return exact, None
    low = needle.lower().strip()
    if not low:
        return None, "give a url or a fragment of the company or title"
    hits = [x for x in q
            if low in (x.get("company") or "").lower()
            or low in (x.get("title") or "").lower()
            or low in (x.get("url") or "").lower()]
    if not hits:
        return None, f"nothing in the queue matches {needle!r}"
    if len(hits) > 1:
        lines = [f"{needle!r} matches {len(hits)} entries - be more specific:"]
        lines += [f"  {x.get('company')} - {x.get('title')}" for x in hits[:12]]
        if len(hits) > 12:
            lines.append(f"  ... and {len(hits) - 12} more")
        return None, "\n".join(lines)
    return hits[0], None


def advance(current):
    """The next stage along, or None at the end."""
    if current not in PIPELINE:
        return PIPELINE[0]
    i = PIPELINE.index(current)
    return PIPELINE[i + 1] if i + 1 < len(PIPELINE) else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--done", metavar="URL")
    ap.add_argument("--skip", metavar="URL")
    ap.add_argument("--reopen", metavar="WHAT",
                    help="put a role back on the must-apply list: clears its "
                         "status and its offered_on stamp. Takes a url or an "
                         "unambiguous fragment, and --all for every "
                         "assumed_applied entry at once")
    ap.add_argument("--why", default="")
    ap.add_argument("--prune", action="store_true")
    ap.add_argument("--applied", metavar="URL",
                    help="shorthand for --stage <url> applied")
    ap.add_argument("--stage", nargs=2, metavar=("URL", "STAGE"),
                    help=f"one of: {', '.join(STAGES)}, or 'next'")
    ap.add_argument("--pipeline", action="store_true",
                    help="everything past 'applied', grouped by stage")
    ap.add_argument("--add", metavar="URL",
                    help="a role you found yourself, so it can be tracked. The "
                         "watcher only queues what it can see, and the roles "
                         "found by hand are often the best ones - they could "
                         "not be marked applied at all without this.")
    ap.add_argument("--company", default="")
    ap.add_argument("--title", default="")
    ap.add_argument("--city", action="store_true",
                    help="with --add: the role is in the city itself, not "
                         "merely the country")
    ap.add_argument("--place", default="nl", help="with --add: nl or es")
    a = ap.parse_args()

    q = load()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    if a.add:
        if not a.company or not a.title:
            print("--add needs --company and --title", file=sys.stderr)
            return 1
        if any(x.get("url") == a.add for x in q):
            print(f"already in the queue: {a.add}", file=sys.stderr)
            return 1
        q.append({
            "company": a.company, "provider": "by-hand", "title": a.title,
            "matched": a.company, "tier": "city" if a.city else "country",
            "place": a.place, "remote": False, "url": a.add,
            "first_seen": today, "queued_on": today, "status": "pending",
            "source": "found by hand",
            "note": "added by hand - the watcher never saw this one",
        })
        save(q)
        print(f"added: {a.company} - {a.title}")
        print(f"  {where(q[-1])} | {a.add}")
        print(f"  now: queue.py --applied {a.company.split()[0].lower()}")
        return 0

    if a.applied or a.stage:
        needle, want = (a.applied, "applied") if a.applied else a.stage
        hit, problem = find(q, needle)
        if problem:
            print(problem, file=sys.stderr)
            return 1
        if want == "next":
            want = advance(hit.get("stage"))
            if want is None:
                print(f"already at the end: {hit.get('stage')}", file=sys.stderr)
                return 1
        if want not in STAGES:
            print(f"unknown stage {want!r}; one of: {', '.join(STAGES)}",
                  file=sys.stderr)
            return 1
        was = hit.get("stage") or hit.get("status")
        hit["stage"] = want
        hit["stage_on"] = today
        history = hit.setdefault("stage_history", [])
        history.append({"stage": want, "on": today})
        # A role he has acted on is off the drafting queue either way.
        if hit.get("status") == "pending":
            hit["status"] = "drafted"
            hit["resolved_on"] = today
        if a.why:
            hit["why"] = a.why
        save(q)
        print(f"{hit['company']} - {hit['title']}")
        print(f"  {was} -> {want}")
        # Dossier is out since 2026-11-23; nothing to mirror a stage into.
        return 0

    if a.pipeline:
        live = [x for x in q if x.get("stage")]
        if not live:
            print("nothing marked applied yet. "
                  "`queue.py --applied <company>` starts one off.")
            return 0
        for stage in STAGES:
            at = [x for x in live if x.get("stage") == stage]
            if not at:
                continue
            print(f"\n{stage.upper()} ({len(at)})")
            for x in at:
                print(f"  {x.get('company')} - {x.get('title')}")
                print(f"    since {x.get('stage_on', '?')} | {where(x)} "
                      f"| {x.get('url')}")
        print(f"\n{len(live)} in the pipeline.")
        return 0

    if a.done or a.skip:
        url, status = (a.done, "drafted") if a.done else (a.skip, "skipped")
        hit = next((x for x in q if x.get("url") == url), None)
        if not hit:
            print(f"not in the queue: {url}", file=sys.stderr)
            return 1
        hit["status"] = status
        hit["resolved_on"] = today
        if a.why:
            hit["why"] = a.why
        save(q)
        print(f"{status}: {hit['company']} - {hit['title']}")
        return 0

    if a.reopen:
        # The undo for `assumed_applied`, which is the one status in this file
        # written on an INFERENCE rather than on something he said: a tailored
        # resume for the company exists in ~/Downloads, and on 2026-12-10 he
        # said he had applied to "99% of them". 47 entries were marked that
        # way in one pass, so getting one back has to be one command, not a
        # hand edit of the JSON.
        #
        # It clears `offered_on` as well as the status. Leaving the stamp
        # would put the entry back to `pending` and still keep it off every
        # future list, which is the silent half-fix this file keeps meeting.
        if a.reopen == "--all" or a.all:
            hits = [x for x in q if x.get("status") == "assumed_applied"]
            if not hits:
                print("nothing is marked assumed_applied", file=sys.stderr)
                return 1
        else:
            hit, err = find(q, a.reopen)
            if err:
                print(err, file=sys.stderr)
                return 1
            hits = [hit]
        for hit in hits:
            hit["status"] = "pending"
            hit.pop("offered_on", None)
            hit.pop("resolved_on", None)
            hit.pop("why", None)
        save(q)
        for hit in hits[:12]:
            print(f"reopened: {hit['company']} - {hit['title']}")
        if len(hits) > 12:
            print(f"... and {len(hits) - 12} more")
        return 0

    if a.prune:
        # Anything with a stage is his pipeline record and is NEVER pruned.
        # Until 2026-11-16 this dropped every non-pending entry, which would
        # have deleted three applied roles, an interview and a rejection -
        # the whole of --pipeline - as "tidying up".
        before = len(q)
        kept = [x for x in q if x.get("status") == "pending" or x.get("stage")]
        dropped = before - len(kept)
        save(kept)
        staged = sum(1 for x in kept if x.get("stage"))
        print(f"pruned {dropped} resolved entr{'y' if dropped == 1 else 'ies'}; "
              f"{sum(1 for x in kept if x.get('status') == 'pending')} still "
              f"pending, {staged} kept for the pipeline")
        return 0

    rows = q if a.all else [x for x in q if x.get("status") == "pending"]
    if not rows:
        print("nothing pending." if not a.all else "the queue is empty.")
        return 0
    for x in rows:
        print(f"[{x.get('status')}] {x.get('company')} - {x.get('title')}")
        print(f"    {where(x)} | queued {x.get('queued_on')} | {x.get('url')}")
    print(f"\n{len(rows)} shown.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
