# bibferret

Clean BibTeX for computer science papers, from a local copy of [DBLP](https://dblp.org).

Reviewers notice arXiv citations of papers that were published at NeurIPS, ICML, ICLR, ACL or CVPR. bibferret checks your whole `.bib` before a submission, finds the published versions and keeps your citation keys.

- **Checks a `.bib` in seconds** and shows which preprints have been published.
- **Forgives typos**: `atention is all yuo need vaswani` finds the right paper.
- **Does not guess**: a match needs the same title and a shared author. Everything else is listed for you to check.
- **Offline**: your bibliography never leaves your computer.

## Install

Python 3.11 or newer:

```bash
pip install "bibferret[web] @ git+https://github.com/Lekhak123/bibferret"
bibferret update
```

`update` downloads DBLP (1.1 GB) and builds a 4.4 GB index in a few minutes. Run it again whenever you want the newest papers.

## Use

```bash
bibferret check references.bib                    # look up every entry
bibferret search diffusion ho 2020 --published    # words of the title, authors, year
bibferret get "Attention is all you need"         # print the BibTeX
bibferret web                                     # the same in the browser
```

`check` never changes your file. It writes the entries it is sure about to `references.found.bib`, and a report:

| Group | What to do |
|---|---|
| UPGRADE | you cite the preprint, DBLP has the published version |
| FOUND | DBLP has the entry |
| ONLY A PREPRINT | DBLP knows no published version |
| KEEP YOURS | you cite the published version, DBLP has only the preprint |
| CHECK BY HAND | the title or the authors differ |
| NOT IN DBLP | get it elsewhere, for example from the publisher |

DBLP covers computer science, so papers of other fields are often missing. It can also be wrong, so read the entries before you submit.

## More

- **Run it for your lab**, with automatic updates and an optional login: [deploy/README.md](deploy/README.md)
- **Use it from Python**: `from bibferret import Dblp; db = Dblp(); print(db.bibtex(db.search("vaswani attention")[0]))`
- **Develop**: `pip install -e ".[dev]"`, then `pytest` and `ruff check .`

MIT license. The data comes from [DBLP](https://dblp.org) under [CC0](https://creativecommons.org/publicdomain/zero/1.0/).
