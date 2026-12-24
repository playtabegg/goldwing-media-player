The source of the engine in Goldwing Media Player for Linux
===========================================================

Goldwing plays discs with libVLC 3.0.24, by the VideoLAN team, and with the
libraries VLC is built with. This is the source of the very copy that is in the
program, as the GNU General Public License and the GNU Lesser General Public
License ask for.

  downloads/            VLC's source and the source of every library, exactly as
                        they were fetched
  SHA256SUMS            the hash of each. Where each came from is in
                        recipe/engine/tarballs.sha256
  recipe/patches/       what Goldwing changed in libbluray (two patches) and in
                        VLC (two), on 23 December 2026
  recipe/               the scripts that build it. recipe/README.md says how
  recipe/engine/PARTS.md  what is in the engine, and under which licence
  BUILT-WITH.txt        the packages of Ubuntu 22.04 it was built with

VideoLAN's own small changes to the libraries are inside VLC's source, in
contrib/src.

To build it again, on any Linux, as root:

  1. Put ubuntu-base-22.04.5-base-amd64.tar.gz into downloads/. It is at
     https://cdimage.ubuntu.com/ubuntu-base/releases/22.04/release/
  2. sudo recipe/build_engine.sh /some/folder/with/15GB/free downloads
