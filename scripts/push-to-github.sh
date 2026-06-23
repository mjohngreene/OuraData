#!/usr/bin/env bash
# Push this repo after machine-wide GitHub setup (scripts/setup-github-machine.sh).
# Usage:
#   bash scripts/push-to-github.sh
#   bash scripts/push-to-github.sh git@github.com:YOU/OuraData.git
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if ! git config --global user.email >/dev/null; then
  echo "Run machine setup first:" >&2
  echo "  export GIT_AUTHOR_NAME=\"Your Name\"" >&2
  echo "  export GIT_AUTHOR_EMAIL=\"you@example.com\"" >&2
  echo "  bash scripts/setup-github-machine.sh" >&2
  exit 1
fi

REMOTE="${1:-}"

if ! git rev-parse HEAD >/dev/null 2>&1; then
  git commit -m "Initial commit: Oura sync CLI, Obelisk backend, Urbit moon tooling"
fi

if [[ -z "$REMOTE" ]]; then
  if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
    USER="$(gh api user -q .login)"
    if ! gh repo view "${USER}/OuraData" >/dev/null 2>&1; then
      echo "Creating private GitHub repo ${USER}/OuraData and pushing ..."
      gh repo create OuraData --private --source=. --remote=origin --push
      echo "Pushed. Remote: $(git remote get-url origin)"
      exit 0
    fi
    REMOTE="git@github.com:${USER}/OuraData.git"
  else
    echo "Pass remote URL or finish gh auth:" >&2
    echo "  bash scripts/push-to-github.sh git@github.com:YOU/OuraData.git" >&2
    exit 1
  fi
fi

if git remote get-url origin >/dev/null 2>&1; then
  git remote set-url origin "$REMOTE"
else
  git remote add origin "$REMOTE"
fi

git push -u origin main
echo "Pushed. Remote: $(git remote get-url origin)"