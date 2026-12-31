import gzip
from pathlib import Path

import pytest

import bibferret
from bibferret import Dblp
from bibferret.bib import read_bib
from bibferret.cli import main
from bibferret.files import check
from bibferret.index import build
from bibferret.text import fold, protect, tex, untex

DUMP = """<?xml version="1.0" encoding="ISO-8859-1"?>
<!DOCTYPE dblp SYSTEM "dblp.dtd">
<dblp>
<proceedings mdate="2020-01-01" key="conf/nips/2017"><editor>Isabelle Guyon</editor><title>Advances in Neural Information Processing Systems 30, Long Beach, CA, USA.</title><year>2017</year></proceedings>
<inproceedings mdate="2020-01-01" key="conf/nips/VaswaniS17"><author>Ashish Vaswani</author><author>Noam Shazeer</author><title>Attention is All you Need.</title><pages>5998-6008</pages><year>2017</year><booktitle>NIPS</booktitle><ee>https://example.org/a_b</ee><crossref>conf/nips/2017</crossref></inproceedings>
<article mdate="2020-01-01" key="journals/corr/VaswaniS17" publtype="informal"><author>Ashish Vaswani</author><author>Noam Shazeer</author><title>Attention Is All You Need.</title><year>2017</year><volume>abs/1706.03762</volume><journal>CoRR</journal></article>
<article mdate="2020-01-01" key="journals/corr/abs-1" publtype="informal"><author>J&ouml;rg M&uuml;ller 0002</author><title>H<sub>2</sub>O &amp; LLaMA for bioacoustics.</title><year>2024</year><volume>abs/2401.00001</volume><journal>CoRR</journal></article>
<article mdate="2020-01-01" key="journals/x/1"><author>Ann One</author><title>Introduction.</title><year>2001</year><journal>J. X</journal></article>
<article mdate="2020-01-01" key="journals/y/1"><author>Bob Two</author><title>Introduction.</title><year>2002</year><journal>J. Y</journal><ee>https://doi.org/10.1/abc</ee></article>
</dblp>
"""


@pytest.fixture(scope="session")
def path(tmp_path_factory):
    folder = tmp_path_factory.mktemp("db")
    with gzip.open(folder / "d.xml.gz", "wt", encoding="latin-1") as f:
        f.write(DUMP)
    assert build(folder / "d.xml.gz", folder / "t.sqlite", workers=1, min_records=1) == 6
    return folder / "t.sqlite"


@pytest.fixture
def db(path):
    return Dblp(path)


def test_published_version_wins(db):
    m = db.lookup("Attention is all you need")
    assert m.status == "found" and m.best.key == "conf/nips/VaswaniS17"
    b = db.bibtex(m.best, "vaswani")
    assert b.startswith("@inproceedings{vaswani,") and "Processing Systems 30" in b
    assert "5998--6008" in b and "https://example.org/a_b" in b


def test_wrong_author_is_never_accepted(db):
    assert db.lookup("Attention is all you need", ["Jane Doe"]).status == "check"


def test_same_title_of_different_papers_is_not_guessed(db):
    assert db.lookup("Introduction").status == "check"
    assert db.lookup("Introduction", [["Two", " Bob"][0]]).best.key == "journals/y/1"


def test_preprint_accents_and_markup(db):
    m = db.lookup("H2O & LLaMA for Bio-acoustics", ["Müller"])
    assert m.status == "arxiv"
    b = db.bibtex(m.best)
    assert b.isascii() and r"J{\"o}rg M{\"u}ller" in b and "0002" not in b
    assert "arXiv:2401.00001" in b and r"{H2O} \& {LLaMA}" in b


def test_missing(db):
    assert db.lookup("A paper that nobody wrote").status == "missing"
    assert db.search("zzzzqqq") == [] and db.search("") == [] and db.search('"* OR (') == []


def test_search_by_author_and_year(db):
    assert db.search("vaswani attention 2017")[0].key == "conf/nips/VaswaniS17"
    assert all(not h.preprint for h in db.search("attention need", published=True))


def test_incomplete_dump_keeps_the_old_index(path, tmp_path):
    bad = tmp_path / "bad.xml.gz"
    bad.write_bytes(gzip.compress(DUMP.encode())[:-200])
    before = path.read_bytes()
    with pytest.raises(ValueError):
        build(bad, path, workers=1, min_records=1)
    assert path.read_bytes() == before


def test_bib_reader():
    e = read_bib('@string{x = "y"}\n@article{a, title = {A {B} "q", c}, author="M{\\"u}ller, J. and others", year=2020}\n@misc{b,title={T}}')
    assert [x["key"] for x in e] == ["a", "b"] and e[0]["title"] == 'A {B} "q", c' and e[0]["year"] == "2020"


def test_check_keeps_keys_and_braces(db):
    text = "@article{v17, title={{Attention} is all you need}, author={Vaswani, Ashish and others}, journal={arXiv preprint}, year={2017}}\n@misc{no, title={Unknown thing}, author={X Y}}"
    bib, report, count = check(db, text, True)
    assert "@inproceedings{v17," in bib and "{Attention} is all" in bib
    assert count["upgrade"] == 1 and count["missing"] == 1 and "no: Unknown thing" in report


def test_published_entry_is_not_replaced_by_a_preprint(db):
    text = '@article{h, title={H2O and LLaMA for bioacoustics}, author={M{\\"u}ller, J.}, journal={Real Journal}, year={2025}}'.replace("and LL", "\\\\& LL")
    bib, _, count = check(db, text, True)
    assert count["keep"] == 1 and bib == ""


def test_typos_and_word_order(db):
    for q in ("atention is al you need", "need attention vaswani", "vaswni 2017 attention"):
        assert db.search(q)[0].title.lower() == "attention is all you need", q


def test_search_brings_the_published_twin(db, monkeypatch):
    preprint = next(h for h in db.exact("Attention is all you need") if h.preprint)
    monkeypatch.setattr(db, "_candidates", lambda *_: [preprint.id])
    assert [h.preprint for h in db.search("attention need vaswani")] == [False, True]


def test_update_does_nothing_without_a_new_dump(path, monkeypatch):
    import io

    from bibferret import index

    monkeypatch.setattr(index, "fetch", lambda url: io.BytesIO(index.dump_md5(path).encode() + b"  dblp.xml.gz"))
    assert index.update(path) == 0
    with index.one_at_a_time(path.with_name("update.lock")), pytest.raises(ValueError):
        index.update(path)


def test_text():
    assert fold("Łódź—naïve") == "lodz naive"
    assert untex(r"Merri{\"e}nboer {\o}re") == "Merriënboer øre".replace("ë", "e")
    assert tex("é_ç") == r"{\'e}\_{\c{c}}" and protect("BERT and Bing") == "{BERT} and Bing"


def test_cli(path, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("BIBFERRET_DB", str(path))
    assert main(["get", "Attention is all you need"]) == 0 and "@inproceedings" in capsys.readouterr().out
    f = tmp_path / "t.txt"
    f.write_text("Attention is all you need\nNot there\n")
    assert main(["check", str(f), "-o", str(tmp_path)]) == 0 and (tmp_path / "t.found.bib").read_text().count("@") == 1
    monkeypatch.setenv("BIBFERRET_DB", str(tmp_path / "none.sqlite"))
    assert main(["search", "x"]) == 1


def test_web_page(path, monkeypatch):
    testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setenv("BIBFERRET_DB", str(path))
    app = testing.AppTest.from_file(str(Path(bibferret.__file__).with_name("app.py"))).run(timeout=30)
    assert not app.exception
    app.text_input[0].set_value("vaswani attention").run(timeout=30)
    assert not app.exception and "Attention is All you Need" in app.markdown[0].value
