#!/bin/sh
# RPM: builds the virtualenv /usr/lib/ccc/venv for the python3 installed now from the bundled pure-Python tree
# /usr/lib/ccc/lib (ccc and all its dependencies: no network, no pip). Run by %post after ccc is installed or upgraded,
# and again (only when the virtualenv no longer works) after a python3 upgrade, by a file trigger (packaging/rpm/ccc.spec).
# Usage: rpm-setup.sh [--if-broken]
set -e
lib=/usr/lib/ccc
venv=$lib/venv

check() { "$1/bin/python" -c 'import ccc, ccc.cli, ccc.daemon, ccc.help, segno, textual, pyte' >/dev/null 2>&1; }

if [ "$1" = "--if-broken" ] && check "$venv"; then
    exit 0
fi

# Built aside and switched in only once it works (see deb-setup.sh).
new=$venv.new
old=$venv.old
rm -rf "$new" "$old"
fail() {
    rm -rf "$new"
    echo "ccc: $1" >&2
    echo "ccc: fix it and run: sudo $lib/rpm-setup.sh" >&2
    exit 1
}
python3 -m venv --without-pip "$new" || fail "creating the virtualenv failed."
site=$("$new/bin/python" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
cp -a "$lib/lib/." "$site/" || fail "copying ccc into the virtualenv failed."
"$new/bin/python" -m compileall -q "$site" >/dev/null 2>&1 || true
check "$new" || fail "the new virtualenv does not import ccc."

if [ -e "$venv" ]; then
    mv "$venv" "$old"
fi
mv "$new" "$venv"
rm -rf "$old"
