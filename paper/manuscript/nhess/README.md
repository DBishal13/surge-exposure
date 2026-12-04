# NHESS submission version

`manuscript.tex` is the version to submit to *Natural Hazards and Earth System Sciences*.
It supersedes `../manuscript.md`, adding SI units, journal figures, extra citations
(SLOSH, Shin et al. 2022, FEMA's 2023 Ian claims analysis, data sources) and the
sections Copernicus requires.

## Build

The Copernicus LaTeX package is not committed (download it from
https://publications.copernicus.org/for_authors/manuscript_preparation.html, or use
the NHESS Overleaf template). Put `copernicus.cls`, `copernicus.cfg` and
`copernicus.bst` in this folder, then:

```bash
python scripts/plot_journal_figures.py   # from the repo root; writes ../figures/
cd paper/manuscript/nhess
ln -sfn ../figures figures
latexmk -pdf manuscript.tex
```

Needs TeX Live with `latex-extra`, `fonts-extra`, `plain-generic` and `lang-other` (vntex).

## Before submitting

- [ ] Confirm affiliation and email (title block); add ORCID in the submission system
- [ ] Check the AI-use statement in the Acknowledgements against what you actually did
- [ ] Confirm the competing-interests statement
- [ ] Tag a release, archive it on Zenodo, and add the DOI to `references.bib` (`SurgeExposure`) and the Code and data availability section
- [ ] Final read-through
