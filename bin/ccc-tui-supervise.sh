#!/usr/bin/env bash
# The TUI's supervisor moved into the package (src/ccc/ccc-tui-supervise.sh, run by `ccc tui-service`, #413).
# This stays for the ccc-tui units bin/install.sh wrote before `ccc setup` existed: they run this path until
# bin/install.sh (or `ccc setup`) writes them again.
set -euo pipefail
CCC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export CCC_BIN="${CCC_BIN:-$CCC_DIR/.venv/bin/ccc}" CCC_START_DIR="${CCC_START_DIR:-$CCC_DIR}"
exec bash "$CCC_DIR/src/ccc/ccc-tui-supervise.sh" "$@"
