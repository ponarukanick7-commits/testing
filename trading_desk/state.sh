#!/usr/bin/env bash
# Keeps desk state on its own branch, so main (and its Pages site) gets no bot commits.
set -euo pipefail
if [ "$1" = open ]; then
  url="${STATE_URL:-https://x-access-token:${GH_TOKEN:-}@github.com/${GITHUB_REPOSITORY:-}.git}"
  # ls-remote exits non-zero on a network error; that must stop the run, not start an empty desk.
  found="$(git ls-remote "$url" refs/heads/desk-state)"
  if [ -n "$found" ]; then
    git clone -q --depth 1 --branch desk-state "$url" state
  else
    git init -q -b desk-state state
    git -C state remote add origin "$url"
    cp -r code/trading_desk/desk state/desk
  fi
  # Limits always come from the reviewed file on main.
  cp code/trading_desk/desk/risk.yaml state/desk/risk.yaml
  echo ".lock" > state/.gitignore
else
  cd state
  git config user.name trading-desk
  git config user.email trading-desk@users.noreply.github.com
  git add -A
  git diff --cached --quiet && exit 0
  git commit -qm "desk $(date -u +%FT%RZ)"
  git push -q origin desk-state
fi
