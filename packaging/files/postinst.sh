#!/bin/sh
# After installing and upgrading the package: sets up the Icenux package source (the shared APT
# repository of the Icenux applications) so later versions arrive with `apt upgrade`.
# The source files do not belong to the package (several Icenux applications would collide on one
# path): this script writes them, the list only when it is missing, the key always.
set -e
lib=/usr/lib/ccc

# After a python3 upgrade (dpkg trigger on /usr/bin/python3) the virtualenv is rebuilt only if it stopped working.
if [ "$1" = "triggered" ]; then
    [ -x "$lib/deb-setup.sh" ] && "$lib/deb-setup.sh" --if-broken
    exit 0
fi

# .deb: the virtualenv is built here, for the python3 this system has (see deb-setup.sh). The Arch package
# has its own pacman hook and no deb-setup.sh.
if [ -x "$lib/deb-setup.sh" ]; then
    "$lib/deb-setup.sh"
fi

if [ -d /etc/apt/sources.list.d ] && [ -f "$lib/icenux.asc" ]; then
    install -d /usr/share/keyrings
    install -m 644 "$lib/icenux.asc" /usr/share/keyrings/icenux.asc
    [ -e /etc/apt/sources.list.d/icenux.list ] ||
        install -m 644 "$lib/icenux.list" /etc/apt/sources.list.d/icenux.list
    # A source written before the repository moved to the Icenux organization still points at the address it
    # had then (GitHub Pages does not redirect it): whatever account's pages this file names, the Icenux
    # repository is at icenux.github.io now. A list that is right already stays as it is.
    sed -i 's#https://[A-Za-z0-9-]*\.github\.io/icenux/#https://icenux.github.io/icenux/#g' \
        /etc/apt/sources.list.d/icenux.list
fi

cat <<'MSG'

ccc is installed. As your user (not root), just run:
    ccc
It starts the daemon (systemctl --user enable --now ccc) and enables lingering by itself.
To start the TUI service as well, once: systemctl --user enable --now ccc-tui
(After an upgrade ccc restarts onto the new version by itself, within a minute.)

MSG
exit 0
