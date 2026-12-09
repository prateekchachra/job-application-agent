#!/usr/bin/env python3
"""Build a tailored one-page resume PDF from facts.json plus a role file.

    python3 -I apply/resume/render.py apply/resume/roles/_example.json

Why it exists: tailoring a resume by hand per application produces dozens of
near-identical PDFs and no way to tell which claim came from where. This takes
the opposite approach - one fixed inventory of facts, and a small per-role file
that may only choose among them.

The point is not the PDF, it is the GUARD. A role file picks bullets by id out
of facts.json; an id that is not there is an error, not a silent omission. Any
number in the finished page that is not in facts.json's allowed_numbers is
reported. That makes "only facts from the CV" a check rather than a hope.

It prints to PDF with the Chrome that is already installed - no reportlab, no
pip install, nothing to set up.
"""
import html as _html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHROMES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
]


# Where a finished PDF lands. Overridable per role with an "out" key, and
# overridable for a whole machine with RESUME_OUT - a scratchpad path hardcoded
# into a role file is a path that evaporates, which is how three template files
# came to point at a directory that no longer existed.
OUT_DIR = os.environ.get("RESUME_OUT") or os.path.join(HERE, "out")


def facts_path():
    """The real fact inventory, else the committed example.

    A clone has no facts.json - it is one person's CV and is gitignored - so it
    renders the example instead and the layout can be seen before anybody
    types their own history in.
    """
    real = os.path.join(HERE, "facts.json")
    return real if os.path.exists(real) else os.path.join(HERE, "facts.example.json")


def slug(name):
    """"Ada Lovelace" -> "Ada_Lovelace", for the output filename."""
    return re.sub(r"[^A-Za-z0-9]+", "_", (name or "resume").strip()).strip("_")


def chrome():
    for c in CHROMES:
        if os.path.exists(c):
            return c
    found = shutil.which("chromium") or shutil.which("google-chrome")
    if found:
        return found
    sys.exit("No Chrome/Chromium found. Install one, or add its path to CHROMES.")


def esc(s):
    return _html.escape(s, quote=False)


def bullets(facts, ids, where):
    out = []
    for i in ids:
        if i not in facts["bullets"]:
            sys.exit(f"{where}: no bullet called {i!r} in "
                     f"{os.path.basename(facts_path())}. "
                     f"Add the fact there first - it is the inventory, and nothing "
                     f"goes on a resume that is not in it.")
        out.append(facts["bullets"][i])
    return out


def render_html(facts, role):
    ident = facts["identity"]
    tpl = open(os.path.join(HERE, "template.html")).read()

    links = " &nbsp;|&nbsp; ".join(
        f'<a href="{l["url"]}">{esc(l["label"])}</a>' for l in ident["links"])

    parts = ["<h2>SUMMARY</h2>", f'<p class="summary">{esc(role["summary"])}</p>']

    parts.append("<h2>EXPERIENCE</h2>")
    for entry in role["experience"]:
        key = entry["employer"]
        emp = facts["employers"].get(key)
        if not emp:
            sys.exit(f"no employer {key!r} in {os.path.basename(facts_path())}")
        title = entry.get("title", emp["title"])
        allowed = facts.get("title_variants", {}).get(key, [emp["title"]])
        if title not in allowed:
            sys.exit(f"{key}: title {title!r} is not one of the fixed facts "
                     f"{allowed!r}. Titles do not flex.")
        who = title if not emp["org"] else f'{title} | {emp["org"]}, {emp["place"]}'
        if not emp["org"]:
            who = f'{title} | {emp["place"]}'
        rows = "".join(f"<li>{esc(b)}</li>"
                       for b in bullets(facts, entry["bullets"], key))
        parts.append(
            f'<div class="role"><div class="line">'
            f'<span class="who">{esc(who)}</span>'
            f'<span class="when">{esc(emp["dates"])}</span></div>'
            f'<ul>{rows}</ul></div>')

    for extra in role.get("sections", []):
        rows = "".join(f"<li>{esc(b)}</li>"
                       for b in bullets(facts, extra["bullets"], extra["heading"]))
        parts.append(f'<h2>{esc(extra["heading"].upper())}</h2><ul>{rows}</ul>')

    parts.append("<h2>SKILLS</h2><div class='skills'>")
    for line in role["skills"]:
        parts.append(f'<div><b>{esc(line["label"])}:</b> {esc(line["text"])}</div>')
    parts.append("</div>")

    parts.append("<h2>EDUCATION &amp; LANGUAGES</h2><div class='edu'>"
                 f'<div><b>Education:</b> {esc(ident["education"])}</div>'
                 f'<div><b>Languages:</b> {esc(ident["languages"])}</div></div>')

    size = role.get("font_pt", 9.6)
    return (tpl.replace("__NAME__", esc(ident["name"]))
               .replace("__HEADLINE__", esc(role["headline"]))
               .replace("__CONTACT__", esc(ident["contact"]))
               .replace("__LINKS__", links)
               .replace("__BODY__", "".join(parts))
               .replace("__FONTSIZE__", str(size))
               .replace("__SMALLpt__", str(round(size - 0.7, 1))))


def check_numbers(facts, text):
    allowed = set(facts["allowed_numbers"])
    odd = []
    # (?<![\w\u2013-]) so Auth0, S3 and "2016\u201318" are not read as claims.
    for tok in re.findall(r"(?<![\w\u2013-])\d[\d,.]*[a-zA-Z%]*", text):
        t = tok.rstrip(".,").replace(",", "")
        if t in allowed or t.rstrip("%") in allowed:
            continue
        odd.append(tok)
    return sorted(set(odd))


def page_count(pdf):
    raw = open(pdf, "rb").read()
    counts = [int(m.group(1)) for m in re.finditer(rb"/Count\s+(\d+)", raw)]
    return max(counts) if counts else len(re.findall(rb"/Type\s*/Page[^s]", raw))


def main(argv):
    if not argv:
        sys.exit(__doc__)
    facts = json.load(open(facts_path()))
    role = json.load(open(argv[0]))

    page = render_html(facts, role)
    # Only the visible body counts. Checking the whole file made the CSS
    # (9.4pt, 11mm, 1.30) look like unbacked claims, which is noise that
    # trains you to ignore the one warning that matters.
    body = page.split("<body>", 1)[-1]
    plain = re.sub(r"<[^>]+>", " ", body)
    odd = check_numbers(facts, plain)

    out = role.get("out") or os.path.join(
        OUT_DIR, f'{slug(facts["identity"]["name"])}_Resume_{role["company"]}.pdf')
    os.makedirs(os.path.dirname(out), exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "resume.html")
        open(src, "w").write(page)
        cmd = [chrome(), "--headless=new", "--disable-gpu", "--no-sandbox",
               f"--user-data-dir={os.path.join(tmp, 'profile')}",
               "--no-pdf-header-footer", f"--print-to-pdf={out}", "file://" + src]
        r = subprocess.run(cmd, capture_output=True, timeout=120)
        if not os.path.exists(out):
            sys.exit("Chrome produced no PDF:\n" + r.stderr.decode()[-2000:])

    pages = page_count(out)
    print(f"{out}")
    print(f"  {pages} page(s)" + ("" if pages == 1 else "  <-- MUST BE ONE PAGE: "
          "cut a bullet, or lower font_pt in the role file"))
    if odd:
        print("  numbers not in the fact inventory: " + ", ".join(odd))
        print("  (every one of those is either a typo or a claim the CV cannot back)")
    else:
        print("  every number on the page is in the fact inventory")
    return 0 if pages == 1 and not odd else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
