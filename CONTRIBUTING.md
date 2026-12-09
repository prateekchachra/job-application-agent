# Contributing

## Before adding a source

**Read its `robots.txt` first and record the check with a date.** `pages.py`
skips any source that does not carry one, and that is not a formality - it is
the only thing standing between this and a scraper.

A pull request adding a source should say, in the entry itself:

- what the `robots.txt` says, including whether it names AI agents or a
  `Content-Signal`;
- which route is permitted (sitemap? a listing API? neither?);
- what the host actually returns to a scripted client, which is a separate
  fact from what it permits.

Three things that are **not** acceptable, whatever they would unlock:

- sending a user-agent naming a crawler or a browser this is not;
- calling an endpoint the site's `robots.txt` disallows, including one its own
  front end calls;
- reaching a forbidden vendor through an employer's custom domain.

`test_watch.py` asserts the forbidden hosts stay unwired and that the
user-agent stays plain. Those assertions are load-bearing. Don't "fix" them.

## Before changing the scoring

Run the suite: `python3 -I boards/test_watch.py`. It is 470 offline checks and
needs no network.

It asserts against `boards/boards.example.json`, never against your own
config - [see why](ENGINEERING-NOTES.md#15-tests-coupled-to-a-live-config-are-not-tests).
If an assertion encodes a preference rather than a mechanism, rewrite it to
assert the mechanism rather than deleting it, and say in a comment what
changed and why. Several already carry that history.

Two habits worth keeping:

- **Guard against a vacuous pass.** More than one check here held with the
  feature switched off entirely, because a different gate was doing the work.
  If a test compares two rows, assert first that they differ in the way the
  test is about.
- **Cover every spelling.** Removing three spellings of a phrase from a
  keyword list once left a fourth behind, and a real posting used exactly
  that one.

## Keyword lists

`off_stack`, `too_junior`, `management` and the rest score **titles**. They
are not a judgement about whether anybody is qualified: a posting listing a
language among nine must-haves is a different thing from a role in that
language, and a keyword list cannot tell them apart. That judgement belongs at
drafting time, with the posting body in front of you.

## The hard rules

Never submit, never email, never contact a person, never solve a CAPTCHA,
never answer a declaration question, and never put a fact in an application
that is not in the CV. A change that makes any of those easier is out of
scope, however well it works.
