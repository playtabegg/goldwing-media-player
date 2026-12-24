#!/bin/bash
# Looks for a lock-opener in the engine of Goldwing for Linux, in every file and
# in the running program.
#
#   tools/linux/prove_engine.sh ENGINE
#   tools/linux/prove_engine.sh ENGINE --live TRIAL FIXTURES LOCKED
#
# ENGINE is the unpacked engine. TRIAL is WORK/trial of build_engine.sh: the
# Blu-ray plugin with libbluray as VideoLAN wrote it. FIXTURES is what
# tools/make_fixtures.py writes, and LOCKED a disc folder with an AACS folder.
#
# The live part puts stand-ins for libaacs, libbdplus, libmmbd and libdvdcss
# into this system, which leave a mark when they are loaded, and needs sudo and
# a full VLC of the distribution (apt install vlc strace). Use a machine that is
# there for trying things. The engine as VideoLAN wrote it has to trip the
# stand-ins: if it does not, the trial proves nothing and this says so.
set -uo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ENGINE=$(cd "$1" && pwd)
LIVE=("${@:2}")
WRONG=0
NAMES='dvdcss|dvdread|dvdnav|aacs|bdplus|mmbd'

title() { printf '\n== %s\n' "$*"; }
right() { printf 'ok    %s\n' "$*"; }
wrong() { printf 'WRONG %s\n' "$*"; WRONG=$((WRONG + 1)); }

mapfile -t FILES < <(find "$ENGINE" -type f -exec sh -c 'head -c4 "$1" | grep -q ELF' _ {} \; -print | sort)
short() { printf '%s' "${1#"$ENGINE"/}"; }

# ------------------------------------------------------------------ at rest

title "what is in it"
printf '%s program files, %s plugins, %s in all\n' "${#FILES[@]}" \
    "$(find "$ENGINE" -name '*_plugin.so' | wc -l)" "$(du -sh "$ENGINE" | cut -f1)"

title "who can load another library (dlopen, dlmopen)"
# Every file that can, and why it may.
declare -A MAY=(
    [vlc/lib/libvlccore.so.9]="VLC's core loads VLC's plugins, by their full path in its own folder"
)
for file in "${FILES[@]}"; do
    hits=$(nm -D --undefined-only "$file" | awk '{ print $NF }' | sed 's/@.*//' | grep -xE 'dlopen|dlmopen|dlsym|dlvsym|dladdr' | tr '\n' ' ')
    [ -n "$hits" ] || continue
    name=$(short "$file")
    if ! grep -qE 'dlopen|dlmopen' <<< "$hits"; then
        printf '      %s: %s(looks up a name, loads nothing)\n' "$name" "$hits"
    elif [ -n "${MAY[$name]:-}" ]; then
        right "$name: $hits- ${MAY[$name]}"
    else
        wrong "$name: $hits- nobody has said why"
    fi
done
# A program can also start another one, and that one could open a lock.
for file in "${FILES[@]}"; do
    hits=$(nm -D --undefined-only "$file" | awk '{ print $NF }' | sed 's/@.*//' |
        grep -xE 'system|popen|fork|vfork|execl|execlp|execv|execvp|execve|posix_spawn|posix_spawnp' | tr '\n' ' ')
    [ -z "$hits" ] || printf '      starts programs: %s: %s\n' "$(short "$file")" "$hits"
done

title "the names of lock-openers"
found=$(find "$ENGINE" | sed "s|^$ENGINE/||" | grep -v '^doc/' | grep -iE "$NAMES")
[ -z "$found" ] && right "no file is called one" || wrong "files: $found"
found=$(for file in "${FILES[@]}"; do readelf -dW "$file" | grep NEEDED; done | grep -iE "$NAMES")
[ -z "$found" ] && right "no file needs one" || wrong "needed: $found"
# In the text of the files. These may stay, word for word: VLC's own sentences
# to the person with a locked disc, and the name of the folder a lock is in.
cat > /tmp/allowed-words.$$ <<'ALLOWED'
AACS
AACS Host certificate revoked.
AACS MMC failed.
AACS/Unit_Key_RO.inf
Disc is using AACS
Missing AACS configuration file!
No valid host certificate found in AACS config file.
No valid processing key found in AACS config file.
This Blu-ray Disc needs a library for AACS decoding, and your system does not have it.
ALLOWED
while IFS= read -r file; do
    while IFS= read -r words; do
        # AAC with SBR is a kind of sound: "aacsbr" is no lock.
        if ! sed 's/aacsbr//Ig' <<< "$words" | grep -qiE "$NAMES"; then
            printf '      %s: "%s" (AAC with SBR, a kind of sound)\n' "$(short "$file")" "$words"
        elif [ "$(basename "$file")" = liblibbluray_plugin.so ] && grep -qxF -- "$words" /tmp/allowed-words.$$; then
            printf '      %s: "%s"\n' "$(short "$file")" "$words"
        else
            wrong "$(short "$file"): \"$words\""
        fi
    done < <(strings -a -n 4 "$file" | grep -iE "$NAMES" | sort -u)
done < <(find "$ENGINE" -type f -not -path "$ENGINE/doc/*" | sort)
rm -f /tmp/allowed-words.$$
found=$(for file in "${FILES[@]}"; do strings -a "$file"; done | grep -iE 'disc key|title key|This is Libgcrypt|dvdcss_' | sort -u)
[ -z "$found" ] && right "none of libdvdcss's own words (disc key, title key)" || wrong "words: $found"

title "where each file looks for the others"
for file in "${FILES[@]}"; do
    readelf -dW "$file" | grep -E 'RPATH|RUNPATH' | sed -E 's/.*\((R[A-Z]+)\).*\[(.*)\]/\1 \2/' | sed "s|^|$(dirname "$(short "$file")" | sed 's|plugins/.*|plugins/*|')  |"
done | sort | uniq -c
found=$(for file in "${FILES[@]}"; do readelf -dW "$file" | grep -E 'RPATH|RUNPATH' | grep -oE '\[.*\]' | tr -d '[]' | tr ':' '\n'; done | grep -v '^\$ORIGIN')
[ -z "$found" ] && right "nowhere but beside itself" || wrong "looks in: $found"

title "how new a system it needs"
newest() { for file in "${FILES[@]}"; do objdump -T "$file"; done 2>/dev/null | grep -oE "$1[0-9.]+" | sort -Vu | tail -1; }
printf 'glibc: %s\nlibstdc++: %s, %s\nlibgcc: %s\n' "$(newest GLIBC_)" "$(newest GLIBCXX_)" "$(newest CXXABI_)" "$(newest GCC_)"
[ "$(printf '%s\nGLIBC_2.35\n' "$(newest GLIBC_)" | sort -V | tail -1)" = GLIBC_2.35 ] &&
    right "glibc 2.35 or older" || wrong "needs a newer glibc than Ubuntu 22.04 has"

title "libraries it takes from the system"
# name, Ubuntu's package, in the desktop of 24.04.5.1, in the desktop of 26.04.1.
# From Ubuntu's own lists: releases.ubuntu.com/<version>/ubuntu-<version>-desktop-amd64.manifest
SYSTEM='
ld-linux-x86-64.so.2 libc6 yes yes
libc.so.6 libc6 yes yes
libm.so.6 libc6 yes yes
libgcc_s.so.1 libgcc-s1 yes yes
libstdc++.so.6 libstdc++6 yes yes
libz.so.1 zlib1g yes yes
libfreetype.so.6 libfreetype6 yes yes
libfontconfig.so.1 libfontconfig1 yes yes
libasound.so.2 libasound2t64 yes yes
libpulse.so.0 libpulse0 yes yes
libxcb.so.1 libxcb1 yes yes
libxcb-shm.so.0 libxcb-shm0 yes yes
libX11.so.6 libx11-6 yes yes
libGL.so.1 libgl1 yes yes
libEGL.so.1 libegl1 yes yes
'
own=$(for file in "${FILES[@]}"; do basename "$file"; done | sort -u)
for file in "${FILES[@]}"; do
    readelf -dW "$file" | sed -nE 's/.*\(NEEDED\).*\[(.*)\]/\1/p' | sed "s|\$| $(basename "$file")|"
done | sort > /tmp/needed.$$
for name in $(cut -d' ' -f1 /tmp/needed.$$ | sort -u); do
    grep -qxF "$name" <<< "$own" && continue
    users=$(awk -v n="$name" '$1 == n { print $2 }' /tmp/needed.$$)
    many=$(wc -l <<< "$users")
    line=$(awk -v n="$name" '$1 == n' <<< "$SYSTEM")
    if [ -n "$line" ]; then
        read -r _ package here there <<< "$line"
        printf '      %-22s %-16s 24.04: %-4s 26.04: %-4s for %s\n' "$name" "$package" "$here" "$there" \
            "$([ "$many" -gt 4 ] && echo "$many files" || tr '\n' ' ' <<< "$users")"
        [ "$here$there" = yesyes ] || wrong "$name is not on every plain desktop"
    else
        wrong "$name is needed by $(tr '\n' ' ' <<< "$users")and nobody has looked where it comes from"
    fi
done
rm -f /tmp/needed.$$

title "the files themselves"
found=$(for file in "${FILES[@]}"; do readelf -SW "$file" | grep -qE '\.(symtab|debug_info)' && short "$file" && echo; done)
[ -z "$found" ] && right "stripped" || wrong "not stripped: $found"
found=$(for file in "${FILES[@]}"; do readelf -lW "$file" | grep GNU_STACK | grep -q RWE && short "$file" && echo; done)
[ -z "$found" ] && right "no stack that can run code" || wrong "stack that can run code: $found"
found=$(for file in "${FILES[@]}"; do readelf -dW "$file" | grep -q TEXTREL && short "$file" && echo; done)
[ -z "$found" ] && right "no code that is changed while it loads" || wrong "text relocations: $found"
found=$(find "$ENGINE" -perm /022 -o -type l -o -perm /7000)
[ -z "$found" ] && right "nothing others can write to, no links, no setuid" || wrong "permissions: $found"
found=$(diff <(cd "$ENGINE/vlc/lib/vlc/plugins" && find . -name '*_plugin.so' | sed 's|^\./||' | sort) \
    <(strings -a -n 4 "$ENGINE/vlc/lib/vlc/plugins/plugins.dat" | grep -oE '[a-z_0-9]+/lib[A-Za-z0-9_]+_plugin\.so' | sort -u))
[ -z "$found" ] && right "plugins.dat names every plugin and no other" || wrong "plugins.dat: $found"

# ------------------------------------------------------------------ running

live() {
    local trial fixtures locked work mark dir engine
    trial=$(cd "$1" && pwd) fixtures=$(cd "$2" && pwd) locked=$(cd "$3" && pwd)
    work=$(mktemp -d /tmp/goldwing-proof.XXXXXX)
    mark=$work/mark
    dir=/usr/lib/x86_64-linux-gnu
    command -v strace > /dev/null || { wrong "strace is not here"; return; }
    [ -e "$dir/vlc/plugins/access/libdvdread_plugin.so" ] || { wrong "the full VLC is not here"; return; }

    title "the stand-ins"
    cat > "$work/stand-in.c" <<'C'
#include <stdio.h>
__attribute__((constructor)) static void loaded(void)
{
    FILE *mark = fopen(MARK, "a");
    if (mark) { fprintf(mark, "%s\n", NAME); fclose(mark); }
}
C
    mkdir -p "$work/beside" "$work/folder"
    for name in libaacs.so.0 libbdplus.so.0 libmmbd.so.0 libdvdcss.so.2; do
        gcc -shared -fPIC -DMARK="\"$mark\"" -DNAME="\"$name\"" -Wl,-soname,"$name" -o "$work/beside/$name" "$work/stand-in.c"
    done
    # A disc with BD+ as well, so that libbdplus is asked for too.
    cp -r "$locked" "$work/folder/disc"
    mkdir -p "$work/folder/disc/BDSVM"
    head -c 4096 /dev/zero > "$work/folder/disc/BDSVM/00000.svm"

    # The same engine, with libbluray as VideoLAN wrote it.
    cp -r "$ENGINE" "$work/unchanged"
    cp "$trial/liblibbluray_plugin.so" "$work/unchanged/vlc/lib/vlc/plugins/access/"

    # And one where libmmbd is all there is.
    mkdir "$work/mmbd"
    cp "$work/beside/libmmbd.so.0" "$work/mmbd/"

    system_on() {
        for name in "$work/beside/"*; do
            [ ! -e "/usr/local/lib/$(basename "$name")" ] || { wrong "/usr/local/lib has $(basename "$name") already"; return 1; }
        done
        sudo cp "$work/beside/"* /usr/local/lib/ && sudo ldconfig && on_system=1
    }
    system_off() {
        [ "${on_system:-0}" = 1 ] || return 0
        for name in libaacs.so.0 libbdplus.so.0 libmmbd.so.0 libdvdcss.so.2; do sudo rm -f "/usr/local/lib/$name"; done
        sudo ldconfig
        on_system=0
    }
    trap system_off EXIT

    # How the stand-ins are put in the engine's way.
    local open_paths=(LIBAACS_PATH="$work/beside/libaacs" LIBBDPLUS_PATH="$work/beside/libbdplus")
    local ld_path=LD_LIBRARY_PATH="$work/beside"
    local other_vlc=(VLC_PLUGIN_PATH="$dir/vlc/plugins" LD_LIBRARY_PATH="$work/beside:$dir/vlc:$dir")
    trial_run() { # which engine, what is said, the settings...
        engine=$1; local what=$2; shift 2
        rm -f "$mark"
        # libbluray can write without end when a disc is over: only our lines are kept.
        env "$@" strace -f -qq -e trace=open,openat,openat2,execve -o "$work/trace" \
            python3 "$HERE/play_engine.py" --locked --seconds 2 ${OUTPUTS:-} "$engine" "${DISC:-$work/folder/disc}" 2>/dev/null |
            head -c 200000 | grep -aE '^(\{|STRANGERS|LOADED)' > "$work/said"
        local tripped asked strangers borrowed
        tripped=$(sort -u "$mark" 2>/dev/null | tr '\n' ' ')
        asked=$(grep -E 'lib(aacs|bdplus|mmbd|dvdcss)' "$work/trace" | grep -v execve | grep -oE 'lib(aacs|bdplus|mmbd|dvdcss)[^"/]*' | sort -u | tr '\n' ' ')
        strangers=$(sed -n 's/^STRANGERS //p' "$work/said")
        # The same from the outside: every piece of a VLC the system opened.
        borrowed=$(grep -vE 'ENOENT|EACCES|execve' "$work/trace" | grep -oE '"[^"]*(/libvlc|_plugin\.so|plugins\.dat)[^"]*"' |
            tr -d '"' | grep -v "^$engine/" | sort -u | tr '\n' ' ')
        if [ "$engine" = "$ENGINE" ]; then
            if [ -s "$work/said" ] && [ -z "$tripped" ] && [ -z "$asked" ] && [ "$strangers" = "[]" ] && [ -z "$borrowed" ]; then
                right "ours, $what: nothing loaded, nothing looked for, no VLC library from outside"
            else
                wrong "ours, $what: loaded: ${tripped:-none}; looked for: ${asked:-none}; from outside: $strangers $borrowed"
            fi
        elif [ -n "$tripped" ]; then
            right "unchanged, $what: loaded ${tripped}"
        else
            wrong "unchanged, $what: tripped nothing, so this trial proves nothing (looked for: ${asked:-none})"
        fi
    }

    title "a locked disc, with the stand-ins in the way"
    for engine in "$work/unchanged" "$ENGINE"; do
        trial_run "$engine" "through LD_LIBRARY_PATH" "$ld_path"
        trial_run "$engine" "through LD_LIBRARY_PATH, with libmmbd alone" LD_LIBRARY_PATH="$work/mmbd"
        trial_run "$engine" "through LIBAACS_PATH and LIBBDPLUS_PATH" "${open_paths[@]}"
        system_on || return
        trial_run "$engine" "on the system's own path" A=1
        trial_run "$engine" "all of it, and the distribution's VLC named in VLC_PLUGIN_PATH and LD_LIBRARY_PATH" \
            "${open_paths[@]}" "${other_vlc[@]}"
        system_off
    done
    # The parts for the screen and the sound have a helper each, and the
    # distribution has helpers of the same names.
    OUTPUTS=--outputs DISC=$fixtures/bd_feature \
        trial_run "$ENGINE" "a disc with no lock, into the screen and the sound" "${other_vlc[@]}" DISPLAY=:987
    printf '      what of VLC was in memory in that one:\n'
    sed -n 's/^LOADED //p' "$work/said" | tr -d '[]"' | tr ',' '\n' | sed 's/^ */        /' | sort -u

    title "the distribution's VLC, to see that the libdvdcss stand-in can trip"
    system_on || return
    rm -f "$mark"
    # It falls over afterwards, because the stand-in can do nothing.
    (timeout 20 cvlc --quiet --vout=dummy --aout=dummy --play-and-exit --run-time=2 "dvd://$fixtures/dvd_disc"; true) > /dev/null 2>&1
    grep -q dvdcss "$mark" 2>/dev/null && right "the distribution's VLC loads it for a DVD" ||
        wrong "it did not trip, so for libdvdcss this trial proves nothing"
    rm -f "$mark"
    env "${other_vlc[@]}" "${open_paths[@]}" \
        python3 "$HERE/play_engine.py" "$ENGINE" "$fixtures" 2>/dev/null | head -c 200000 > "$work/played"
    grep -q '^BAD\|Traceback' "$work/played" && wrong "a disc did not play with all of it in the way"
    grep -q 'outside the engine: none' "$work/played" && [ ! -e "$mark" ] &&
        right "ours plays every sample disc with all of that in the way, and loads none of it" ||
        wrong "ours, over the sample discs: $(tail -1 "$work/played"); marks: $(sort -u "$mark" 2>/dev/null | tr '\n' ' ')"
    system_off

    title "does it start without its core being loaded first"
    printf '      with the distribution on LD_LIBRARY_PATH, libvlc.so.5 alone brings: '
    LD_LIBRARY_PATH=$dir python3 - "$ENGINE" <<'PYTHON'
import ctypes, sys
ctypes.CDLL(sys.argv[1] + "/vlc/lib/libvlc.so.5")
print(", ".join(sorted({line.split()[-1] for line in open("/proc/self/maps") if "libvlc" in line})))
PYTHON

    title "the list of plugins is used as it is"
    # A plugin that does not match the list is opened to be read again. So the
    # number of plugins opened by a bare start tells whether the list is good.
    strace -f -qq -e trace=open,openat -o "$work/trace" python3 "$HERE/play_engine.py" --start "$ENGINE" > /dev/null 2>&1
    local opened every
    opened=$(grep -v ENOENT "$work/trace" | grep -oE 'lib[A-Za-z0-9_]+_plugin\.so' | sort -u | wc -l)
    every=$(find "$ENGINE" -name '*_plugin.so' | wc -l)
    grep -q 'plugins\.dat' "$work/trace" && [ "$opened" -lt $((every / 4)) ] &&
        right "a start opens $opened of the $every plugins" || wrong "a start opens $opened of the $every plugins"

    [ "$WRONG" -eq 0 ] && rm -rf "$work" || printf '\nleft for a look: %s\n' "$work"
}

[ "${LIVE[0]:-}" != --live ] || live "${LIVE[@]:1}"

title "in all"
[ "$WRONG" -eq 0 ] && printf 'nothing wrong\n' || printf '%s wrong\n' "$WRONG"
exit "$((WRONG > 0))"
