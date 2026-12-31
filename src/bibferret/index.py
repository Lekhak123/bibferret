"""Builds the search index (one SQLite file) from the DBLP dump."""

import collections
import html
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
import urllib.request
import zlib
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing, contextmanager
from hashlib import file_digest, md5
from pathlib import Path
from urllib.parse import quote

from .text import fold, key64

URL = "https://dblp.org/xml/dblp.xml.gz"
SCHEMA = 1
TYPES = "article|inproceedings|proceedings|book|incollection|phdthesis|mastersthesis"
FIELDS = ("author", "editor", "title", "booktitle", "journal", "volume", "number", "pages", "year", "publisher", "school", "series", "ee", "crossref")
START = re.compile(rb"<(?:" + TYPES.encode() + rb')\s[^>]*?key="')
RECORD = re.compile(r"<(" + TYPES + r")\s([^>]*)>(.*?)</\1>", re.S)
FIELD = re.compile(r"<(" + "|".join(FIELDS) + r")(?:\s[^>]*)?>(.*?)</\1>", re.S)
KEY, PUBTYPE = re.compile(r'key="([^"]*)"'), re.compile(r'publtype="([^"]*)"')
SPELL_MIN_COUNT, SPELL_MIN_LENGTH = 5, 5


def default_path():
    """$BIBFERRET_DB, or the data folder of the user."""
    if os.environ.get("BIBFERRET_DB"):
        return Path(os.environ["BIBFERRET_DB"])
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "bibferret" / "dblp.sqlite"


def parse(block):
    """All records of one piece of the dump as rows for the index."""
    rows = []
    for m in RECORD.finditer(block.decode("latin-1")):
        d = collections.defaultdict(list)
        for f in FIELD.finditer(m[3]):
            value = " ".join(html.unescape(re.sub(r"<[^>]+>", "", f[2])).split())
            if value:
                d[f[1]].append(value)
        if not d["title"]:
            continue
        title = d["title"][0]
        if title.endswith(".") and not title.endswith(".."):
            title = title[:-1]
        people = [re.sub(r" \d{4}$", "", p) for p in d["author"] or d["editor"]]  # DBLP numbers equal names
        rest = {k: d[k][0] for k in FIELDS[3:] if d.get(k)}
        if len(d["ee"]) > 1:
            rest["ee"] = next((u for u in d["ee"] if "doi.org/" in u), d["ee"][0])
        if d["editor"] and not d["author"]:
            rest["editors"] = 1
        folded, pubtype = fold(title), PUBTYPE.search(m[2])
        rows.append((key64(folded), html.unescape(KEY.search(m[2])[1]), m[1], pubtype[1] if pubtype else "", title, "|".join(people), json.dumps(rest, ensure_ascii=False), folded, fold(" ".join(people))))
    return rows


def blocks(dump, size=8 << 20):
    """Unpacks the dump and cuts it between two records."""
    unzip, buf = zlib.decompressobj(31), b""
    with open(dump, "rb") as f:
        while chunk := f.read(size // 4):
            buf += unzip.decompress(chunk)
            if len(buf) < size:
                continue
            cut = max((m.start() for m in START.finditer(buf)), default=0)
            if cut:
                yield buf[:cut]
                buf = buf[cut:]
    if not unzip.eof or b"</dblp>" not in buf[-1000:]:
        raise ValueError("The dump is not complete. Download it again.")
    yield buf


def checksum(path):
    with open(path, "rb") as f:
        return file_digest(f, "md5").hexdigest()


def deletes(word):
    """The word and every form with one letter less (symmetric delete spelling correction)."""
    return {word} | {word[:i] + word[i + 1 :] for i in range(len(word))}


def build(dump, target=None, workers=4, min_records=1_000_000, log=print):
    """Writes the index next to its target first, so an old index stays until the new one is complete."""
    start, target = time.time(), Path(target or default_path())
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=Path(dump).resolve().parent) as tmp:
        new = Path(tmp) / "new.sqlite"
        c = sqlite3.connect(new)
        c.executescript("""
            pragma page_size=8192; pragma journal_mode=off; pragma synchronous=off; pragma cache_size=-1000000;
            create table rec(id integer primary key, h integer, key text, type text, pub text, title text, people text, rest text);
            create virtual table ft using fts5(title, people, content='', detail=column);
            create table spell(d text, word text, n integer);
            create table info(k text primary key, v text);""")
        n, waiting = 0, collections.deque()

        def store(rows):
            nonlocal n
            c.executemany("insert into rec values(?,?,?,?,?,?,?,?)", ((n + i, *r[:7]) for i, r in enumerate(rows, 1)))
            c.executemany("insert into ft(rowid,title,people) values(?,?,?)", ((n + i, r[7], r[8]) for i, r in enumerate(rows, 1)))
            if (n + len(rows)) // 1_000_000 > n // 1_000_000:
                log(f"  {n + len(rows):,} records, {time.time() - start:.0f} s")
            n += len(rows)

        with ProcessPoolExecutor(workers) as pool:
            for block in blocks(dump):
                waiting.append(pool.submit(parse, block))
                if len(waiting) > 3 * workers:
                    store(waiting.popleft().result())
            while waiting:
                store(waiting.popleft().result())
        if n < min_records:
            raise ValueError(f"Only {n:,} records found, so the format of the dump may have changed. The old index is kept.")
        log("  writing the lookup tables")
        c.executescript("""create index rec_h on rec(h); create index rec_key on rec(key);
                           insert into ft(ft) values('optimize'); create virtual table vocab using fts5vocab(ft, row);""")
        words = c.execute("select term, doc from vocab where doc>=? and length(term) between ? and 24", (SPELL_MIN_COUNT, SPELL_MIN_LENGTH)).fetchall()
        c.executemany("insert into spell values(?,?,?)", ((d, w, k) for w, k in words if not w.isdigit() for d in deletes(w)))
        c.executescript("create index spell_d on spell(d, word, n);")
        day = time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(dump)))
        c.executemany("insert into info values(?,?)", [("records", str(n)), ("dump", day), ("md5", checksum(dump)), ("schema", str(SCHEMA))])
        c.commit()
        c.close()
        part = target.with_name(target.name + ".part")
        with open(new, "rb") as src, open(part, "wb") as dst:
            while data := src.read(16 << 20):
                dst.write(data)
        os.replace(part, target)
    log(f"{n:,} records, {target.stat().st_size / 1e9:.1f} GB, {time.time() - start:.0f} s: {target}")
    return n


def update(target=None, workers=4, force=False, log=print):
    """Downloads the newest dump, checks it and builds the index again. Does nothing if DBLP has no newer dump."""
    target = Path(target or default_path())
    target.parent.mkdir(parents=True, exist_ok=True)
    with one_at_a_time(target.with_name("update.lock")):
        want = fetch(URL + ".md5").read().split()[0].decode()
        if not force and dump_md5(target) == want:
            log("The index is up to date.")
            return 0
        with tempfile.TemporaryDirectory(prefix="bibferret") as tmp:
            dump, digest = Path(tmp) / "dblp.xml.gz", md5()
            with fetch(URL) as r, open(dump, "wb") as f:
                log(f"downloading {int(r.headers.get('Content-Length', 0)) / 1e9:.1f} GB from dblp.org")
                while data := r.read(1 << 20):
                    f.write(data)
                    digest.update(data)
            if digest.hexdigest() != want:
                raise ValueError("The checksum of the download is wrong. Try again.")
            return build(dump, target, workers, log=log)


def fetch(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "bibferret"}), timeout=60)


def dump_md5(target):
    """Checksum of the dump behind an index, None without a usable index."""
    try:
        with closing(sqlite3.connect(f"file:{quote(str(target))}?mode=ro&immutable=1", uri=True)) as c:
            info = dict(c.execute("select k, v from info"))
        return info.get("md5") if info.get("schema") == str(SCHEMA) else None
    except sqlite3.Error:
        return None


@contextmanager
def one_at_a_time(path):
    """Lock that the system releases when the process ends."""
    with open(path, "w") as f:
        try:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:  # Windows
            pass
        except BlockingIOError:
            raise ValueError("Another update is running.") from None
        yield
