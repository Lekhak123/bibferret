"""Search page. Start it with: bibferret web"""

import os

import streamlit as st

from bibferret.files import check
from bibferret.index import default_path
from bibferret.search import Dblp

st.set_page_config(page_title="bibferret", page_icon="📚")


@st.cache_resource(max_entries=1, show_spinner=False)
def database(version):
    return Dblp()


def version():
    """Changes when an update has put a new index in place."""
    try:
        s = default_path().stat()
        return s.st_mtime_ns, s.st_ino
    except FileNotFoundError:
        return None


st.title("bibferret")
try:
    db = database(version())
except (FileNotFoundError, ValueError) as e:
    st.error(str(e))
    st.stop()
st.caption(f"{db.n:,} records, DBLP of {db.info['dump']}, searched on this computer")
if os.environ.get("BIBFERRET_LOGIN", "").lower() in ("1", "true", "yes"):
    st.sidebar.link_button("Log out", "logout")
one, many = st.tabs(["Search", "Check a .bib file"])

with one:
    query = st.text_input("Title, authors, year", placeholder="attention is all you need vaswani 2017")
    left, right = st.columns(2)
    year = left.number_input("Only this year", 1900, 2100, None, format="%d")
    published = right.checkbox("Leave out preprints")
    if query.strip():
        hits = db.search(query, 15, year, published)
        if not hits:
            st.info("Nothing found.")
        for h in hits:
            st.markdown(f"**[{h.title.replace('[', '(').replace(']', ')')}]({h.url})**")
            st.caption(f"{', '.join(h.people[:8])}{' et al.' if len(h.people) > 8 else ''} · {db.venue(h)[0]} · {h.year}")
            with st.expander("BibTeX"):
                st.code(db.bibtex(h), language="bibtex")

with many:
    file = st.file_uploader("A .bib file, or a text file with one title per line", type=["bib", "txt"])
    preprints = st.checkbox("Only entries that are cited as preprints")
    if file:
        bib, report, count = check(db, file.getvalue().decode(errors="replace"), file.name.endswith(".bib"), preprints=preprints)
        for column, (name, n) in zip(st.columns(len(count)), count.items(), strict=True):
            column.metric(name, n)
        st.download_button("Download the entries found", bib, file.name.rsplit(".", 1)[0] + ".found.bib")
        st.code(report, language=None)
