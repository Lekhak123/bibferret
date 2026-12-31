"""Folding titles for comparison and writing LaTeX."""

import hashlib
import re
import unicodedata

SPECIAL = {"ß": "ss", "ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ı": "i", "ð": "d", "þ": "th"}
TEX_LETTERS = {"ß": r"{\ss}", "ø": r"{\o}", "Ø": r"{\O}", "æ": r"{\ae}", "Æ": r"{\AE}", "œ": r"{\oe}", "Œ": r"{\OE}", "ł": r"{\l}", "Ł": r"{\L}", "đ": r"{\dj}", "Đ": r"{\DJ}", "ı": r"{\i}"}
TEX_SYMBOLS = {"–": "--", "—": "---", "’": "'", "‘": "`", "“": "``", "”": "''", "\u00a0": " ", "&": r"\&", "%": r"\%", "#": r"\#", "_": r"\_", "$": r"\$"}
ACCENT = {"\u0300": "`", "\u0301": "'", "\u0302": "^", "\u0303": "~", "\u0308": '"', "\u0304": "=", "\u0307": ".", "\u030a": "r", "\u030b": "H", "\u030c": "v", "\u0306": "u", "\u0327": "c", "\u0328": "k", "\u0323": "d"}


def fold(s):
    """ASCII, lower case, single spaces."""
    if not s.isascii():
        s = "".join(SPECIAL.get(c, c) for c in s)
        s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+", s.lower().replace("_", " ")))


def key64(folded):
    """Index key of a title: letters and digits only, so hyphens and spaces do not matter."""
    return int.from_bytes(hashlib.blake2b(folded.replace(" ", "").encode(), digest_size=8).digest(), "big", signed=True)


def untex(s):
    """Plain text of a LaTeX string."""
    for a, b in ((r"\ss", "ß"), (r"\o", "ø"), (r"\O", "Ø"), (r"\ae", "æ"), (r"\AE", "Æ"), (r"\l", "ł"), (r"\L", "Ł"), (r"\i", "i"), (r"\j", "j")):
        s = re.sub(re.escape(a) + r"(?![A-Za-z])", lambda _, b=b: b, s)
    s = re.sub(r'\\(?:[`\'^"~=.]|[rHvuckd](?![A-Za-z]))\s*\{?\s*([A-Za-z])\}?', r"\1", s)
    s = re.sub(r"\\([&%#_$])", r"\1", s)
    s = re.sub(r"\\[A-Za-z]+\*?", " ", s)
    return " ".join(re.sub(r"[{}$\\]", "", s.replace("~", " ")).split())


def tex(s):
    """LaTeX in plain ASCII, as far as the letters allow."""
    out = []
    for c in s:
        parts = unicodedata.normalize("NFD", c)
        if len(parts) == 2 and parts[1] in ACCENT and parts[0].isascii():
            letter, accent = parts[0], ACCENT[parts[1]]
            if letter in "ij" and accent not in "ckd":  # accents above replace the dot
                letter = "\\" + letter
            out.append("{\\" + accent + (f"{{{letter}}}" if accent.isalpha() else letter) + "}")
        else:
            out.append(TEX_LETTERS.get(c) or TEX_SYMBOLS.get(c, c))
    return "".join(out)


def protect(title):
    """Braces around words whose capitals a bibliography style would lose (LLaMA, BERT, 3D)."""
    f = lambda w: "{" + tex(w) + "}" if re.search(r"[A-Z]", w[1:]) or re.fullmatch(r"\d+[A-Z]", w) else tex(w)
    return "".join(f(p) if re.match(r"\w", p) else tex(p) for p in re.findall(r"\w+|\W+", title))
