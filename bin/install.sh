#!/usr/bin/env bash
# Installs ccc from this checkout for the current user:
#   - a virtualenv in this checkout with ccc installed into it,
#   - then `ccc setup` (src/ccc/service_setup.py): the systemd --user units for the daemon (ccc.service)
#     and the always-on TUI in tmux (ccc-tui.service), with --api also the HTTP API for the Android app
#     (ccc-api.service), the menu entry with the logo; enables and starts them.
#
# Usage: bin/install.sh [--no-tui] [--api] [--no-start] [--no-systemd] [--units-dir DIR]
#   --no-tui      only the daemon unit (`ccc` then starts the TUI session itself)
#   --api         also the API unit (put it on the tailnet: tailscale serve --bg 8737)
#   --no-start    enable the units but don't start them now
#   --no-systemd  only create the venv (and the menu entry); don't touch systemd at all
#   --units-dir   write the units somewhere else to inspect them (systemd is
#                 then left alone)
# Safe to re-run (e.g. after `git pull`): it reinstalls and rewrites units. `ccc setup --remove` undoes the
# units and the menu entry.
set -euo pipefail

CCC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
SETUP=()
while [ $# -gt 0 ]; do
    case "$1" in
        --no-tui|--api|--no-start|--no-systemd) SETUP+=("$1") ;;
        --units-dir) SETUP+=("$1" "$2"); shift ;;
        -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

say() { printf '\033[1;32m==>\033[0m %s\n' "$*"; }

command -v python3 >/dev/null || { echo "python3 not found" >&2; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' \
    || { echo "ccc needs Python 3.12 or newer (found $(python3 --version))" >&2; exit 1; }

if [ ! -x "$CCC_DIR/.venv/bin/python" ]; then
    say "Creating virtualenv in $CCC_DIR/.venv"
    python3 -m venv "$CCC_DIR/.venv"
fi
say "Installing ccc into the virtualenv"
"$CCC_DIR/.venv/bin/pip" install --quiet --upgrade pip
# Older ccc called its distribution "ccc" (now ccc-tui, its PyPI name): the old one must not stay next to it.
"$CCC_DIR/.venv/bin/pip" uninstall --quiet --yes ccc 2>/dev/null || true
rm -rf "$CCC_DIR/src/ccc.egg-info"
"$CCC_DIR/.venv/bin/pip" install --quiet -e "$CCC_DIR"

exec "$CCC_DIR/.venv/bin/ccc" setup "${SETUP[@]}"
