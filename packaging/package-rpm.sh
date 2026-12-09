#!/usr/bin/env bash
# From the built tree (dist/ccc-rpm, packaging/build-rpm.sh) makes the RPM dist/release/ccc-VERSION-1.noarch.rpm with
# rpmbuild (packaging/rpm/ccc.spec) and adds it to dist/release/SHA256SUMS. Unsigned: the maintainer signs it locally
# with the release key, like SHA256SUMS (the key never leaves that machine).
#
# Usage: packaging/package-rpm.sh VERSION     (needs rpmbuild: dnf install rpm-build; run packaging/build-rpm.sh first)
set -euo pipefail
umask 022
cd "$(dirname "$0")/.."

VERSION=${1:?usage: packaging/package-rpm.sh VERSION}
out=dist/release
[ -d dist/ccc-rpm/lib/ccc ] || { echo "dist/ccc-rpm is missing — run packaging/build-rpm.sh first" >&2; exit 1; }
mkdir -p "$out"
top=$(mktemp -d)
trap 'rm -rf "$top"' EXIT
rpmbuild -bb --quiet --define "_topdir $top" --define "ccc_version $VERSION" --define "ccc_root $PWD" packaging/rpm/ccc.spec
cp "$top"/RPMS/noarch/ccc-"$VERSION"-1.noarch.rpm "$out/"
if [ -f "$out/SHA256SUMS" ]; then
    sed -i '/\.rpm$/d' "$out/SHA256SUMS"
    (cd "$out" && sha256sum ccc-"$VERSION"-1.noarch.rpm >> SHA256SUMS)
fi
ls -l "$out"
