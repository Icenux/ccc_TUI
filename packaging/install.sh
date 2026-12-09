#!/bin/sh
# Installs ccc on Linux with systemd --user:
#
#   curl -fsSL https://icenux.github.io/icenux/ccc/install.sh | sh
#   curl -fsSL https://icenux.github.io/icenux/ccc/install.sh | sh -s -- --yes
#
# It looks at the system (/etc/os-release) and installs ccc the way that fits it:
#   Debian 13+ / Ubuntu 24.04+   the .deb from the Icenux APT repository
#   Arch Linux and derivatives   the Arch package from the Icenux pacman repository
#   Fedora, openSUSE             the RPM from the Icenux RPM repository
#   anything else (or --uv)      `uv tool install ccc-tui` from PyPI (uv is installed first when missing), `ccc setup`
# then turns on the services for you (systemctl --user enable --now ccc ccc-tui).
# It first says what it will do, and asks before each step that needs sudo.
#
# Options:
#   --yes      don't ask (for scripts); sudo may still ask for your password
#   --uv       install from PyPI with uv even where a system package exists
#   --dry-run  only print what it would run
#   --force    go on without systemd --user (a container); the services are then not turned on
#   --help
#
# This file is published with each ccc release (its SHA-256 is in the release's signed SHA256SUMS) and served from the
# Icenux repository's pages; its source is packaging/install.sh in https://github.com/Icenux/ccc_TUI.
set -eu

ICENUX=https://icenux.github.io/icenux
# The key that signs the Icenux repositories (also in https://github.com/Icenux/icenux, keys/fingerprint).
ICENUX_FPR=DED12904B5BAE37D0661C626A72C50E3F90CD644
CCC_KEY=https://raw.githubusercontent.com/Icenux/ccc_TUI/main/packaging/signing-key.asc
# What uv installs: a wheel's path or URL in its place tries a build before it is on PyPI.
CCC_TUI_SPEC=${CCC_TUI_SPEC:-ccc-tui}

YES=0
DRY=0
UV=0
FORCE=0

say() { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
step() { printf '    - %s\n' "$*"; }
warn() { printf '\033[1;33mwarning:\033[0m %s\n' "$*" >&2; }
die() { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }

# A command shown, then run (only shown with --dry-run).
run() {
    printf '    $ %s\n' "$*"
    [ "$DRY" = 1 ] || "$@"
}

# The answer comes from the terminal: stdin is this script when it is piped into sh.
ask() {
    [ "$YES" = 1 ] && return 0
    [ "$DRY" = 1 ] && return 0
    if ! { : < /dev/tty; } 2> /dev/null; then
        die "no terminal to ask on — run it again with --yes"
    fi
    printf '%s [Y/n] ' "$1" > /dev/tty
    read -r answer < /dev/tty || answer=n
    case "$answer" in ''|y|Y|yes|a|A|ano) return 0 ;; *) return 1 ;; esac
}

SUDO=
need_sudo() {
    if [ "$(id -u)" = 0 ]; then SUDO=; return; fi
    command -v sudo > /dev/null || die "this needs root: install sudo, or run the steps below as root"
    SUDO=sudo
}

# ID and ID_LIKE of the system, VERSION_ID.
distro() {
    DISTRO_IDS=
    DISTRO_VERSION=
    [ -r /etc/os-release ] || return 0
    # shellcheck disable=SC1091,SC2018,SC2019
    DISTRO_IDS=$(. /etc/os-release; echo "${ID:-} ${ID_LIKE:-}" | tr 'A-Z' 'a-z')
    # shellcheck disable=SC1091
    DISTRO_VERSION=$(. /etc/os-release; echo "${VERSION_ID:-}")
}

is() {
    for want in "$@"; do
        for have in $DISTRO_IDS; do
            case "$have" in "$want"|"$want"-*) return 0 ;; esac
        done
    done
    return 1
}

# major.minor of VERSION_ID compared with $1 (e.g. 24.04): true when at least that.
version_at_least() {
    printf '%s\n%s\n' "$1" "$DISTRO_VERSION" | sort -V -C
}

python_ok() {
    command -v python3 > /dev/null && python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2> /dev/null
}

# How tmux is installed here, for the message when it is missing.
tmux_hint() {
    if is debian ubuntu; then echo "sudo apt install tmux"
    elif is arch; then echo "sudo pacman -S tmux"
    elif is fedora rhel centos; then echo "sudo dnf install tmux"
    elif is opensuse suse sles; then echo "sudo zypper install tmux"
    else echo "install tmux with your package manager"
    fi
}

# Which way: apt, pacman, rpm-dnf, rpm-zypper or uv.
choose() {
    if [ "$UV" = 1 ]; then METHOD=uv; return; fi
    if is ubuntu && version_at_least 24.04; then METHOD=apt
    elif is debian && ! is ubuntu && version_at_least 13; then METHOD=apt
    elif is arch; then METHOD=pacman
    elif is fedora; then METHOD=rpm-dnf
    elif is opensuse suse; then METHOD=rpm-zypper
    else METHOD=uv
    fi
}

check_systemd() {
    if command -v systemctl > /dev/null && [ -d /run/systemd/system ]; then
        SYSTEMD=1
        return
    fi
    SYSTEMD=0
    [ "$FORCE" = 1 ] || die "ccc runs as systemd --user services and this system has no systemd running (--force to install anyway)"
    warn "no systemd running here: ccc is installed, its services are not turned on"
}

repo_file() {
    cat <<EOF
[icenux]
name=Icenux
baseurl=$ICENUX/rpm
type=rpm-md
enabled=1
autorefresh=1
gpgcheck=1
repo_gpgcheck=1
gpgkey=$ICENUX/icenux.asc $CCC_KEY
EOF
}

# Download the Icenux key and check it is the one with the known fingerprint (when gpg is there to look).
fetch_key() {
    run curl -fsSL "$ICENUX/icenux.asc" -o "$1"
    [ "$DRY" = 1 ] && return 0
    if command -v gpg > /dev/null; then
        got=$(gpg --show-keys --with-colons "$1" 2> /dev/null | awk -F: '/^fpr/ {print $10; exit}')
        [ "$got" = "$ICENUX_FPR" ] || die "the Icenux key has the fingerprint '$got', not $ICENUX_FPR — stopping"
    fi
}

install_apt() {
    say "ccc from the Icenux APT repository (sudo):"
    step "the Icenux key into /usr/share/keyrings/icenux.asc (fingerprint $ICENUX_FPR)"
    [ -e /etc/apt/sources.list.d/icenux.list ] || step "the repository into /etc/apt/sources.list.d/icenux.list"
    step "apt-get update && apt-get install ccc"
    ask "Add the Icenux APT repository and install ccc?" || die "nothing done"
    need_sudo
    key=$(mktemp)
    fetch_key "$key"
    run $SUDO install -D -m 644 "$key" /usr/share/keyrings/icenux.asc
    rm -f "$key"
    if [ ! -e /etc/apt/sources.list.d/icenux.list ]; then
        line="deb [signed-by=/usr/share/keyrings/icenux.asc] $ICENUX/apt ./"
        printf '    $ echo %s | %stee /etc/apt/sources.list.d/icenux.list\n' "'$line'" "${SUDO:+$SUDO }"
        [ "$DRY" = 1 ] || echo "$line" | $SUDO tee /etc/apt/sources.list.d/icenux.list > /dev/null
    fi
    run $SUDO apt-get update
    run $SUDO apt-get install -y ccc
}

install_pacman() {
    say "ccc from the Icenux pacman repository (sudo):"
    step "the Icenux key into pacman's keyring, signed locally (fingerprint $ICENUX_FPR)"
    grep -q '^\[icenux\]' /etc/pacman.conf 2> /dev/null || step "an [icenux] section at the end of /etc/pacman.conf"
    step "pacman -Syu ccc (it updates the rest of the system too, as pacman wants)"
    ask "Add the Icenux pacman repository and install ccc?" || die "nothing done"
    need_sudo
    key=$(mktemp)
    fetch_key "$key"
    run $SUDO pacman-key --add "$key"
    run $SUDO pacman-key --lsign-key "$ICENUX_FPR"
    rm -f "$key"
    if ! grep -q '^\[icenux\]' /etc/pacman.conf 2> /dev/null; then
        printf '    $ (the [icenux] section) | %stee -a /etc/pacman.conf\n' "${SUDO:+$SUDO }"
        # shellcheck disable=SC2016  # $arch is pacman's, not ours
        [ "$DRY" = 1 ] || printf '\n[icenux]\nSigLevel = Required\nServer = %s/arch/$arch\n' "$ICENUX" \
            | $SUDO tee -a /etc/pacman.conf > /dev/null
    fi
    # shellcheck disable=SC2046  # nothing or one word
    run $SUDO pacman -Syu --needed $([ "$YES" = 1 ] && echo --noconfirm) ccc
}

install_rpm() {
    folder=$1
    say "ccc from the Icenux RPM repository (sudo):"
    [ -e "$folder/icenux.repo" ] || step "the repository into $folder/icenux.repo (signed by the Icenux and ccc keys)"
    if [ "$METHOD" = rpm-dnf ]; then step "dnf install ccc"; else step "zypper install ccc"; fi
    ask "Add the Icenux RPM repository and install ccc?" || die "nothing done"
    need_sudo
    if [ ! -e "$folder/icenux.repo" ]; then
        printf '    $ (the [icenux] repository) | %stee %s/icenux.repo\n' "${SUDO:+$SUDO }" "$folder"
        [ "$DRY" = 1 ] || repo_file | $SUDO tee "$folder/icenux.repo" > /dev/null
    fi
    if [ "$METHOD" = rpm-dnf ]; then
        run $SUDO dnf install -y ccc
    elif [ "$YES" = 1 ]; then
        run $SUDO zypper --non-interactive --gpg-auto-import-keys install ccc
    else
        run $SUDO zypper install ccc  # it asks you to trust the Icenux and ccc keys
    fi
}

install_uv() {
    say "ccc from PyPI with uv (no sudo):"
    command -v uv > /dev/null || [ -x "$HOME/.local/bin/uv" ] || step "uv into ~/.local/bin (https://astral.sh/uv/install.sh)"
    step "uv tool install ccc-tui (ccc and ccc-daemon into ~/.local/bin)"
    step "ccc setup (its systemd --user services and a menu entry)"
    if ! command -v tmux > /dev/null; then
        warn "tmux is missing — ccc's window runs in it: $(tmux_hint)"
        [ "$FORCE" = 1 ] || die "install tmux, then run this again"
    fi
    uv=$(command -v uv || true)
    [ -n "$uv" ] || [ ! -x "$HOME/.local/bin/uv" ] || uv=$HOME/.local/bin/uv
    if [ -z "$uv" ]; then
        ask "uv (https://docs.astral.sh/uv/) isn't here. Install it into ~/.local/bin?" || die "nothing done"
        printf '    $ curl -LsSf https://astral.sh/uv/install.sh | sh\n'
        if [ "$DRY" = 0 ]; then
            curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh
        fi
        uv=$HOME/.local/bin/uv
    fi
    ask "Install ccc-tui with uv?" || die "nothing done"
    # uv brings a Python 3.12+ of its own when the system has none.
    run "$uv" tool install --force --python '>=3.12' "$CCC_TUI_SPEC"
    bin=$HOME/.local/bin
    [ "$DRY" = 1 ] || bin=$("$uv" tool dir --bin 2> /dev/null || echo "$bin")
    if [ "$SYSTEMD" = 1 ]; then
        run "$bin/ccc" setup
    else
        run "$bin/ccc" setup --no-systemd
    fi
    case ":$PATH:" in
        *":$bin:"*) ;;
        *) warn "$bin is not on your PATH: add it (e.g. in ~/.profile: export PATH=\"$bin:\$PATH\"), or run $bin/ccc" ;;
    esac
}

# The packages bring the units in /usr/lib/systemd/user; they are turned on per user.
enable_services() {
    [ "$SYSTEMD" = 1 ] || return 0
    if ! systemctl --user show-environment > /dev/null 2>&1; then
        warn "no systemd --user session here (ssh as root? su?): as your user, run: systemctl --user enable --now ccc ccc-tui"
        return 0
    fi
    ask "Turn on ccc's services for you (systemctl --user enable --now ccc ccc-tui)?" || return 0
    run systemctl --user enable --now ccc ccc-tui
}

main() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --yes|-y) YES=1 ;;
            --uv) UV=1 ;;
            --dry-run) DRY=1 ;;
            --force) FORCE=1 ;;
            -h|--help) sed -n '2,25p' "$0" 2> /dev/null || echo "see https://github.com/Icenux/ccc_TUI"; exit 0 ;;
            *) die "unknown option: $1 (--yes, --uv, --dry-run, --force, --help)" ;;
        esac
        shift
    done
    [ "$(uname -s)" = Linux ] || die "ccc runs on Linux (with systemd --user)"
    [ "$(id -u)" != 0 ] || [ "$FORCE" = 1 ] || die "run it as your user, not root: it asks for sudo where it needs it"
    command -v curl > /dev/null || die "curl is needed"

    distro
    choose
    check_systemd
    [ "$DRY" = 0 ] || say "dry run: nothing is changed"
    say "System: $(printf "%s %s" "${DISTRO_IDS:-unknown}" "$DISTRO_VERSION" | tr -s " "); installing with: $METHOD"
    command -v claude > /dev/null ||
        warn "Claude Code ('claude') isn't on your PATH — install it and log in before you queue prompts (https://code.claude.com)"
    if [ "$METHOD" = uv ] && ! python_ok; then
        say "No Python 3.12+ here: uv brings its own."
    fi

    case "$METHOD" in
        apt) install_apt; enable_services ;;
        pacman) install_pacman; enable_services ;;
        rpm-dnf) install_rpm /etc/yum.repos.d; enable_services ;;
        rpm-zypper) install_rpm /etc/zypp/repos.d; enable_services ;;
        uv) install_uv ;;
    esac
    say "Done. Open ccc: ccc"
    if [ "$SYSTEMD" = 1 ] && [ "$(loginctl show-user "$(id -un)" -p Linger --value 2> /dev/null || echo no)" != yes ]; then
        say "So it keeps running after you log out: loginctl enable-linger $(id -un)"
    fi
}

main "$@"
