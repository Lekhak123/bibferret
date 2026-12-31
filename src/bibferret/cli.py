"""Command line."""

import argparse
import os
import sys
from pathlib import Path

from . import index
from .files import check
from .search import Dblp


def main(argv=None):
    p = argparse.ArgumentParser(prog="bibferret", description="Offline BibTeX search in a local copy of DBLP.")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("search", help="search by words of the title, authors and year")
    s.add_argument("query", nargs="+")
    s.add_argument("-n", type=int, default=10, help="number of results (default 10)")
    s.add_argument("--year", type=int)
    s.add_argument("--published", action="store_true", help="leave out preprints")
    s.add_argument("--bib", action="store_true", help="print BibTeX instead of a list")
    s = sub.add_parser("get", help="BibTeX of papers with a known title")
    s.add_argument("title", nargs="+", help="one title per argument, in quotes")
    s = sub.add_parser("check", help="look up every entry of a .bib, or every line of a text file")
    s.add_argument("file", type=Path)
    s.add_argument("--only", help="citation keys, separated by commas")
    s.add_argument("--preprints", action="store_true", help="only entries that are cited as preprints")
    s.add_argument("-o", "--out", type=Path, default=Path("."), help="folder of the results (default: here)")
    s = sub.add_parser("update", help="download the newest DBLP and build the index (about 1.1 GB)")
    s.add_argument("--dump", help="use this dblp.xml.gz instead of a download")
    s.add_argument("--workers", type=int, default=4)
    s.add_argument("--force", action="store_true", help="build again even if DBLP has nothing new")
    s = sub.add_parser("web", help="run the search page")
    s.add_argument("--host", default="127.0.0.1", help="address to listen on (default: only this computer)")
    s.add_argument("--port", type=int, default=8501)
    s.add_argument("--url", help="public address behind a reverse proxy, like https://bib.example.edu")
    s.add_argument("--login", action="store_true", help="ask for a user name and password of this server (PAM)")
    s.add_argument("--group", help="with --login: only members of this group")
    s.add_argument("--update-every", type=float, metavar="DAYS", help="keep the index up to date")
    a = p.parse_args(argv)
    try:
        return globals()["_" + a.command](a) or 0
    except (FileNotFoundError, ValueError, OSError) as e:
        print(f"bibferret: {e}", file=sys.stderr)
        return 1


def _search(a):
    db = Dblp()
    hits = db.search(" ".join(a.query), a.n, a.year, a.published)
    for h in hits:
        if a.bib:
            print(db.bibtex(h))
        else:
            who = ", ".join(h.people[:3]) + (" et al." if len(h.people) > 3 else "")
            print(f"{h.score:.2f}  {h.title}\n      {who}. {db.venue(h)[0][:90]}, {h.year}. {h.key}")
    return 0 if hits else 1


def _get(a):
    db, bad = Dblp(), 0
    for title in a.title:
        m = db.lookup(title)
        if m.status in ("found", "arxiv"):
            print(db.bibtex(m.best))
        else:
            bad = 1
            print(f"Not certain: {title}" if m.best else f"Not in DBLP: {title}", file=sys.stderr)
            for h in ([m.best] + m.others[:4]) if m.best else []:
                print(f"  maybe {h.title} ({h.people[0] if h.people else '?'}, {h.year}) {h.key}", file=sys.stderr)
    return bad


def _check(a):
    only = {k.strip() for k in a.only.split(",")} if a.only else None
    bib, report, _ = check(Dblp(), a.file.read_text(errors="replace"), a.file.suffix == ".bib", only, a.preprints)
    a.out.mkdir(parents=True, exist_ok=True)
    new = a.out / f"{a.file.stem}.found.bib"
    new.write_text(bib)
    (a.out / f"{a.file.stem}.report.txt").write_text(report)
    print(report + f"\n{new}\n{a.out / (a.file.stem + '.report.txt')}")


def _update(a):
    if a.dump:
        index.build(a.dump, workers=a.workers)
    else:
        index.update(workers=a.workers, force=a.force)


def _web(a):
    if a.group and not a.login:
        raise ValueError("--group needs --login")
    for name, value in (("URL", a.url), ("LOGIN", "1" if a.login else None), ("GROUP", a.group), ("UPDATE_DAYS", a.update_every)):
        if value:
            os.environ["BIBFERRET_" + name] = str(value)
    try:
        import uvicorn

        from .server import app
    except ImportError as e:
        raise ValueError(f"The search page needs more packages: install bibferret with [web], see the README ({e})") from None
    print(f"bibferret: http://{a.host}:{a.port}")
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning")  # trusts X-Forwarded-* only from 127.0.0.1
