"""Where a config file lives, so a fresh clone runs without one.

Every module used to open `os.path.join(HERE, "boards.json")` directly, which
is fine on the machine that has a boards.json and a crash everywhere else.
There are twenty such call sites, so the fallback belongs in one place.

The rule: **the real file wins, and the committed example stands in when there
is no real one.** `boards.json` falls back to `boards.example.json`. So a clone
scores postings out of the box with a generic config, and the moment someone
writes their own `boards.json` it takes over, untracked, and nothing in the
code changes.

It returns the real path when NEITHER exists, deliberately, so the caller's own
`FileNotFoundError` names the file the person was looking for rather than an
example they have never heard of.

Nothing here imports from the package, so it is safe to import from any module.
It is called `configs`, not `cfg`, because `cfg` is a local variable and even a
function parameter in ten places here and the import would shadow them.
"""

import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def path(name, here=None):
    """The config to read for `name`: the real one, else the example."""
    here = here or HERE
    real = os.path.join(here, name)
    if os.path.exists(real):
        return real
    stem, ext = os.path.splitext(name)
    example = os.path.join(here, f"{stem}.example{ext}")
    if os.path.exists(example):
        return example
    return real


def is_example(name, here=None):
    """True when `name` is being served by its example - worth saying out loud."""
    return os.path.basename(path(name, here)) != name


def load(name, here=None):
    with open(path(name, here)) as f:
        return json.load(f)
