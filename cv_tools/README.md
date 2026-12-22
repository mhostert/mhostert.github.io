# CV tools

**One command for everything:** `./update_all.sh` (repo root). It merges Overleaf edits, imports talks from
the Google Sheet, regenerates publications from INSPIRE, updates the CV and `files/academic_CV.pdf`, shows
the changes, and asks before committing and pushing. Options: `--no-pubs`, `--no-talks`, `--yes`.

`cv/` holds the LaTeX CV. It is a `git subtree` of
[mhostert/MH_CV](https://github.com/mhostert/MH_CV), the repository linked to the Overleaf project.

## Update citations, metrics, and talks

```sh
python cv_tools/update_cv.py --dry-run   # preview the diff
python cv_tools/update_cv.py             # write cv/*.tex
```

- Citation counts come from INSPIRE-HEP, matched by the arXiv number in each entry. Every entry needs one.
- Metrics count INSPIRE "citeable" records, with and without the 10-author cut (see `config.yml`).
- Names of U. of Iowa students and postdocs listed in `config.yml` are wrapped in `\iowa{...}` (underlined, defined in `cv/box_preamble.tex`).
- The talks table is rebuilt from `_talks/` (generated from the Google Sheet by `markdown_generator/talk_generator.py`). Labels, venue wording, skips, and CV-only talks go in `config.yml`.
- The script lists papers with 10 authors or fewer that are on INSPIRE but not in the CV. It never adds papers itself.
- `--pdf` also rebuilds `files/academic_CV.pdf` (needs `latexmk` and XeLaTeX). `--talks-only` skips INSPIRE.

## Talks

Talks start in the Google Sheet. `cd markdown_generator && python talk_generator.py` rewrites `_talks/` and then runs
`update_cv.py --talks-only --pdf`, so the website, `cv/talks.tex`, and the PDF stay in step.

## Sync with Overleaf

The GitHub Action `.github/workflows/cv.yml` runs on every push to `master` that touches `cv/`, `_talks/`, or `cv_tools/`, weekly, and on demand. It merges Overleaf edits from MH_CV, runs the updater, rebuilds `files/academic_CV.pdf` when `cv/` changed since the PDF was last committed, commits, and pushes `cv/` back to MH_CV. On the Linux runner the PDF uses TeX Gyre Termes (a Times clone) instead of Times New Roman.

One-time setup: create a fine-grained GitHub token with *Contents: read and write* on `mhostert/MH_CV`, and store it as the repository secret `CV_REPO_TOKEN` of this repo.

Overleaf does not pull from GitHub automatically. In Overleaf, use *Menu → GitHub → Pull GitHub changes into Overleaf* after the Action runs, and *Push Overleaf changes to GitHub* after editing there.

By hand: `cv_tools/sync_overleaf.sh pull`, `... push`, or no argument for both.
