# MapleAisle Canada — Vultr Price Scanner: Install Guide

**Architecture (settled Dec 28, 2026):** the site stays on GitHub Pages.
This scanner runs on the Vultr server (155.138.137.241), pulls store-posted
prices every 30 minutes, and pushes the updated `data/products.json` to the
GitHub repo `mapleaisle-canada`. GitHub is the pipe that publishes it —
each push triggers GitHub Pages to republish mapleaisle.ca.

**Package contents**

- `scanner.py` — standalone price scanner. Same parsing logic as
  `scripts/price_check.py` in the repo, ported to the Python standard
  library only (no pip installs; any python3 ≥ 3.9). It runs unchanged on
  the server.
- `run_scanner.sh` — pull → scan → commit → push wrapper, with a lock so
  runs never overlap.
- `INSTALL.md` — this file.

## The one blocker (read first)

Pushing to GitHub from the server needs **a GitHub token with write access
to the one repo** (`mapleaisle-canada`, Contents: read and write), stored
**on the server only**. Recommended: a fine-grained personal access token
scoped to that single repository. **Curtis creates this token with Opal —
it is not in this package and must never be committed to the repo or sent
in chat.** Everything below works up to the first `git push`; the push only
succeeds once the token is in place (step 3).

## Install steps (on the Vultr server, as root)

1. **Clone the repo and lay down the scanner**
   ```bash
   git clone https://github.com/blackumbrellagta-boop/mapleaisle-canada.git /opt/mapleaisle-canada
   mkdir -p /opt/mapleaisle-scanner
   cp /opt/mapleaisle-canada/vultr-scanner/scanner.py /opt/mapleaisle-scanner/
   cp /opt/mapleaisle-canada/vultr-scanner/run_scanner.sh /opt/mapleaisle-scanner/
   chmod +x /opt/mapleaisle-scanner/run_scanner.sh
   ```

2. **Test the scanner alone (no push yet)**
   ```bash
   python3 /opt/mapleaisle-scanner/scanner.py --data /opt/mapleaisle-canada/data/products.json
   git -C /opt/mapleaisle-canada diff --stat
   git -C /opt/mapleaisle-canada checkout -- data/products.json   # discard the test run
   ```
   Expect a summary line: attempted / verified / changed / failed /
   no-product-URL counts. IKEA Canada prices verify reliably; several
   other stores block plain HTTP clients (see the report) — those products
   keep their last verified price and the failure is recorded, never faked.

3. **Give git the token (Curtis's step, with Opal)**
   After Curtis creates the fine-grained token, wire it into the clone's
   remote on the server only:
   ```bash
   git -C /opt/mapleaisle-canada remote set-url origin \
     https://x-access-token:<TOKEN>@github.com/blackumbrellagta-boop/mapleaisle-canada.git
   ```
   The token now lives in `/opt/mapleaisle-canada/.git/config` on the
   server. Do not copy it anywhere else. If it is ever suspected leaked,
   revoke it in GitHub and repeat this step with a fresh one.

4. **One full manual run**
   ```bash
   /opt/mapleaisle-scanner/run_scanner.sh
   ```
   Confirm the push lands in the GitHub repo and GitHub Pages republishes.

5. **Install the cron (every 30 minutes)**
   ```bash
   ( crontab -l 2>/dev/null; echo '*/30 * * * * /opt/mapleaisle-scanner/run_scanner.sh >> /var/log/mapleaisle-scanner.log 2>&1' ) | crontab -
   ```
   To scan every 15 minutes instead, change `*/30` to `*/15`. Every 30
   minutes is the recommended starting point: store pages are heavy, and
   30 minutes is already far faster than the 3-hour GitHub Actions runs.

## Logs and checking

- Log file: `/var/log/mapleaisle-scanner.log` (one pull/scan/push block
  per run, UTC timestamps).
- Last run summary also lands in `data/products.json` itself, under
  `price_check_summary` (`runner: "vultr-scanner"`).
- Quick health check: `tail -50 /var/log/mapleaisle-scanner.log`.

## How the push publishes the site

`run_scanner.sh` → `git push` to `mapleaisle-canada` → the repo's GitHub
Actions workflow fires on the push/schedule and GitHub Pages redeploys
mapleaisle.ca with the new `data/products.json`. No server hosting, no DNS
change, no change to AdSense, Search Console, or the Amazon tag wiring.

## Notes

- The scanner never invents a price: a failed pull keeps the last verified
  price and marks the product `failed_kept_last_verified`.
- Trend scoring stays with the daily 6 a.m. EST full refresh in GitHub
  Actions; the scanner only pulls prices and re-sorts by the existing
  scores, so scores never decay between full refreshes.
- Stop the scanner any time with `crontab -e` (remove the line) — the
  GitHub Actions schedule keeps the site updating on its own.
