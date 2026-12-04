#!/bin/bash
# Prepare a freshly flashed Raspberry Pi OS boot partition for the OLED
# flasher: a Raspberry Pi Zero (W / 2 W) with a Waveshare 1.3inch OLED HAT.
#
#   deploy_rpizero.sh [path to the mounted boot partition]   (default /Volumes/bootfs)
#
#   PUI_DIR       PUI checkout with the LVGL SPI builds  (default ../PUI)
#   MANIFEST_DIR  manifest.json and its firmware files    (default ./manifest)
#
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
pui=${PUI_DIR:-$here/../PUI}
manifest=${MANIFEST_DIR:-$here/manifest}
src=$here/rpizero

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

if ! ls "$pui"/PUI/lvgl/liblvgl_spi.*-linux-*.so >/dev/null 2>&1; then
    echo "no LVGL SPI build in $pui/PUI/lvgl (set PUI_DIR; build it with" \
         "make build_lvgl_spi_pi_zero_2w or make build_lvgl_spi_pi_zero_w)" >&2
    exit 1
fi

[[ -f $boot/config.txt.orig ]] || cp "$boot/config.txt" "$boot/config.txt.orig"
cp "$src/bootfs/config.txt" "$boot/config.txt"
cp "$src/bootfs/startup.sh" "$src/bootfs/init_fw_flasher.sh" "$src/bootfs/vendor-data" "$boot/"

# FAT: no permissions or owners, and 2 s timestamps.
sync_dir() {
    rsync -rt --modify-window=1 --delete \
        --exclude __pycache__ --exclude '*.pyc' --exclude '*-darwin.so' \
        "$1/" "$2/"
}
mkdir -p "$boot/fw-flasher"
sync_dir "$here/FwFlasher" "$boot/fw-flasher/FwFlasher"
sync_dir "$pui/PUI" "$boot/fw-flasher/PUI"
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
     "fw-flasher/ (FwFlasher, PUI, manifest) synced."
echo "instance-id: $iid"
