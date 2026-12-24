#!/bin/bash
# Builds Goldwing for Linux: one AppImage, and the source that goes beside it.
#
#   sudo tools/linux/build_app.sh WORK DOWNLOADS
#
# WORK is a folder with 5 GB free, on a disk of Linux's own. DOWNLOADS holds the
# files named under GIVEN below, and the engine and its source from
# build_engine.sh. The rest is fetched and checked against the hashes in app/.
#
# The commit that is checked out is what gets built. What is not committed is
# left out, and this says so.
#
# What comes out, in WORK/out:
#   GoldwingMediaPlayer-<version>-Linux-x86_64.AppImage   and its .sha256
#   GoldwingMediaPlayer-<version>-Linux-source.tar
#
# It works inside a folder with Ubuntu 22.04 in it, so that the program runs on
# that and on everything newer. Nothing is installed on the Linux it runs on.
set -euo pipefail

BASE=ubuntu-base-22.04.5-base-amd64.tar.gz
PYTHON=cpython-3.12.16+20261215-x86_64-unknown-linux-gnu-install_only.tar.gz
ENGINE=goldwing-engine-3.0.24-linux-x86_64
# hash, name. The addresses are in README.md.
GIVEN="
242cd8898b33ea806ef5f13b1076ed7c76f9f989d18384452f7166692438ff1a  $BASE
bcf13b51a5db1de95ae4e72498c0d46f14dd79a7fee55b58cb7f4166687b9093  $PYTHON
ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0  appimagetool-x86_64.AppImage
2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d  runtime-x86_64
"
# Ubuntu's packages as they were on this day, from Ubuntu's own archive of days.
PACKAGES_OF=20261222T000000Z

HERE=$(cd "$(dirname "$0")" && pwd)

say() { printf '\n== %s  %s\n' "$(date +%H:%M:%S)" "$*"; }
die() { printf 'STOPPED: %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- outside

outside() {
    [ $# -eq 2 ] || die "usage: $0 WORK DOWNLOADS"
    [ "$(id -u)" = 0 ] || die "needs root, to go into the folder Ubuntu 22.04 is unpacked in"
    mkdir -p "$1"
    WORK=$(cd "$1" && pwd)
    DOWNLOADS=$(cd "$2" && pwd)
    ROOT=$WORK/root

    say "the files it starts from"
    (cd "$DOWNLOADS" && awk NF <<< "$GIVEN" | sha256sum -c)
    for file in "$ENGINE.tar.xz" "$ENGINE-source.tar" "$ENGINE.sha256"; do
        [ -e "$DOWNLOADS/$file" ] || die "$file is not in $DOWNLOADS. build_engine.sh makes it"
    done

    if [ ! -e "$ROOT/.unpacked" ]; then
        say "Ubuntu 22.04, in a folder"
        rm -rf "$ROOT"
        mkdir -p "$ROOT"
        tar -xzf "$DOWNLOADS/$BASE" -C "$ROOT" --numeric-owner
        touch "$ROOT/.unpacked"
    fi
    cp -L /etc/resolv.conf "$ROOT/etc/resolv.conf"
    [ -e "$ROOT/etc/ssl/certs/ca-certificates.crt" ] ||
        install -D -m 644 /etc/ssl/certs/ca-certificates.crt "$ROOT/etc/ssl/certs/ca-certificates.crt"

    rm -rf "$ROOT/given" "$ROOT/out"
    mkdir -p "$ROOT/given" "$ROOT/work" "$ROOT/out" "$WORK/out"
    for file in "$PYTHON" appimagetool-x86_64.AppImage runtime-x86_64 "$ENGINE.tar.xz" "$ENGINE-source.tar" "$ENGINE.sha256"; do
        cp "$DOWNLOADS/$file" "$ROOT/given/"
    done
    cp "$HERE/build_app.sh" "$ROOT/given/"
    # The source of the AppImage runtime, if somebody has fetched it already.
    awk '!/^#/ && NF { print $2 }' "$HERE/app/runtime-sources.sha256" | while read -r file; do
        [ ! -e "$DOWNLOADS/$file" ] || cp "$DOWNLOADS/$file" "$ROOT/given/"
    done

    # The commit, as git keeps it. The checkout belongs to somebody, and git asks
    # root to say that this is all right.
    local repo settings
    repo=$(cd "$HERE/../.." && pwd)
    settings=$(mktemp)
    printf '[safe]\n\tdirectory = *\n' > "$settings"
    [ -z "$(GIT_CONFIG_GLOBAL=$settings git -C "$repo" status --porcelain)" ] ||
        printf '      what is not committed in %s is not built\n' "$repo"
    GIT_CONFIG_GLOBAL=$settings git -C "$repo" bundle create -q "$ROOT/given/goldwing.bundle" HEAD
    rm -f "$settings"

    unshare --mount --uts --fork bash -c '
        set -e
        hostname goldwing-package
        mount --make-rprivate /
        mount -t proc proc "$1/proc"
        mount --rbind /dev "$1/dev"
        mount -t sysfs -o ro sysfs "$1/sys"
        exec chroot "$1" /usr/bin/env -i HOME=/root PATH=/usr/sbin:/usr/bin:/sbin:/bin \
            LANG=C.UTF-8 LC_ALL=C.UTF-8 TZ=UTC DEBIAN_FRONTEND=noninteractive \
            bash /given/build_app.sh --inside
    ' _ "$ROOT"

    cp "$ROOT/out/"* "$WORK/out/"
    say "done"
    ls -l "$WORK/out"
}

# ---------------------------------------------------------------- inside

PACKAGES=(
    ca-certificates git file binutils xz-utils dpkg-dev desktop-file-utils appstream
    # Packed, because a plain Ubuntu 26.04 has none of them. tools/linux_parts.py
    # has the same list, and the build stops when one is not in the program.
    libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0
    libxcb-util1 libxcb-xkb1 libxkbcommon0 libxkbcommon-x11-0
    # Not packed. Qt has to load here, to be asked where its parts are.
    libglib2.0-0 libdbus-1-3 libzstd1 libfontconfig1 libfreetype6 libegl1 libgl1
    libx11-6 libx11-xcb1 libxcb1 libxcb-randr0 libxcb-render0 libxcb-shape0 libxcb-shm0
    libxcb-sync1 libxcb-xfixes0 libwayland-client0 libwayland-cursor0
)

inside_packages() {
    [ "$(cat /work/.packages 2>/dev/null)" != "$PACKAGES_OF ${PACKAGES[*]}" ] || return 0
    say "Ubuntu's packages as of $PACKAGES_OF"
    local archive=https://snapshot.ubuntu.com/ubuntu/$PACKAGES_OF kind
    for kind in deb deb-src; do
        printf "$kind %s %s main universe\n" \
            "$archive" jammy "$archive" jammy-updates "$archive" jammy-security
    done > /etc/apt/sources.list
    # What it fetches lands in folders that only root can read.
    echo 'APT::Sandbox::User "root";' > /etc/apt/apt.conf.d/90goldwing
    apt-get -qq update
    apt-get -qq -y -o Dpkg::Use-Pty=0 dist-upgrade > /work/packages.log
    apt-get -qq -y -o Dpkg::Use-Pty=0 install --no-install-recommends "${PACKAGES[@]}" >> /work/packages.log
    printf '%s' "$PACKAGES_OF ${PACKAGES[*]}" > /work/.packages
}

inside_python() {
    local wanted
    wanted=$(sha256sum "/given/$PYTHON" /work/goldwing/tools/linux/app/requirements.txt)
    [ "$(cat /work/.python 2>/dev/null)" != "$wanted" ] || return 0
    say "Python and Qt"
    rm -rf /work/python
    tar -xzf "/given/$PYTHON" -C /work
    /work/python/bin/python3 -m pip install --quiet --disable-pip-version-check --no-cache-dir \
        --root-user-action=ignore --no-deps --only-binary :all: --require-hashes \
        -r /work/goldwing/tools/linux/app/requirements.txt
    # Tables for whoever looks for a fault in Python. They are most of its size.
    find /work/python -name '*.so*' -type f -not -path '*/site-packages/*' -exec strip --strip-unneeded {} +
    printf '%s' "$wanted" > /work/.python
}

inside() {
    umask 022
    say "the source"
    inside_packages
    rm -rf /work/goldwing
    git -c advice.detachedHead=false clone -q /given/goldwing.bundle /work/goldwing
    git -C /work/goldwing log -1 --format='      %h %s'
    inside_python
    cd /work/goldwing
    say "the engine"
    /work/python/bin/python3 tools/fetch_vlc.py --zip "/given/$ENGINE.tar.xz"
    say "Goldwing"
    /work/python/bin/python3 tools/build_linux.py --downloads /given --out /out --source
}

if [ "${1:-}" = --inside ]; then inside; else outside "$@"; fi
