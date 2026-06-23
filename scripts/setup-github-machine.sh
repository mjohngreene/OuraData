#!/usr/bin/env bash
# One-time machine setup: git identity + GitHub auth (any repo on this Mac).
# Run from anywhere: bash /path/to/OuraData/scripts/setup-github-machine.sh
set -euo pipefail

NAME="${GIT_AUTHOR_NAME:-}"
EMAIL="${GIT_AUTHOR_EMAIL:-}"

if [[ -z "$NAME" || -z "$EMAIL" ]]; then
  echo "Set your global git identity (used for every commit on this Mac):" >&2
  echo '  export GIT_AUTHOR_NAME="Your Name"' >&2
  echo '  export GIT_AUTHOR_EMAIL="you@example.com"   # use GitHub noreply if you prefer' >&2
  echo "Then re-run this script." >&2
  exit 1
fi

git config --global user.name "$NAME"
git config --global user.email "$EMAIL"
git config --global init.defaultBranch main
git config --global url."git@github.com:".insteadOf "https://github.com/"

mkdir -p ~/.ssh
chmod 700 ~/.ssh
if [[ ! -f ~/.ssh/id_ed25519 ]]; then
  ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519 -N "" -C "$EMAIL"
fi
ssh-keyscan -t ed25519,rsa github.com 2>/dev/null >> ~/.ssh/known_hosts || true

echo ""
echo "=== Add this SSH public key to GitHub ==="
echo "https://github.com/settings/keys  →  New SSH key"
echo ""
cat ~/.ssh/id_ed25519.pub
echo ""

if ! command -v gh >/dev/null 2>&1; then
  echo "Install GitHub CLI: brew install gh" >&2
  exit 1
fi

if ! gh auth status >/dev/null 2>&1; then
  echo "=== Log in to GitHub (one time) ==="
  echo "Headless Mac: choose GitHub.com → SSH → paste the key above first, then:"
  echo "  gh auth login -h github.com -p ssh -s repo,workflow,read:org"
  echo "Or with a token:"
  echo "  gh auth login --with-token < token.txt"
  echo ""
  gh auth login -h github.com -p ssh -s repo,workflow,read:org
fi

gh auth setup-git
echo ""
echo "Done. Verify:"
gh auth status
git config --global --get user.name
git config --global --get user.email
echo "Test SSH (after key is on GitHub): ssh -T git@github.com"