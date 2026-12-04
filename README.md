# FW Flasher

## Use case
Engineers deliver firmware and a manifest.json file for all the complicated settings, while other non-technical people perform the firmware flashing with simple clicks.

## Features
* Config with [JSON file](https://github.com/buganini/Fw-Flasher/blob/main/manifest.json)

* Multiple backends
    * [esptool](doc/esp.md)
        * type=esp*
        * Experimental external enablement of flash encryption (development mode) + secure boot for esp32c3
    * [Black Magic Probe](doc/bmp.md)
        * type=bmp
    * [OpenOCD](doc/openocd.md)
        * type=openocd
        * Interfaces with device enumeration support:
            * cmsis-dap
            * jlink
    * [dfu-util](doc/dfu.md)
        * type=dfu
        * Still needs zadig to fix driver issue on windows
    * [PyOCD](doc/pyocd.md)
        * type=pyocd

* Batch Flashing
    * Based on port detection, newly detected ports will be flashed automatically
    * Tested with esptool backend only

* Cross-Platform
    * Linux
    * macOS (tested with M2)
    * Windows x64

## Screenshots
![Flashing](screenshots/flashing.png)

## Standalone OLED flasher (Raspberry Pi Zero)

A Raspberry Pi Zero (W / 2 W) with a [Waveshare 1.3inch OLED HAT](https://www.waveshare.com/wiki/1.3inch_OLED_HAT)
(SH1106 128x64, joystick and keys) runs the flasher without a desktop. It shows the
selected manifest item's name and description, then the progress and Done or Error.

* Joystick up/down: select the manifest item
* Joystick press: flash it

It uses PUI's LVGL backend; the OLED UI is `python -m FwFlasher --oled [manifest.json]`.

### Preparing the SD card

Flash Raspberry Pi OS Lite with Raspberry Pi Imager and set a user and Wi-Fi there.
Build PUI's LVGL SPI library for the board in a PUI checkout next to this one
(`make build_lvgl_spi_pi_zero_2w` for 64-bit, `make build_lvgl_spi_pi_zero_w` for
32-bit), re-insert the card, then:

```sh
./deploy_rpizero.sh /Volumes/bootfs
```

It replaces `config.txt` (SPI on, pull-ups for the joystick and keys, USB host on
the data port; the original is kept as `config.txt.orig`), copies `startup.sh`,
`init_fw_flasher.sh` and `vendor-data` from `rpizero/bootfs/`, and syncs
`fw-flasher/` (the FwFlasher and PUI packages and `manifest/`) to the boot partition.
`PUI_DIR` and `MANIFEST_DIR` override where PUI and the manifest come from.

On the first boot cloud-init runs `vendor-data`: it installs `bootfs-startup.service`,
which runs `startup.sh` (and so the flasher) on every boot, and runs
`init_fw_flasher.sh`, which installs openocd, dfu-util, gdb-multiarch and a venv in
`/opt/fw-flasher/env` with `rpizero/requirements.txt`. Without Wi-Fi on that boot,
run `sudo bash /boot/firmware/init_fw_flasher.sh` later. Logs: `vendor-data.log` on
the boot partition and `journalctl -u bootfs-startup`.

To update the firmware or the flasher, run `deploy_rpizero.sh` again. It sets the
instance-id to `fw-flasher-<hash of vendor-data, init_fw_flasher.sh and requirements.txt>`,
in `meta-data` and in `cmdline.txt`'s `ds=nocloud;i=` (which cloud-init prefers), so a
change to one of them, or a deploy after another deploy script, makes cloud-init set it
up again (and run Imager's `user-data`, which regenerates the SSH host keys).

## Development

### Extra Dependencies
* Download [Arm GNU Toolchain](https://developer.arm.com/downloads/-/gnu-rm) and extract it to the root of the FwFlather so that `arm-none-eabi-gdb` is in the `gcc-arm-none-eabi-X.Y-Z/bin` directory
* Download [OpenOCD](https://github.com/xpack-dev-tools/openocd-xpack/releases) and extract it to the root of the FwFlasher so that `openocd` is in the `*openocd-X.Y-Z/bin` directory
* dfu-util:
    * **macOS:** Install with Homebrew: `brew install dfu-util`.
    * **Windows / Linux:** Download [dfu-util](https://dfu-util.sourceforge.net/releases/) and extract it to the root of the FwFlasher so that `dfu-util` is in the `dfu-util-X.Y-binaries/osname/` directory.

`build-package.py` bundles dfu-util and its non-system shared-library dependencies (including Homebrew's libusb) through PyInstaller. End users do not need Homebrew or a separate dfu-util installation. Build with a dfu-util binary matching the package's CPU architecture; a native Homebrew install normally provides this.
