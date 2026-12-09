#!/usr/bin/env bash
# Writes the AUR package ccc-tui for release X.Y.Z: PKGBUILD (from PKGBUILD.in, with the checksum of the tag's source
# archive on GitHub and of the newest segno wheel on PyPI), ccc-tui.install and .SRCINFO, into DIR, a clone of
# ssh://aur@aur.archlinux.org/ccc-tui.git. It doesn't commit or push: look at the diff, build it (makepkg -si in DIR),
# then commit and push — the publishing step of a release.
#
# Usage: packaging/aur/update-aur.sh X.Y.Z DIR      (needs curl, python3 and makepkg: run it on Arch)
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
version=${1:?usage: update-aur.sh X.Y.Z DIR}
dir=${2:?usage: update-aur.sh X.Y.Z DIR}
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "the version must be X.Y.Z" >&2; exit 1; }
[ -d "$dir" ] || { echo "$dir is not a folder (git clone ssh://aur@aur.archlinux.org/ccc-tui.git)" >&2; exit 1; }

archive=$(mktemp)
trap 'rm -f "$archive"' EXIT
curl -fsSL "https://github.com/Icenux/ccc_TUI/archive/refs/tags/$version.tar.gz" -o "$archive"
sha=$(sha256sum "$archive" | cut -d' ' -f1)
read -r segno_name segno_url segno_sha < <(curl -fsSL https://pypi.org/pypi/segno/json | python3 -c '
import json, sys
for f in json.load(sys.stdin)["urls"]:
    if f["packagetype"] == "bdist_wheel":
        print(f["filename"], f["url"], f["digests"]["sha256"]); break')
[ -n "$segno_sha" ] || { echo "no segno wheel on PyPI" >&2; exit 1; }

sed -e "s|@VERSION@|$version|" -e "s|@SHA256@|$sha|" -e "s|@SEGNO_WHEEL@|$segno_name|g" \
    -e "s|@SEGNO_URL@|$segno_url|" -e "s|@SEGNO_SHA256@|$segno_sha|" "$here/PKGBUILD.in" > "$dir/PKGBUILD"
cp "$here/ccc-tui.install" "$dir/"
(cd "$dir" && makepkg --printsrcinfo > .SRCINFO)
echo "✓ $dir: PKGBUILD, ccc-tui.install, .SRCINFO for $version — check, makepkg -si, then commit and push"
