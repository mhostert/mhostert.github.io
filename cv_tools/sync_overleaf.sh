#!/usr/bin/env bash
# Sync cv/ with the Overleaf-linked GitHub repository (git subtree).
#
#   cv_tools/sync_overleaf.sh pull   # bring Overleaf edits into cv/
#   cv_tools/sync_overleaf.sh push   # send cv/ to MH_CV (then pull it in Overleaf)
#   cv_tools/sync_overleaf.sh        # pull, then push
#
# The GitHub Action in .github/workflows/cv.yml does the same on every push
# to master, so running this by hand is only needed when working offline from CI.
set -euo pipefail

REMOTE_URL="${CV_REMOTE_URL:-https://github.com/mhostert/MH_CV.git}"
BRANCH="${CV_BRANCH:-main}"
PREFIX=cv

# actions/checkout stores the workflow's GITHUB_TOKEN as an http.extraheader for
# github.com. That header would override the MH_CV token in REMOTE_URL, so clear it
# for commands that talk to MH_CV.
remote_git() { git -c "http.https://github.com/.extraheader=" "$@"; }

cd "$(git rev-parse --show-toplevel)"

pull() {
  remote_git fetch --quiet "$REMOTE_URL" "$BRANCH"
  local remote_head split
  remote_head=$(git rev-parse FETCH_HEAD)
  split=$(git subtree split --prefix "$PREFIX" 2>/dev/null)
  if git merge-base --is-ancestor "$remote_head" "$split"; then
    echo "cv/ already contains everything on MH_CV/$BRANCH."
  else
    echo "Merging Overleaf edits from MH_CV/$BRANCH into cv/ ..."
    # git subtree refuses to merge with a dirty tree (e.g. modified .DS_Store files).
    local stashed=false
    if ! git diff-index --quiet HEAD --; then
      git stash push -q -m "sync_overleaf: autostash before merging Overleaf edits"
      stashed=true
    fi
    git subtree merge --prefix "$PREFIX" "$remote_head" -m "Merge Overleaf CV edits into cv/"
    if $stashed && ! git stash pop -q; then
      echo "Your local changes conflict with the Overleaf edits. They are kept in 'git stash list'." >&2
      exit 1
    fi
  fi
}

push() {
  echo "Pushing cv/ to MH_CV/$BRANCH ..."
  remote_git push "$REMOTE_URL" "$(git subtree split --prefix "$PREFIX"):refs/heads/$BRANCH"
}

case "${1:-both}" in
  pull) pull ;;
  push) push ;;
  both) pull; push ;;
  *) echo "usage: $0 [pull|push]"; exit 1 ;;
esac
