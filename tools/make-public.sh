#!/bin/sh
# Build the publishable repository: the tracked files, and one commit.
#
#     tools/make-public.sh [target-dir]
#
# WHY THIS EXISTS, AND WHY IT IS NOT A HISTORY REWRITE.
#
# This working repo once tracked a real CV, real applications, real rejections
# and a phone number. Those files are untracked now and gitignored, but
# untracking does not remove anything from the commits that already hold it -
# so publishing THIS repository would publish all of it, no matter how clean
# the current tree looks.
#
# Rewriting the history instead (filter-repo, filter-branch) is possible and
# is the wrong tool here: it would have to be exactly right the first time,
# every old commit is a chance to miss a file, and nothing about the early
# history is worth the risk. The engine is the deliverable, not its changelog.
#
# So: a fresh repository, one initial commit, built from `git ls-files` - which
# since the split IS the public manifest. Re-run it whenever the engine moves;
# it refuses to touch an existing directory.
#
# It commits but never adds a remote and never pushes. That is yours.
set -eu

SRC=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
DEST=${1:-"$(dirname "$SRC")/job-agent-public"}

cd "$SRC"

if [ ! -d .git ]; then
  echo "error: $SRC is not a git repository" >&2
  exit 1
fi

if [ -e "$DEST" ]; then
  echo "error: $DEST already exists. Remove it, or pass another path." >&2
  exit 1
fi

# Anything uncommitted would be copied in its working-tree state while the
# commit message claims otherwise, so insist on a clean tree.
if [ -n "$(git status --porcelain)" ]; then
  echo "error: working tree is not clean. Commit or stash first:" >&2
  git status --short >&2
  exit 1
fi

echo "Source : $SRC"
echo "Target : $DEST"
echo

mkdir -p "$DEST"

# `git ls-files` and nothing else. Not `cp -r`, which would bring the ignored
# files along, and not `git archive` either - this reads as what it is.
count=0
git ls-files -z | while IFS= read -r -d '' f; do
  mkdir -p "$DEST/$(dirname "$f")"
  cp "$f" "$DEST/$f"
done
count=$(git ls-files | wc -l | tr -d ' ')
echo "Copied $count tracked file(s)."

# A last look for the things that must never leave. Cheap, and the one check
# that would actually matter if a gitignore rule were ever loosened by
# accident. Add to it rather than trusting it to be complete.
#
# It skips THIS script, LICENSE and .git. The first because a scanner that
# matches its own pattern list reports itself every run, and a check that
# always fires is a check nobody reads; the second because a copyright line is
# a name on purpose.
echo
echo "Scanning for personal data ..."
bad=0
for pat in \
  '[0-9]\{9,\}' \
  '[A-Za-z0-9._%+-]\+@[A-Za-z0-9.-]\+\.[A-Za-z]\{2,\}' \
  'rejected him' 'rejected me'
do
  hits=$(grep -rIl "$pat" "$DEST" 2>/dev/null \
         | grep -v '/LICENSE$' | grep -v '/\.git/' \
         | grep -v '/tools/make-public\.sh$' || true)
  if [ -n "$hits" ]; then
    echo "  ? pattern '$pat' matched:" >&2
    echo "$hits" | sed 's|^|      |' >&2
    bad=1
  fi
done
if [ "$bad" -eq 0 ]; then
  echo "  none of the patterns matched."
else
  echo
  echo "  Read those before publishing. Nothing is blocked - this is a" >&2
  echo "  prompt to look. Known-benign as of the split: job-posting ids in" >&2
  echo "  test fixtures and in a URL example, ada@example.com in the example" >&2
  echo "  fact inventory, and jobs@company.com in two docstrings. Anything" >&2
  echo "  else is worth opening." >&2
fi

cd "$DEST"
git init -q

# The commit AUTHOR is the one piece of personal data that gets into a public
# repo through metadata rather than through a file, so no amount of scanning
# the tree above would have caught it. Your real address would be permanent
# and public in the history of the first commit.
#
# GitHub hands out a noreply address for exactly this: Settings -> Emails,
# `<id>+<username>@users.noreply.github.com`. Set PUBLIC_EMAIL (and optionally
# PUBLIC_NAME) and the export uses it; leave it unset and this says which
# address it is about to bake in, so the choice is at least made knowingly.
if [ -n "${PUBLIC_EMAIL:-}" ]; then
  git config user.email "$PUBLIC_EMAIL"
  git config user.name "${PUBLIC_NAME:-$(git -C "$SRC" config user.name)}"
  echo "author:     ${PUBLIC_NAME:-$(git -C "$SRC" config user.name)} <$PUBLIC_EMAIL>"
else
  echo "author:     $(git -C "$SRC" config user.email) - set PUBLIC_EMAIL to a" >&2
  echo "            noreply address if you would rather not publish that." >&2
fi

git add -A
git commit -q -m "A job search that runs itself, and stops short of submit

Plain Python, no dependencies, and a set of rules for the model that drives
it. Reads 66 company boards across three ATS providers, several aggregators
through their sitemaps, and a register of recognised visa sponsors; scores
each posting out of 6; and ends every morning with a must-apply list drawn
from everything currently open.

It drafts and it fills forms. It never submits, never emails and never
contacts anyone, and every source is gated on its own robots.txt read before
the first request.

ENGINEERING-NOTES.md is the part worth reading: 17 sections of rules with the
evidence attached, most of them learned by getting it wrong and measuring
afterwards."

echo
echo "Done. $DEST is a git repository with one commit."
echo
echo "Next, yours to do:"
echo "  cd \"$DEST\""
echo "  python3 -I boards/test_watch.py      # 470 checks, no network"
echo "  git log --stat                       # read what you are about to publish"
echo "  gh repo create <name> --public --source=. --push"
