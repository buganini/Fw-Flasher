#!/bin/bash
# Prepare a freshly flashed Raspberry Pi OS boot partition for the OLED
# flasher: a Raspberry Pi Zero (W / 2 W) with a Waveshare 1.3inch OLED HAT.
#
#   deploy_rpizero.sh [path to the mounted boot partition]   (default /Volumes/bootfs)
#
#   MANIFEST_DIR  manifest.json and its firmware files    (default ./manifest)
#   PUI_COMMIT    PUI commit to deploy, full 40-hex hash   (default: pinned below)
#   PUI_REPO      where to fetch it from        (default GitHub; ../PUI works too)
#   PI_BOARD      pi_zero_2w (64-bit OS, default) or pi_zero_w (32-bit OS)
#   LVGL_PYTHON   Python with cffi for the build    (default ./env/bin/python)
#
# - PUI is checked out at PUI_COMMIT and its LVGL SPI module cross-compiled
#   for PI_BOARD (make build_lvgl_spi_<board>: Homebrew llvm, lld and cmake),
#   cached by commit hash in build/rpizero/pui-<hash>/. The LVGL source and
#   the Raspberry Pi OS sysroot are shared by all commits there.
# - config.txt is replaced (the original is kept once as config.txt.orig):
#   the firmware reads it before Linux starts, so it is right from the first
#   boot.
# - startup.sh, init_fw_flasher.sh and vendor-data are copied, and
#   fw-flasher/ is synced: the FwFlasher and PUI packages, requirements.txt
#   and manifest/.
# - The instance-id becomes fw-flasher-<hash of vendor-data,
#   init_fw_flasher.sh and requirements.txt>, so cloud-init runs the setup
#   again when one of them changed or another deploy script (remote-control's
#   deploy.sh) ran in between, and not otherwise.
#
# Everything else is vendor-data's job, on the first boot: see there.
# cmdline.txt is only touched for the instance-id. Running it twice gives the
# same result as running it once.
set -euo pipefail

boot=${1:-/Volumes/bootfs}
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
manifest=${MANIFEST_DIR:-$here/manifest}
src=$here/rpizero

# PUI 1.12 + docs.
pui_commit=${PUI_COMMIT:-e280345bd940c271265343db88942c0771a4a069}
pui_repo=${PUI_REPO:-https://github.com/buganini/PUI.git}
board=${PI_BOARD:-pi_zero_2w}
if [[ -x $here/env/bin/python ]]; then
    lvgl_python=${LVGL_PYTHON:-$here/env/bin/python}
else
    lvgl_python=${LVGL_PYTHON:-python3}
fi
cache=$here/build/rpizero

case $board in
    pi_zero_2w) triple=aarch64-linux-gnu ;;
    pi_zero_w) triple=arm-linux-gnueabihf ;;
    *) echo "PI_BOARD must be pi_zero_2w or pi_zero_w, not $board" >&2; exit 1 ;;
esac
if [[ ! $pui_commit =~ ^[0-9a-f]{40}$ ]]; then
    echo "PUI_COMMIT must be a full 40-hex commit hash (it is the cache key): $pui_commit" >&2
    exit 1
fi

for f in cmdline.txt config.txt meta-data user-data; do
    if [[ ! -f $boot/$f ]]; then
        echo "no $f in $boot: is the boot partition mounted, and was it flashed" \
             "by an Imager that sets things up with cloud-init?" >&2
        exit 1
    fi
done

if [[ ! -f $manifest/manifest.json ]]; then
    echo "no manifest.json in $manifest (set MANIFEST_DIR)" >&2
    exit 1
fi

# PUI at pui_commit, with the LVGL SPI module for the board.
pui=$cache/pui-$pui_commit
if [[ ! -d $pui ]]; then
    echo "fetching PUI $pui_commit from $pui_repo"
    rm -rf "$pui.tmp"
    mkdir -p "$cache"
    git init -q "$pui.tmp"
    git -C "$pui.tmp" fetch -q --depth 1 "$pui_repo" "$pui_commit"
    git -C "$pui.tmp" -c advice.detachedHead=false checkout -q FETCH_HEAD
    mv "$pui.tmp" "$pui"
fi
if [[ ! -f $pui/.built-$board ]]; then
    echo "building PUI's LVGL SPI module for $board (slow the first time: LVGL and a sysroot are downloaded)"
    # Shared by every commit: the LVGL source (named by the version the
    # commit's Makefile clones) and pi_cross.py's sysroot cache.
    lvgl_version=$(sed -nE 's/.*--branch (v[0-9.]+) .*lvgl.*/\1/p' "$pui/Makefile" | head -1)
    mkdir -p "$cache/sysroot"
    ln -sfn "$cache/sysroot" "$pui/build-lvgl-sysroot"
    make -C "$pui" "build_lvgl_spi_$board" \
        LVGL_PYTHON="$lvgl_python" LVGL_PATH="$cache/lvgl-${lvgl_version#v}"
    touch "$pui/.built-$board"
else
    echo "PUI ${pui_commit:0:7} for $board: cached in ${pui#$here/}"
fi
so=$(ls "$pui"/PUI/lvgl/liblvgl_spi.cpython-*-"$triple".so 2>/dev/null | head -1)
if [[ -z $so ]]; then
    echo "no LVGL SPI module for $triple in $pui/PUI/lvgl" >&2
    exit 1
fi

[[ -f $boot/config.txt.orig ]] || cp "$boot/config.txt" "$boot/config.txt.orig"
cp "$src/bootfs/config.txt" "$boot/config.txt"
cp "$src/bootfs/startup.sh" "$src/bootfs/init_fw_flasher.sh" "$src/bootfs/vendor-data" "$boot/"

# FAT: no permissions or owners, and 2 s timestamps. Extra arguments go
# before the default excludes (rsync takes the first matching rule).
sync_dir() {
    local from=$1 to=$2
    shift 2
    rsync -rt --modify-window=1 --delete "$@" \
        --exclude __pycache__ --exclude '*.pyc' --exclude '*-darwin.so' \
        "$from/" "$to/"
}
mkdir -p "$boot/fw-flasher"
sync_dir "$here/FwFlasher" "$boot/fw-flasher/FwFlasher"
# Only the board's module: no other boards' or the host's builds.
sync_dir "$pui/PUI" "$boot/fw-flasher/PUI" --include "$(basename "$so")" --exclude '*.so'
sync_dir "$manifest" "$boot/fw-flasher/manifest"
cp "$src/requirements.txt" "$boot/fw-flasher/requirements.txt"

# instance-id: fw-flasher-<first 12 hex of sha256(setup files)>. Imager puts
# one in cmdline.txt too (ds=nocloud;i=...), and cloud-init takes that one
# over meta-data's, so both are set.
hash=$(cat "$src/bootfs/vendor-data" "$src/bootfs/init_fw_flasher.sh" "$src/requirements.txt" \
    | shasum -a 256 | cut -c1-12)
iid=fw-flasher-$hash
line=$(tr -d '\r\n' < "$boot/cmdline.txt")
new=$(printf '%s\n' "$line" | sed -E "s#(ds=nocloud[^ ]*;i=)[^; ]*#\\1$iid#")
[[ $new == "$line" ]] || printf '%s\n' "$new" > "$boot/cmdline.txt"
if grep -q '^instance-id:' "$boot/meta-data"; then
    sed -E "s/^instance-id:.*/instance-id: $iid/" "$boot/meta-data" > "$boot/meta-data.new"
    mv "$boot/meta-data.new" "$boot/meta-data"
else
    printf 'instance-id: %s\n' "$iid" >> "$boot/meta-data"
fi

echo "config.txt replaced; startup.sh, init_fw_flasher.sh and vendor-data copied;" \
     "fw-flasher/ (FwFlasher, PUI ${pui_commit:0:7} for $board, manifest) synced."
echo "instance-id: $iid"
