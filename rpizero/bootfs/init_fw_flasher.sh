#!/bin/bash
# Install what the OLED flasher needs. Run once on the Pi, with Wi-Fi up:
#   sudo bash /boot/firmware/init_fw_flasher.sh
# Running it again only installs what is missing.
#
#   python3-venv, python3-cffi  the venv, and cffi for PUI's LVGL build
#   openocd, dfu-util           the openocd and dfu manifest types
#   gdb-multiarch               the bmp (Black Magic Probe) manifest type
# and, in /opt/fw-flasher/env: requirements.txt (esptool, pyocd, pyserial).
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "run as root: sudo bash $0" >&2
    exit 1
fi

BOOT=/boot/firmware
VENV=/opt/fw-flasher/env

pkgs=(python3-venv python3-cffi openocd dfu-util gdb-multiarch)

missing=()
for p in "${pkgs[@]}"; do
    dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q 'install ok installed' || missing+=("$p")
done

if (( ${#missing[@]} )); then
    echo "installing: ${missing[*]}"
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${missing[@]}"
else
    echo "all installed: ${pkgs[*]}"
fi

# fw-flasher looks for arm-none-eabi-gdb; gdb-multiarch speaks ARM too.
if ! command -v arm-none-eabi-gdb >/dev/null; then
    ln -sf "$(command -v gdb-multiarch)" /usr/local/bin/arm-none-eabi-gdb
fi

# The system site-packages give the venv apt's cffi (no compiling on a Zero).
[[ -x $VENV/bin/python ]] || python3 -m venv --system-site-packages "$VENV"
"$VENV/bin/pip" install --upgrade -r "$BOOT/fw-flasher/requirements.txt"

PYTHONPATH="$BOOT/fw-flasher" "$VENV/bin/python" -c 'import cffi, esptool, pyocd, serial, PUI' \
    && echo "python modules OK"

# SPI must be on for the OLED (config.txt from deploy_rpizero.sh sets dtparam=spi=on).
if [[ -e /dev/spidev0.0 ]]; then
    echo "/dev/spidev0.0 present"
else
    echo "warning: no /dev/spidev0.0; is dtparam=spi=on in config.txt? (reboot after changing it)" >&2
fi

# The flasher runs under bootfs-startup.service; restart it so it picks up
# the new modules.
if systemctl is-enabled --quiet bootfs-startup.service 2>/dev/null; then
    systemctl restart bootfs-startup.service
    echo "bootfs-startup.service restarted"
fi
