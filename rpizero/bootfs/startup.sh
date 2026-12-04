#!/bin/bash
# Runs as root on every boot (bootfs-startup.service, installed by vendor-data),
# once /boot/firmware is mounted. Nothing waits for the network first.
# Output goes to the journal: journalctl -u bootfs-startup

echo "startup.sh ran at $(date -Is)"

BOOT=/boot/firmware
APP=$BOOT/fw-flasher
PY=/opt/fw-flasher/env/bin/python

# The flasher on the OLED: joystick up/down picks a manifest item, press flashes.
# Restart it if it exits (a bad manifest, a missing module, ...), after a pause.
while true; do
    if [[ -x $PY ]]; then
        cd "$APP" && PYTHONPATH="$APP" "$PY" -u -m FwFlasher --oled "$APP/manifest/manifest.json"
        echo "FwFlasher exited ($?), restarting in 10 s"
    else
        echo "no $PY yet: run sudo bash $BOOT/init_fw_flasher.sh once Wi-Fi is up"
    fi
    sleep 10
done
