#!/usr/bin/env bash
# Builds the application tree the RPM (Fedora, openSUSE) installs into /usr/lib/ccc: ccc and ALL its dependencies as
# pure Python in dist/ccc-rpm/lib (so installing needs no network and no pip), plus the TUI supervisor script and
# ccc's tmux.conf. The virtualenv is built on the machine (packaging/files/rpm-setup.sh, from %post) for the python3 it
# has, and again after a python3 upgrade (a file trigger in packaging/rpm/ccc.spec).
#
# Usage (from the repo root; python3 >= 3.12 with pip, network for the dependencies):  packaging/build-rpm.sh [VERSION]
set -euo pipefail
umask 022
cd "$(dirname "$0")/.."

VERSION=${1:-}
out=dist/ccc-rpm
rm -rf "$out" build/src && mkdir -p "$out/lib" build

cp -a src build/src
cp pyproject.toml build/
cp README.md build/ 2>/dev/null || true
[ -z "$VERSION" ] || sed -i "s/^__version__ = .*/__version__ = \"$VERSION\"/" build/src/ccc/__init__.py

python3 -m pip install --quiet --no-cache-dir --no-compile --target "$out/lib" ./build
rm -rf build "$out/lib/bin" "$out/lib/share"
find "$out/lib" -name __pycache__ -type d -prune -exec rm -rf {} +
# wcwidth's C extension is optional (it falls back to Python) and would tie the package to one architecture.
find "$out/lib" \( -name '*.so' -o -name '*.pyd' \) -delete

cp src/ccc/ccc-tui-supervise.sh "$out/ccc-tui-supervise.sh"
cp src/ccc/tmux.conf "$out/tmux.conf"

[ -z "$VERSION" ] || [ "$(PYTHONPATH="$out/lib" python3 -c 'import ccc; print(ccc.__version__)')" = "$VERSION" ] \
    || { echo "built version is not $VERSION" >&2; exit 1; }
PYTHONPATH="$out/lib" python3 -c 'import ccc.cli, ccc.daemon, textual, pyte, segno'
echo "✓ Built: $out ($(du -sh "$out" | cut -d' ' -f1))"
