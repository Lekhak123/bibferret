"""Search in the index: exact title, then candidates by rare words (idf) that are ranked again by fuzzy matching."""

import json
import math
import re
import sqlite3
import threading
from dataclasses import dataclass, field
from urllib.parse import quote

from rapidfuzz import fuzz
from rapidfuzz.distance import OSA

from .index import SCHEMA, SPELL_MIN_LENGTH, default_path, deletes
from .text import fold, key64, protect, tex

RARE, BUDGET, CANDIDATES = 200, 300_000, 400
GROUP = re.compile(r"\b(Team|Group|Consortium|Collaboration)\b")


@dataclass
class Hit:
    """One DBLP record."""

    id: int
    key: str
    type: str
    pub: str
    title: str
    people: list
    rest: dict
    score: float = 1.0

    @property
    def year(self):
        return int(self.rest.get("year", 0))

    @property
    def preprint(self):
        return self.rest.get("journal") == "CoRR" or self.pub in ("informal", "withdrawn")

    @property
    def url(self):
        return "https://dblp.org/rec/" + self.key


@dataclass
class Match:
    """Result of a lookup. status: found, arxiv (only a preprint), check (not certain) or missing."""

    status: str
    best: Hit = None
    others: list = field(default_factory=list)


def surnames(people):
    return {fold(p).split()[-1] for p in people if fold(p)}


class Dblp:
    def __init__(self, path=None):
        self.path, self._local = path or default_path(), threading.local()
        try:
            self.info = dict(self.c.execute("select k, v from info"))
        except sqlite3.OperationalError:
            raise FileNotFoundError(f"No index at {self.path}. Run: bibferret update") from None
        if self.info.get("schema") != str(SCHEMA):
            raise ValueError("The index was made by another version. Run: bibferret update")
        self.n = int(self.info["records"])

    @property
    def c(self):
        """One connection per thread. An index that is replaced stays readable until it is closed."""
        if not hasattr(self._local, "c"):
            self._local.c = sqlite3.connect(f"file:{quote(str(self.path))}?mode=ro&immutable=1", uri=True)
        return self._local.c

    # ---------- records ----------
    def _hits(self, where, args):
        sql = "select id, key, type, pub, title, people, rest from rec where " + where
        return [Hit(i, k, t, p, title, [x for x in people.split("|") if x], json.loads(rest)) for i, k, t, p, title, people, rest in self.c.execute(sql, args)]

    def exact(self, title):
        """Records with this title. Case, accents, punctuation, hyphens and spaces do not matter."""
        want = fold(title).replace(" ", "")
        return [h for h in self._hits("h=?", (key64(want),)) if fold(h.title).replace(" ", "") == want] if want else []

    def count(self, word):
        row = self.c.execute("select doc from vocab where term=?", (word,)).fetchone()
        return row[0] if row else 0

    def correct(self, word):
        """The most frequent known word that differs by one edit, or None."""
        if len(word) < SPELL_MIN_LENGTH or word.isdigit():
            return None
        forms = list(deletes(word))
        rows = self.c.execute(f"select distinct word, n from spell where d in ({','.join('?' * len(forms))})", forms)
        near = [(n, w) for w, n in rows if OSA.distance(w, word, score_cutoff=1) <= 1]
        return max(near)[1] if near else None

    # ---------- free search ----------
    def search(self, query, limit=10, year=None, published=False):
        """Words of the title, authors and the year in any order. Typos are allowed."""
        words = list(dict.fromkeys(fold(query).split()))[:60]
        forms, years = {}, {int(w) for w in words if re.fullmatch(r"(19|20)\d\d", w)}
        for w in words:  # known forms of every word: as typed, and corrected if it is rare
            forms[w] = {w: n} if (n := self.count(w)) else {}
            if n < RARE and (better := self.correct(w)) and better != w and (m := self.count(better)) > 3 * n:
                forms[w][better] = m
        hits = {h.id: h for h in self.exact(query)}
        ids = [i for i in self._candidates(words, forms, years) if i not in hits]
        for k in range(0, len(ids), 500):
            part = ids[k : k + 500]
            hits.update((h.id, h) for h in self._hits(f"id in ({','.join('?' * len(part))})", part))
        idf = {w: self._idf(max(f.values(), default=0)) for w, f in forms.items()}
        for h in hits.values():
            h.score = self._score(forms, years, idf, h)
        for h in sorted(hits.values(), key=lambda h: -h.score)[:limit]:  # other versions of the best papers
            for twin in self.exact(h.title):
                if twin.id not in hits:
                    twin.score = self._score(forms, years, idf, twin)
                    hits[twin.id] = twin
        out = [h for h in hits.values() if (not year or h.year == year) and not (published and h.preprint)]
        return sorted(out, key=lambda h: (-round(h.score, 3), h.preprint, h.type == "proceedings", -h.year))[:limit]

    def _idf(self, n):
        return math.log(1 + self.n / (1 + n))

    def _candidates(self, words, forms, years):
        """Records with the largest sum of word rarities (idf). Very common words are left out, they only cost time."""
        known = [(f, n) for w in words for f, n in forms[w].items() if not (w.isdigit() and int(w) in years)]
        known = known or [(f, n) for w in words for f, n in forms[w].items()]
        chosen, total = [], 0
        for f, n in sorted(set(known), key=lambda x: x[1]):
            if len(chosen) > 1 and total + n > BUDGET:
                break
            chosen.append((f, n))
            total += n
        if not chosen:
            return []
        each = " union all ".join("select * from (select rowid r, ? w from ft where ft match ?)" for _ in chosen)
        args = [x for f, n in chosen for x in (self._idf(n), f'"{f}"')]
        return [i for i, _ in self.c.execute(f"select r, sum(w) s from ({each}) group by r order by s desc limit ?", (*args, CANDIDATES))]

    @staticmethod
    def _score(forms, years, idf, h):
        """How much of the query the record explains, and how much of the title the query explains (0 to 1)."""
        title, names = fold(h.title).split(), set(fold(" ".join(h.people)).split())
        known, got, total, rest = names | set(title), 0.0, 0.0, []
        for w, spellings in forms.items():
            weight, is_year = idf[w], w.isdigit() and int(w) in years
            if w in known:
                part = 1.0
            elif is_year:
                weight, part = 4.0, 1.0 if h.year == int(w) else 0.3 if abs(h.year - int(w)) == 1 else 0.0
            elif known & spellings.keys():
                part = 0.95
            else:
                part = max((fuzz.ratio(w, k) for k in known if abs(len(k) - len(w)) < 3), default=0) / 100 if len(w) > 3 else 0
                part = part if part >= 0.75 else 0.0
            got, total = got + weight * part, total + weight
            if not is_year and not names & {w, *spellings}:
                rest.append(w)
        a, b = " ".join(rest), " ".join(title)
        whole = max(fuzz.ratio(a, b), 0.95 * fuzz.token_sort_ratio(a, b)) / 100 if rest else 0.5
        return 0.65 * got / total + 0.35 * whole

    # ---------- one certain paper ----------
    def lookup(self, title, people=(), year=None, cited_preprint=True):
        """The BibTeX of a known paper. Prefers the published version and never guesses: see Match."""
        names = surnames(people)
        fits = lambda h: not names or bool(names & surnames(h.people))
        distance = lambda h: abs(h.year - year) if year and not cited_preprint else h.year
        order = lambda h: (h.preprint, h.type == "proceedings", distance(h), h.key.startswith("journals/"))
        same = sorted(self.exact(title), key=order)
        ok = [h for h in same if fits(h)]
        if not names and len({fold(h.people[0]) if h.people else "" for h in ok}) > 1:
            return Match("check", ok[0], ok[1:])  # one title, different papers
        if ok and not ok[0].preprint:
            return Match("found", ok[0], ok[1:])
        want, near = fold(title), []
        for h in self.search(title, limit=30):
            if h not in ok and fits(h) and fuzz.ratio(want, fold(h.title)) >= (80 if names else 90):
                near.append(h)
        near.sort(key=lambda h: h.preprint)
        if ok:  # the published version may have a new title
            return Match("check", near[0], ok) if names and near and not near[0].preprint else Match("arxiv", ok[0], ok[1:])
        near = same + [h for h in near if h not in same]
        return Match("check", near[0], near[1:]) if near else Match("missing")

    # ---------- output ----------
    def venue(self, h):
        """Full name of the venue and the publisher."""
        d = h.rest
        if h.type in ("inproceedings", "incollection") and d.get("crossref"):
            book = self._hits("key=?", (d["crossref"],))
            if book:
                return book[0].title, book[0].rest.get("publisher")
        return d.get("booktitle") or d.get("journal") or d.get("school") or d.get("publisher") or "", d.get("publisher")

    def bibtex(self, h, key=None, title=None):
        """BibTeX entry in plain ASCII. title: LaTeX title to use instead of DBLP's, for example with braces set by hand."""
        d, f = h.rest, {}
        people = ["{" + tex(p) + "}" if GROUP.search(p) else tex(p) for p in h.people]
        f["editor" if d.get("editors") else "author"] = " and\n               ".join(people)
        f["title"] = title or protect(h.title)
        venue, publisher = self.venue(h)
        arxiv = re.fullmatch(r"abs/(.+)", d.get("volume", "")) if d.get("journal") == "CoRR" else None
        doi = re.search(r"doi\.org/(.+)", d.get("ee", ""))
        if arxiv:
            f["journal"] = "arXiv preprint arXiv:" + arxiv[1]
        else:
            if h.type == "article":
                f["journal"] = tex(venue)
            elif h.type in ("inproceedings", "incollection"):
                f["booktitle"] = tex(venue)
            for k in ("volume", "number", "series", "school"):
                f[k] = tex(d.get(k, ""))
            f["pages"] = re.sub(r"(?<=\w)-(?=\w)", "--", d.get("pages", ""))
            f["publisher"] = tex(publisher or "")
            f["doi" if doi else "url"] = doi[1] if doi else d.get("ee", "")
        f["year"] = d.get("year", "")
        body = ",\n".join(f"  {k:<9} = {{{v}}}" for k, v in f.items() if v)
        return f"@{h.type}{{{key or 'DBLP:' + h.key},\n{body}\n}}\n"
