#!/bin/sh
# .deb: builds the virtualenv /usr/lib/ccc/venv for the python3 installed now and installs the bundled ccc wheel
# with its dependencies from PyPI (needs network). Run by postinst.sh after ccc is installed or upgraded, and
# again (only when the virtualenv no longer works) after a python3 upgrade, by a dpkg trigger.
# Usage: deb-setup.sh [--if-broken]
set -e
lib=/usr/lib/ccc
venv=$lib/venv

check() { "$1/bin/python" -c 'import ccc, ccc.cli, ccc.daemon, ccc.help, segno, textual, pyte' >/dev/null 2>&1; }

if [ "$1" = "--if-broken" ] && check "$venv"; then
    exit 0
fi

wheel=$(ls "$lib"/wheels/ccc_tui-*-py3-none-any.whl 2>/dev/null | head -n 1)
[ -n "$wheel" ] || { echo "ccc: no wheel in $lib/wheels" >&2; exit 1; }

# Built aside and switched in only once it works: a failed build (no network) leaves the virtualenv
# there was — and with it a ccc that still runs — alone. Moving it is fine: nothing in it but
# `python -m ccc.…` is used, and that finds the virtualenv from where the python link is.
new=$venv.new
old=$venv.old
rm -rf "$new" "$old"
fail() {
    rm -rf "$new"
    echo "ccc: $1" >&2
    echo "ccc: fix it and run: sudo dpkg --configure ccc   (or: sudo $lib/deb-setup.sh)" >&2
    exit 1
}
python3 -m venv "$new" || fail "creating the virtualenv failed (is python3-venv installed?)."
"$new/bin/python" -m pip install --quiet --no-cache-dir --disable-pip-version-check "$wheel" ||
    fail "installing the Python dependencies failed (is the network up?)."
# Only `python -m ccc.…` is used (/usr/bin/ccc): drop the pip-made scripts and pip itself.
"$new/bin/python" -m pip uninstall --quiet --yes pip >/dev/null 2>&1 || true
find "$new/bin" -type f ! -name 'python*' -delete
check "$new" || fail "the new virtualenv does not import ccc."

if [ -e "$venv" ]; then
    mv "$venv" "$old"
fi
mv "$new" "$venv"
rm -rf "$old"
check "$venv" || { echo "ccc: the virtualenv does not import ccc" >&2; exit 1; }
