# The RPM for Fedora and openSUSE, built by packaging/package-rpm.sh from the tree packaging/build-rpm.sh makes
# (dist/ccc-rpm) and the files in packaging/files. Not nfpm (which makes the .deb and the Arch package): only rpmbuild
# has file triggers, and the virtualenv must be rebuilt after a python3 upgrade.
#   rpmbuild -bb --define "ccc_version X.Y.Z" --define "ccc_root $PWD" packaging/rpm/ccc.spec
%global debug_package %{nil}
%global __brp_python_bytecompile %{nil}
%global __python_requires %{nil}
%global __requires_exclude_from ^/usr/lib/ccc/.*$
%global __provides_exclude_from ^/usr/lib/ccc/.*$
%global _build_id_links none

Name:           ccc
Version:        %{ccc_version}
Release:        1
Summary:        Prompt queue and auto-continue TUI for Claude Code
License:        LicenseRef-Unspecified
URL:            https://github.com/Icenux/ccc_TUI
BuildArch:      noarch
Requires:       python3 >= 3.12
Requires:       tmux
Requires:       systemd
Recommends:     git

%description
Terminal home for Claude Code work: runs queued prompts, keeps conversations alive and watches usage limits;
a daemon and a TUI as systemd user services, optionally an API for the Android app.

%install
r=%{ccc_root}
install -d %{buildroot}/usr/lib/ccc %{buildroot}/usr/bin %{buildroot}/usr/lib/systemd/user %{buildroot}/usr/share/applications
cp -a $r/dist/ccc-rpm/. %{buildroot}/usr/lib/ccc/
install -m 755 $r/packaging/files/rpm-setup.sh %{buildroot}/usr/lib/ccc/rpm-setup.sh
install -m 644 $r/packaging/files/install-kind.rpm %{buildroot}/usr/lib/ccc/install-kind
install -m 644 $r/packaging/files/icenux.repo %{buildroot}/usr/lib/ccc/icenux.repo
install -m 644 $r/packaging/files/icenux.asc %{buildroot}/usr/lib/ccc/icenux.asc
install -m 644 $r/packaging/signing-key.asc %{buildroot}/usr/lib/ccc/icenux-ccc.asc
install -m 755 $r/packaging/files/ccc %{buildroot}/usr/bin/ccc
install -m 755 $r/packaging/files/ccc-daemon %{buildroot}/usr/bin/ccc-daemon
for unit in ccc.service ccc-tui.service ccc-api.service; do
    install -m 644 $r/packaging/files/$unit %{buildroot}/usr/lib/systemd/user/$unit
done
install -m 644 $r/packaging/files/ccc.desktop %{buildroot}/usr/share/applications/ccc.desktop
for size in 16 32 48 64 128 256 512; do
    install -Dm 644 $r/src/ccc/icons/ccc-$size.png %{buildroot}/usr/share/icons/hicolor/${size}x${size}/apps/ccc.png
done
install -Dm 644 $r/src/ccc/icons/ccc.svg %{buildroot}/usr/share/icons/hicolor/scalable/apps/ccc.svg

%post
/usr/lib/ccc/rpm-setup.sh || :
# The Icenux package source (dnf: /etc/yum.repos.d, zypper: /etc/zypp/repos.d), so later versions arrive with the
# system update. It is shared by the Icenux applications, so it is not a file of this package: written when missing.
# Its key RPM-GPG-KEY-icenux (the repository's metadata) may be another application's (with its own key in it): only
# written when missing; ccc's own key (the packages' signature) is ccc's file, and the source is made to name it.
for repos in /etc/yum.repos.d /etc/zypp/repos.d; do
    [ -d "$repos" ] || continue
    install -d /etc/pki/rpm-gpg
    [ -e /etc/pki/rpm-gpg/RPM-GPG-KEY-icenux ] || install -m 644 /usr/lib/ccc/icenux.asc /etc/pki/rpm-gpg/RPM-GPG-KEY-icenux
    install -m 644 /usr/lib/ccc/icenux-ccc.asc /etc/pki/rpm-gpg/RPM-GPG-KEY-icenux-ccc
    if [ ! -e "$repos/icenux.repo" ]; then
        install -m 644 /usr/lib/ccc/icenux.repo "$repos/icenux.repo"
    elif ! grep -q 'RPM-GPG-KEY-icenux-ccc' "$repos/icenux.repo"; then
        sed -i 's#^gpgkey=.*#& file:///etc/pki/rpm-gpg/RPM-GPG-KEY-icenux-ccc#' "$repos/icenux.repo"
    fi
done
cat <<'MSG'

ccc is installed. As your user (not root), just run:
    ccc
It starts the daemon (systemctl --user enable --now ccc) and enables lingering by itself.
To start the TUI service as well, once: systemctl --user enable --now ccc-tui
(After an upgrade ccc restarts onto the new version by itself, within a minute.)

MSG

# A python3 upgrade breaks the virtualenv (its libraries are in lib/python3.X): rebuilt, only when it stopped working.
# Runs after each package that brings a /usr/bin/python3* (an install or an upgrade, not a reinstall).
%filetriggerin -- /usr/bin/python3
[ -x /usr/lib/ccc/rpm-setup.sh ] && /usr/lib/ccc/rpm-setup.sh --if-broken || :

%postun
# The virtualenv is built on the machine, so rpm doesn't know it: removed with the package (not on an upgrade).
if [ "$1" = 0 ]; then
    rm -rf /usr/lib/ccc/venv /usr/lib/ccc/venv.new /usr/lib/ccc/venv.old
    rm -f /etc/pki/rpm-gpg/RPM-GPG-KEY-icenux-ccc
    rmdir /usr/lib/ccc 2>/dev/null || :
fi

%files
/usr/lib/ccc
/usr/bin/ccc
/usr/bin/ccc-daemon
/usr/lib/systemd/user/ccc.service
/usr/lib/systemd/user/ccc-tui.service
/usr/lib/systemd/user/ccc-api.service
/usr/share/applications/ccc.desktop
/usr/share/icons/hicolor/*/apps/ccc.*
