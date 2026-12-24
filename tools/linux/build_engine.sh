#!/bin/bash
# Builds the engine of Goldwing for Linux: libVLC, from VideoLAN's own source.
#
#   sudo tools/linux/build_engine.sh WORK DOWNLOADS
#
# WORK is a folder with 15 GB free, on a disk of Linux's own. DOWNLOADS holds
# the two files named under BASE and VLC below. The rest is fetched, unless it
# lies in DOWNLOADS/tarballs already: the source archive this script writes has
# all of it, so the engine can be built again when the addresses are gone.
#
# What comes out, in WORK/out:
#   goldwing-engine-3.0.24-linux-x86_64.tar.xz         the engine
#   goldwing-engine-3.0.24-linux-x86_64-source.tar     its source
#
# README.md beside this file says why each thing is the way it is.
set -euo pipefail

VLC_VERSION=3.0.24
VLC=vlc-$VLC_VERSION.tar.xz
VLC_SHA256=e7cab503d1d7d5849b89d2cf0e1ee60d0ef6d012407791b644b9cfc0cc225fdf
BASE=ubuntu-base-22.04.5-base-amd64.tar.gz
BASE_SHA256=242cd8898b33ea806ef5f13b1076ed7c76f9f989d18384452f7166692438ff1a
# Ubuntu's packages as they were on this day, from Ubuntu's own archive of days.
PACKAGES_OF=20261222T000000Z

NAME=goldwing-engine-$VLC_VERSION-linux-x86_64
# Where the engine thinks it is installed. libVLC falls back to this folder when
# it cannot find itself, so it must be one that no system has. Never /usr.
NOWHERE=/opt/goldwing-engine-none
# The date on every file in the engine. libVLC's list of plugins holds it.
DATE=2026-12-23T00:00:00Z

HERE=$(cd "$(dirname "$0")" && pwd)

say() { printf '\n== %s  %s\n' "$(date +%H:%M:%S)" "$*"; }
die() { printf 'STOPPED: %s\n' "$*" >&2; exit 1; }
words() { sed -e 's/#.*//' "$@" | awk 'NF { print $1 }'; }

# ---------------------------------------------------------------- outside

outside() {
    [ $# -eq 2 ] || die "usage: $0 WORK DOWNLOADS"
    [ "$(id -u)" = 0 ] || die "needs root, to go into the folder Ubuntu 22.04 is unpacked in"
    mkdir -p "$1"
    WORK=$(cd "$1" && pwd)
    DOWNLOADS=$(cd "$2" && pwd)
    ROOT=$WORK/root

    say "the two files it starts from"
    (cd "$DOWNLOADS" && printf '%s  %s\n' "$BASE_SHA256" "$BASE" "$VLC_SHA256" "$VLC" | sha256sum -c)

    if [ ! -e "$ROOT/.unpacked" ]; then
        say "Ubuntu 22.04, in a folder"
        rm -rf "$ROOT"
        mkdir -p "$ROOT"
        tar -xzf "$DOWNLOADS/$BASE" -C "$ROOT" --numeric-owner
        touch "$ROOT/.unpacked"
    fi
    cp -L /etc/resolv.conf "$ROOT/etc/resolv.conf"
    # The bare Ubuntu has no list of who signs web addresses. It gets its own
    # with the first package.
    [ -e "$ROOT/etc/ssl/certs/ca-certificates.crt" ] ||
        install -D -m 644 /etc/ssl/certs/ca-certificates.crt "$ROOT/etc/ssl/certs/ca-certificates.crt"

    rm -rf "$ROOT/recipe"
    mkdir -p "$ROOT/recipe" "$ROOT/given/tarballs" "$ROOT/work" "$ROOT/out" "$WORK/out"
    cp -a "$HERE/." "$ROOT/recipe/"
    cp -a "$DOWNLOADS/$VLC" "$ROOT/given/"
    [ ! -d "$DOWNLOADS/tarballs" ] || cp -a "$DOWNLOADS/tarballs/." "$ROOT/given/tarballs/"

    # Its own set of mounts and its own machine name: both are gone afterwards,
    # and VLC writes the machine's name into itself.
    unshare --mount --uts --fork bash -c '
        set -e
        hostname goldwing-engine
        mount --make-rprivate /
        mount -t proc proc "$1/proc"
        mount --rbind /dev "$1/dev"
        mount -t sysfs -o ro sysfs "$1/sys"
        exec chroot "$1" /usr/bin/env -i HOME=/root PATH=/usr/sbin:/usr/bin:/sbin:/bin \
            LANG=C.UTF-8 LC_ALL=C.UTF-8 TZ=UTC DEBIAN_FRONTEND=noninteractive \
            JOBS="$2" bash /recipe/build_engine.sh --inside
    ' _ "$ROOT" "${JOBS:-$(nproc)}"

    cp "$ROOT/out/"* "$WORK/out/"
    rm -rf "$WORK/trial"
    cp -r "$ROOT/work/trial" "$WORK/trial"
    say "done"
    ls -l "$WORK/out"
}

# ---------------------------------------------------------------- inside

SOURCE=/work/vlc-$VLC_VERSION
CONTRIB=$SOURCE/contrib/x86_64-linux-gnu
STAGE=/work/stage
ENGINE=/work/$NAME

# Compilers, tools, and the libraries that come from the system on a person's
# computer: those are linked to and never packed. No other library's -dev
# package may be here, because VideoLAN's recipes leave out what they find.
PACKAGES=(
    ca-certificates curl git patch unzip xz-utils zstd bzip2 file python3
    gcc g++ make autoconf automake libtool autopoint gettext pkg-config
    cmake meson ninja-build nasm bison flex gperf patchelf binutils
    libasound2-dev libpulse-dev
    libxcb1-dev libxcb-shm0-dev libxcb-composite0-dev libxcb-randr0-dev
    x11proto-dev libx11-dev libgl-dev libegl-dev
    libfontconfig-dev libfreetype-dev zlib1g-dev
    linux-libc-dev
)

# A folder that holds half a build is gone on with, which saves an hour. One
# from another recipe is not: the engine would lack what the new one changes,
# and the source beside it would claim it.
inside_same_recipe() {
    local now
    now=$(cd /recipe && sha256sum build_engine.sh patches/* engine/libraries.allow engine/tarballs.sha256 | sha256sum)
    [ -e /work/.recipe ] || printf '%s\n' "$now" > /work/.recipe
    [ "$(cat /work/.recipe)" = "$now" ] || die "the recipe has changed since this folder was begun: start with an empty WORK"
}

inside_packages() {
    [ ! -e /work/.packages ] || return 0
    say "Ubuntu's packages as of $PACKAGES_OF"
    local archive=https://snapshot.ubuntu.com/ubuntu/$PACKAGES_OF
    printf 'deb %s %s main universe\n' \
        "$archive" jammy "$archive" jammy-updates "$archive" jammy-security > /etc/apt/sources.list
    apt-get -qq update
    apt-get -qq -y -o Dpkg::Use-Pty=0 dist-upgrade > /work/packages.log
    apt-get -qq -y -o Dpkg::Use-Pty=0 install --no-install-recommends "${PACKAGES[@]}" >> /work/packages.log
    dpkg-query -W -f '${Package} ${Version}\n' > /work/BUILT-WITH.txt
    touch /work/.packages
}

inside_source() {
    [ ! -e /work/.source ] || return 0
    say "VLC $VLC_VERSION and what is changed in it"
    rm -rf "$SOURCE"
    tar -xJf "/given/$VLC" -C /work --no-same-owner
    cd "$SOURCE"
    patch -fp1 < /recipe/patches/vlc-$VLC_VERSION-no-dvd-names.patch
    patch -fp1 < /recipe/patches/vlc-$VLC_VERSION-own-plugins-only.patch

    # libbluray is unpacked and built by VideoLAN's recipe. Ours go in right
    # after the unpacking, and the parts that need Java or are programs stay out.
    cp /recipe/patches/libbluray-1.4.1-*.patch contrib/src/bluray/
    python3 - <<'PYTHON'
import pathlib

def swap(recipe, old, new):
    path = pathlib.Path("contrib/src", recipe, "rules.mak")
    text = path.read_text()
    assert text.count(old) == 1, (recipe, old)
    path.write_text(text.replace(old, new))

swap("bluray", "\t$(UNPACK)\n\t$(MOVE)\n",
     "\t$(UNPACK)\n\t$(APPLY) $(SRC)/bluray/libbluray-1.4.1-loads-nothing.patch\n"
     "\t$(APPLY) $(SRC)/bluray/libbluray-1.4.1-play-after-pause.patch\n\t$(MOVE)\n")
swap("bluray", "BLURAY_CONF = -Dfreetype=enabled -Dlibxml2=enabled\n",
     "BLURAY_CONF = -Dfreetype=enabled -Dlibxml2=enabled -Dbdj_jar=disabled -Denable_tools=false\n")
# FFmpeg takes in what it finds on the computer it is built on, and some of that
# it loads by itself later: a graphics card's driver, for one. It gets zlib and
# the libraries VideoLAN names, and looks for no others.
swap("ffmpeg", "\t--disable-libvpx \\\n", "\t--disable-libvpx \\\n\t--disable-autodetect --enable-zlib \\\n")
# libpng is on the system, because freetype's headers bring it. We build our own,
# and the libraries that use it have to wait for that one.
swap("png", "PKGS_FOUND += png\n", "PKGS_FOUND +=\n")
# AMD's headers are only for a graphics card's driver.
swap("amf", "ifdef HAVE_LINUX\n", "ifdef HAVE_LINUX_AND_AMD\n")
PYTHON
    touch /work/.source
}

inside_contribs() {
    [ ! -e /work/.contribs ] || return 0
    say "the libraries VLC is built with"
    local enable
    enable=$(words /recipe/engine/libraries.allow | sed 's/^/--enable-/')
    mkdir -p "$SOURCE/contrib/tarballs" "$SOURCE/contrib/goldwing"
    cp -an /given/tarballs/. "$SOURCE/contrib/tarballs/"
    cd "$SOURCE/contrib/goldwing"
    # "all" off, then the ones we name. What VideoLAN adds in a later version
    # does not come in by itself. No network, and nothing that writes a stream.
    # shellcheck disable=SC2086
    ../bootstrap --build=x86_64-linux-gnu --host=x86_64-linux-gnu --prefix="$CONTRIB" \
        --disable-net --disable-sout --disable-all $enable > /work/contribs.log
    make list | tee /work/contribs.list

    # What gets built has to be the list and nothing but the list.
    diff <(words /recipe/engine/libraries.allow | sort) \
         <(sed -n '/^To-be-built packages:/,$p' /work/contribs.list | tail -n +2 | tr -s ' ' '\n' | awk NF | sort) ||
        die "the libraries to be built are not the ones in engine/libraries.allow"

    # Each is checked against the hash in VLC's own source here, and against
    # ours below.
    make fetch >> /work/contribs.log 2>&1 || { tail -40 /work/contribs.log; die "a download failed"; }
    inside_check_tarballs
    make -j"$JOBS" >> /work/contribs.log 2>&1 || { tail -80 /work/contribs.log; die "a library did not build"; }
    touch /work/.contribs
}

inside_check_tarballs() {
    cd "$SOURCE/contrib/tarballs"
    if [ -e /recipe/engine/tarballs.sha256 ]; then
        diff <(words /recipe/engine/tarballs.sha256 | sort) <(sha256sum -- * | awk '{ print $1 }' | sort) ||
            die "the fetched files are not the ones in engine/tarballs.sha256"
    else
        sha256sum -- * > /out/tarballs.sha256
        printf 'engine/tarballs.sha256 is missing: wrote /out/tarballs.sha256\n'
    fi
    cd - > /dev/null
}

inside_vlc() {
    [ ! -e /work/.vlc ] || return 0
    say "VLC itself"
    # VLC writes the line it was configured with into the program. The names of
    # what must never be in it go in through a file, not through that line.
    cat > /work/config.site <<'SITE'
enable_dvdread=no
enable_dvdnav=no
SITE
    cd "$SOURCE"
    rm -rf goldwing && mkdir goldwing && cd goldwing
    CONFIG_SITE=/work/config.site VLC_COMPILE_BY=goldwing VLC_COMPILE_HOST=goldwing-engine \
    ../configure --prefix="$NOWHERE" --with-contrib="$CONTRIB" --build=x86_64-linux-gnu \
        --disable-debug --disable-nls --disable-static --enable-optimizations \
        --disable-sout --disable-vlm --disable-lua --disable-vlc --disable-qt --disable-skins2 \
        --disable-ncurses --disable-lirc --without-kde-solid \
        --disable-update-check --disable-addonmanagermodules --disable-gnutls --disable-libgcrypt \
        --disable-secret --disable-kwallet --disable-taglib --disable-notify \
        --disable-libcddb --disable-archive --disable-live555 --disable-realrtsp --disable-v4l2 \
        --disable-dc1394 --disable-dv1394 --disable-linsys --disable-decklink --disable-screen \
        --disable-smbclient --disable-dsm --disable-sftp --disable-nfs --disable-vnc --disable-freerdp \
        --disable-srt --disable-librist --disable-chromaprint --disable-chromecast \
        --disable-avahi --disable-udev --disable-mtp --disable-upnp --disable-microdns \
        --disable-gst-decode --disable-aribb25 --disable-zvbi --disable-crystalhd \
        --disable-libva --disable-vdpau --disable-wayland --disable-xvideo --disable-gles2 \
        --disable-aa --disable-caca --disable-oss --disable-jack --disable-sndio \
        --disable-gme --disable-sid --disable-mod --disable-mpc --disable-fluidsynth --disable-fluidlite \
        --disable-goom --disable-projectm --disable-vsxu --disable-svg --disable-svgdec \
        --disable-sdl-image --disable-bpg --disable-soxr --disable-spatialaudio --disable-postproc \
        --disable-tiger --disable-telx --disable-a52 --disable-dca --disable-libmpeg2 --disable-aom \
        --disable-vpx --disable-x262 --disable-x264 --disable-x265 --disable-x26410b \
        --disable-twolame --disable-fdkaac --disable-shine --disable-opencv --disable-vpl --disable-mmal \
        --enable-bluray --enable-merge-ffmpeg --enable-avcodec --enable-avformat --enable-swscale --enable-mad --enable-mpg123 \
        --enable-faad --enable-flac --enable-vorbis --enable-theora --enable-speex --enable-opus \
        --enable-ogg --enable-oggspots --enable-matroska --enable-dav1d --enable-png --enable-jpeg \
        --enable-kate --enable-libass --enable-libxml2 --enable-samplerate --enable-libplacebo \
        --enable-freetype --enable-fribidi --enable-harfbuzz --enable-fontconfig \
        --enable-xcb --enable-pulse --enable-alsa --disable-dbus > /work/vlc.log 2>&1 ||
        { tail -40 /work/vlc.log; die "configure stopped"; }
    # noinst_DATA is only the list of plugins of the folder it is built in. That is
    # made through VLC_PLUGIN_PATH, which this engine does not read.
    make -j"$JOBS" noinst_DATA= >> /work/vlc.log 2>&1 || { tail -80 /work/vlc.log; die "VLC did not build"; }
    rm -rf "$STAGE"
    make install noinst_DATA= DESTDIR="$STAGE" >> /work/vlc.log 2>&1 || { tail -40 /work/vlc.log; die "VLC did not install"; }
    touch /work/.vlc
}

# For prove_engine.sh, and never packed: the Blu-ray plugin with libbluray as
# VideoLAN wrote it. The stand-ins have to trip this one.
inside_trial() {
    [ ! -e /work/trial/liblibbluray_plugin.so ] || return 0
    say "the unchanged Blu-ray plugin, for the trial"
    local dir=/work/unchanged
    rm -rf "$dir" /work/trial
    mkdir -p "$dir" /work/trial
    tar -xJf "$SOURCE"/contrib/tarballs/libbluray-1.4.1.tar.xz -C "$dir" --no-same-owner
    export PKG_CONFIG_PATH=$CONTRIB/lib/pkgconfig
    meson setup "$dir/build" "$dir/libbluray-1.4.1" --default-library static --prefix "$dir/lib" -Dlibdir=lib \
        -Dbuildtype=debugoptimized -Dfreetype=enabled -Dlibxml2=enabled -Dfontconfig=enabled \
        -Dbdj_jar=disabled -Denable_tools=false > /work/trial.log 2>&1
    ninja -C "$dir/build" -j "$JOBS" install >> /work/trial.log 2>&1 || { tail -30 /work/trial.log; die "libbluray did not build"; }
    # VLC's own part of the plugin is the very object that is in the engine.
    # shellcheck disable=SC2046
    gcc -shared -o /work/trial/liblibbluray_plugin.so -Wl,-Bsymbolic -Wl,-z,defs \
        "$SOURCE/goldwing/modules/access/.libs/liblibbluray_plugin_la-bluray.o" \
        -L"$dir/lib/lib" -L"$CONTRIB/lib" -L"$STAGE$NOWHERE/lib" -lvlccore \
        $(PKG_CONFIG_PATH=$dir/lib/lib/pkgconfig:$PKG_CONFIG_PATH pkg-config --static --libs libbluray) \
        "$SOURCE/goldwing/compat/.libs/libcompat.a" >> /work/trial.log 2>&1 ||
        { tail -30 /work/trial.log; die "the unchanged plugin did not build"; }
    grep -aq libmmbd /work/trial/liblibbluray_plugin.so || die "the unchanged plugin is not unchanged"
    strip --strip-unneeded /work/trial/liblibbluray_plugin.so
    patchelf --force-rpath --set-rpath '$ORIGIN/../..:$ORIGIN/../../..' /work/trial/liblibbluray_plugin.so
    touch -d "$DATE" /work/trial/liblibbluray_plugin.so
}

inside_pack() {
    say "the engine's folder"
    local from=$STAGE$NOWHERE/lib to=$ENGINE/vlc/lib plugin name

    # Every plugin that was built is on one of two lists: it goes in, or it
    # stays out for a reason. One that is on neither stops the build. So does
    # one that should be there and was not built.
    words /recipe/engine/plugins.allow | sort > /work/allow
    words /recipe/engine/plugins.left-out | sort > /work/left-out
    (cd "$from/vlc/plugins" && find . -name '*.so' | sed 's|^\./||; s|/lib|/|; s|_plugin\.so$||') | sort > /work/built
    [ -z "$(comm -12 /work/allow /work/left-out)" ] || die "a plugin is on both lists"
    [ -z "$(sort -m /work/allow /work/left-out | comm -13 - /work/built)" ] ||
        die "a plugin nobody has looked at: $(sort -m /work/allow /work/left-out | comm -13 - /work/built | tr '\n' ' ')"
    [ -z "$(comm -23 /work/allow /work/built)" ] ||
        die "a plugin that should be there was not built: $(comm -23 /work/allow /work/built | tr '\n' ' ')"

    rm -rf "$ENGINE"
    mkdir -p "$to/vlc/plugins" "$ENGINE/tools"
    # Only the names the loader asks for. No links, and no names for compilers.
    cp -L "$from/libvlc.so.5" "$from/libvlccore.so.9" "$to/"
    cp -L "$from/vlc/libvlc_pulse.so.0" "$from/vlc/libvlc_xcb_events.so.0" "$to/vlc/"
    while read -r plugin; do
        name=${plugin%/*}/lib${plugin#*/}_plugin.so
        mkdir -p "$to/vlc/plugins/${plugin%/*}"
        cp -L "$from/vlc/plugins/$name" "$to/vlc/plugins/$name"
    done < /work/allow
    cp -L "$from/vlc/vlc-cache-gen" "$ENGINE/tools/"

    # Where each file looks for the others: beside itself. By RPATH and not by
    # RUNPATH, because only RPATH is asked before LD_LIBRARY_PATH. With RUNPATH
    # a system's own libvlc_pulse.so.0 could still be pulled in.
    find "$ENGINE" -type f -exec strip --strip-unneeded {} +
    patchelf --force-rpath --set-rpath '$ORIGIN' "$to/libvlc.so.5"
    patchelf --remove-rpath "$to/libvlccore.so.9"
    patchelf --force-rpath --set-rpath '$ORIGIN/..' "$to/vlc/libvlc_pulse.so.0" "$to/vlc/libvlc_xcb_events.so.0"
    find "$to/vlc/plugins" -name '*.so' -exec \
        patchelf --force-rpath --set-rpath '$ORIGIN/../..:$ORIGIN/../../..' {} +
    patchelf --force-rpath --set-rpath '$ORIGIN/../vlc/lib' "$ENGINE/tools/vlc-cache-gen"

    # The terms, and what is in it.
    mkdir -p "$ENGINE/doc"
    cp "$SOURCE/COPYING" "$SOURCE/COPYING.LIB" "$SOURCE/AUTHORS" "$ENGINE/doc/"
    cp /recipe/patches/*.patch "$ENGINE/doc/"
    cp /work/allow "$ENGINE/doc/PLUGINS.txt"
    cp /work/BUILT-WITH.txt "$ENGINE/doc/"
    [ ! -e /recipe/engine/PARTS.md ] || cp /recipe/engine/PARTS.md "$ENGINE/doc/"

    find "$ENGINE" -type d -exec chmod 755 {} +
    find "$ENGINE" -type f -exec chmod 644 {} +
    # Shared libraries are read, not started. This one is started.
    chmod 755 "$ENGINE/tools/vlc-cache-gen"
    chown -R 0:0 "$ENGINE"
    find "$ENGINE" -exec touch -h -d "$DATE" {} +

    # Last of all, the list of plugins. It holds the size and the date of each,
    # and one that does not match is opened again at every start.
    "$ENGINE/tools/vlc-cache-gen" "$to/vlc/plugins"
    chmod 644 "$to/vlc/plugins/plugins.dat"
    find "$ENGINE" -exec touch -h -d "$DATE" {} +
    [ -s "$to/vlc/plugins/plugins.dat" ] || die "no plugins.dat"

    say "packing"
    cd /work
    rm -f /out/"$NAME".tar.xz
    tar --sort=name --numeric-owner --owner=0 --group=0 -cf - "$NAME" | xz -9 -T1 > "/out/$NAME.tar.xz"
}

# Everything a person needs to build the same engine: what was fetched, as it
# was fetched, what was changed, and this script. As one tar, because nearly
# all in it is packed already.
inside_source_archive() {
    say "the source, as one archive"
    local dir=/work/$NAME-source
    rm -rf "$dir"
    mkdir -p "$dir/downloads/tarballs"
    cp -a "/given/$VLC" "$dir/downloads/"
    cp -a "$SOURCE/contrib/tarballs/." "$dir/downloads/tarballs/"
    cp -a /recipe "$dir/recipe"
    cp /recipe/engine/SOURCE-README.txt "$dir/README.txt"
    cp /work/BUILT-WITH.txt "$dir/"
    (cd "$dir/downloads" && find . -type f | sed 's|^\./||' | sort | xargs sha256sum) > "$dir/SHA256SUMS"
    find "$dir" -type d -exec chmod 755 {} +
    find "$dir" -type f -exec chmod u=rw,go=r {} +
    chmod 755 "$dir/recipe/"*.sh
    find "$dir" -exec touch -h -d "$DATE" {} +
    cd /work
    tar --sort=name --numeric-owner --owner=0 --group=0 -cf "/out/$NAME-source.tar" "$NAME-source"
}

inside() {
    JOBS=${JOBS:-2}
    umask 022
    # The compiler writes this day into the program, and not the day it is.
    SOURCE_DATE_EPOCH=$(date -d "$DATE" +%s)
    export SOURCE_DATE_EPOCH
    inside_same_recipe
    inside_packages
    inside_source
    inside_contribs
    inside_vlc
    inside_trial
    inside_pack
    inside_source_archive
    (cd /out && sha256sum "$NAME.tar.xz" "$NAME-source.tar" > "$NAME.sha256")
}

if [ "${1:-}" = --inside ]; then inside; else outside "$@"; fi
