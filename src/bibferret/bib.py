"""Reading .bib files."""

import re

from .text import untex


def read_bib(text):
    """Entries of a .bib file as dictionaries with type, key and lower case field names."""
    out = []
    for m in re.finditer(r"@(\w+)\s*[{(]\s*([^,\s{}]+)\s*,", text):
        if m[1].lower() in ("string", "comment", "preamble"):
            continue
        i, f = m.end(), {"type": m[1].lower(), "key": m[2]}
        while k := re.compile(r"[\s,]*([\w-]+)\s*=\s*").match(text, i):
            i = k.end()
            a = i
            depth = 0
            quote = text[i : i + 1] == '"'
            if quote:
                i += 1
            while i < len(text):
                ch = text[i]
                if ch == "\\":
                    i += 2
                    continue
                if quote and ch == '"' and not depth:
                    i += 1
                    break
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    if not depth:
                        break
                    depth -= 1
                    if not depth and not quote and text[a] == "{":
                        i += 1
                        break
                elif ch == "," and not depth and not quote:
                    break
                i += 1
            v = text[a:i].strip()
            f[k[1].lower()] = " ".join((v[1:-1] if v[:1] in '{"' else v).split())
        out.append(f)
    return out


def bib_people(e):
    """Family names of the authors."""
    names = [untex(n) for n in re.split(r"\s+and\s+", e.get("author", "")) if untex(n) not in ("", "others")]
    return [n.split(",")[0] for n in names]


def is_preprint(e):
    """The entry cites a preprint."""
    return bool(re.search(r"arxiv|corr\b|biorxiv|preprint", " ".join(e.get(k, "") for k in ("journal", "booktitle", "eprinttype", "archiveprefix", "howpublished", "note")), re.I))
