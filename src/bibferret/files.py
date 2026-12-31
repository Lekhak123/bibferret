"""Looks up every entry of a .bib file or every line of a text file."""

import re
from collections import defaultdict

from .bib import bib_people, is_preprint, read_bib
from .text import untex

GROUPS = (
    ("missing", "NOT IN DBLP: get these elsewhere"),
    ("check", "CHECK BY HAND: similar title or other authors, not in the new .bib"),
    ("upgrade", "UPGRADE: cited as a preprint, published according to DBLP"),
    ("keep", "KEEP YOURS: DBLP has only the preprint of this published paper, not in the new .bib"),
    ("arxiv", "ONLY A PREPRINT in DBLP"),
    ("found", "FOUND"),
)


def check(db, text, is_bib, only=None, preprints=False):
    """-> BibTeX of all certain entries, report as text, number of entries per group. Citation keys stay the same."""
    entries = read_bib(text) if is_bib else [{"key": None, "title": line.strip()} for line in text.splitlines()]
    entries = [e for e in entries if e.get("title")]
    if only:
        entries = [e for e in entries if e["key"] in only]
    if preprints:
        entries = [e for e in entries if is_preprint(e)]
    found, report = [], defaultdict(list)
    for e in entries:
        title, year, pre = untex(e["title"]), re.search(r"\d{4}", e.get("year", "")), is_preprint(e)
        m = db.lookup(title, bib_people(e), int(year[0]) if year else None, pre or not is_bib)
        group = "upgrade" if m.status == "found" and pre else "keep" if m.status == "arxiv" and is_bib and not pre else m.status
        lines = [f"{e['key']}: {title}" if e["key"] else title]
        if m.best:
            if m.status == "check":
                lines.append(f"    maybe: {m.best.title}")
            lines.append("    " + describe(db, m.best))
            if m.status == "found":
                lines += ["    also: " + describe(db, h) for h in m.others[:2] if not h.preprint]
        if group in ("found", "upgrade", "arxiv"):
            found.append(db.bibtex(m.best, e["key"], e["title"] if is_bib and "{" in e["title"] else None))
        report[group].append("\n".join(lines))
    lines = [f"DBLP of {db.info['dump']}, {len(entries)} titles"]
    for group, name in GROUPS:
        if report[group]:
            lines += ["", f"== {name} ({len(report[group])})", *report[group]]
    return "\n".join(found), "\n".join(lines) + "\n", {g: len(report[g]) for g, _ in GROUPS}


def describe(db, h):
    return f"{db.venue(h)[0][:90]} ({h.year}), {h.people[0] if h.people else '?'}, {h.url}"
