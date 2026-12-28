#!/usr/bin/env bash
# MapleAisle Canada — Vultr price scanner runner.
# Pulls the latest repo, runs the price scanner, and if data/products.json
# changed, commits and pushes it to GitHub. GitHub Pages then republishes
# mapleaisle.ca with the store-posted prices. See INSTALL.md.
set -euo pipefail

REPO_DIR="${MAPLEAISLE_REPO_DIR:-/opt/mapleaisle-canada}"
SCANNER_DIR="${MAPLEAISLE_SCANNER_DIR:-/opt/mapleaisle-scanner}"
LOG_PREFIX="[mapleaisle-scanner]"

# Prevent overlapping runs.
exec 9>"${SCANNER_DIR}/scanner.lock"
if ! flock -n 9; then
  echo "${LOG_PREFIX} $(date -u +%FT%TZ) previous run still active; skipping."
  exit 0
fi

cd "${REPO_DIR}"

echo "${LOG_PREFIX} $(date -u +%FT%TZ) pull"
git pull --rebase --autostash

echo "${LOG_PREFIX} $(date -u +%FT%TZ) scan"
python3 "${SCANNER_DIR}/scanner.py" --data "${REPO_DIR}/data/products.json"

if git diff --quiet -- data/products.json; then
  echo "${LOG_PREFIX} $(date -u +%FT%TZ) no changes; nothing to push."
  exit 0
fi

git add data/products.json
git -c user.name="mapleaisle-vultr-scanner" \
    -c user.email="scanner@mapleaisle.ca" \
    commit -m "chore(data): vultr price scan $(date -u +%F_%H%M)"

echo "${LOG_PREFIX} $(date -u +%FT%TZ) push"
git push origin HEAD
echo "${LOG_PREFIX} $(date -u +%FT%TZ) done — GitHub Pages will republish."
