#!/usr/bin/env bash
# Update the website and the CV in one go.
#
#   ./update_all.sh                 # everything, then ask before commit + push
#   ./update_all.sh --no-pubs       # skip publications (slow: arXiv downloads)
#   ./update_all.sh --no-talks      # skip the Google Sheet talk import
#   ./update_all.sh --yes           # commit and push without asking
#
# Steps
#   1. Merge any Overleaf edits from MH_CV into cv/.
#   2. Talks: Google Sheet -> _talks/          (markdown_generator/talk_generator.py)
#   3. Publications: INSPIRE -> _publications/ (update_pubs.py)
#   4. CV: citations, metrics, Iowa names, talks table, academic_CV.pdf (cv_tools/update_cv.py)
#   5. Commit the generated files and push. The GitHub Action then syncs cv/ to Overleaf.
#
# New papers are not added to the CV's thrust boxes automatically: add an
# \rdpaper{...} entry with its arXiv number to cv/pubs.tex (step 4 lists candidates).
set -euo pipefail

PYTHON="${PYTHON:-python3}"
do_pubs=true do_talks=true assume_yes=false
for arg in "$@"; do
  case "$arg" in
    --no-pubs) do_pubs=false ;;
    --no-talks) do_talks=false ;;
    --yes|-y) assume_yes=true ;;
    -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg (see --help)"; exit 1 ;;
  esac
done

cd "$(git rev-parse --show-toplevel)"
step() { printf '\n\033[1m==> %s\033[0m\n' "$1"; }

step "Git: pulling master (the CV Action commits there too)"
git pull -q --rebase --autostash origin master

step "Overleaf: merging edits from MH_CV"
bash cv_tools/sync_overleaf.sh pull

if $do_talks; then
  step "Talks: Google Sheet -> _talks/"
  (cd markdown_generator && UPDATE_ALL=1 "$PYTHON" talk_generator.py > /dev/null)
  echo "done ($(ls _talks | wc -l | tr -d ' ') talks)"
fi

if $do_pubs; then
  step "Publications: INSPIRE -> _publications/"
  "$PYTHON" update_pubs.py
fi

step "CV: citations, talks, and PDF"
"$PYTHON" cv_tools/update_cv.py --pdf

PATHS=(_talks _publications files/pub_figs files/academic_CV.pdf cv)
step "Changes"
git add -A "${PATHS[@]}"
if git diff --cached --quiet; then
  echo "Nothing changed."
  exit 0
fi
git diff --cached --stat

if ! $assume_yes; then
  read -r -p $'\nCommit and push these changes? [y/N] ' answer
  if [[ ! "$answer" =~ ^[Yy] ]]; then
    echo "Left staged, not committed."
    exit 0
  fi
fi
git commit -q -m "Update talks, publications, and CV ($(date +%Y-%m-%d))"
if ! git push -q origin HEAD; then
  echo "Push rejected: the CV Action probably committed meanwhile. Run 'git pull --rebase' and push again." >&2
  exit 1
fi
echo "Pushed. The CV Action syncs cv/ to Overleaf; then pull GitHub changes in Overleaf."
