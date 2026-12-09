#!/usr/bin/env bash
# From the built tree (dist/ccc, see packaging/build.sh) makes the release files in dist/release/:
# ccc_all.deb, the Arch package ccc-VERSION-1-any.pkg.tar.zst, the installer install.sh (the Icenux pages serve it from
# the release, checked against the signed SHA256SUMS) and SHA256SUMS (signed later, locally: ccc-deb-sign-upload.sh,
# which also adds the RPM, packaging/package-rpm.sh).
#
# Usage: packaging/package.sh VERSION     (needs nfpm in PATH; run packaging/build.sh and packaging/build-arch.sh first)
set -euo pipefail
umask 022
cd "$(dirname "$0")/.."

VERSION=${1:?usage: packaging/package.sh VERSION}
export VERSION
out=dist/release
[ -d dist/ccc-arch/lib/ccc ] || { echo "dist/ccc-arch is missing — run packaging/build-arch.sh first" >&2; exit 1; }
[ -f "dist/ccc/wheels/ccc_tui-${VERSION}-py3-none-any.whl" ] || { echo "dist/ccc has no wheel for $VERSION — run packaging/build.sh $VERSION first" >&2; exit 1; }
rm -rf "$out" && mkdir -p "$out"

nfpm package --config packaging/nfpm.yaml --packager deb --target "$out/ccc_all.deb"
nfpm package --config packaging/nfpm.yaml --packager archlinux --target "$out/"
install -m 644 packaging/install.sh "$out/install.sh"
(cd "$out" && sha256sum ccc_all.deb ccc-*.pkg.tar.zst install.sh > SHA256SUMS)
ls -l "$out"
