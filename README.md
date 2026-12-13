# FW Flasher

## Use case
Engineers put the firmware files and all the complicated settings (backend, offsets,
eFuses, probe options) into a `manifest.json`. People who are not firmware engineers
then flash devices by picking a profile and pressing a button, without a toolchain or
command line.

* **Desk or lab:** the desktop app on Linux, macOS or Windows. Choose a profile and a
  port, then press Flash; ESP profiles can show the serial monitor afterwards.
* **Production line:** batch flashing on a PC, where every newly connected device is
  flashed automatically, each with its own progress and result.
* **Standalone station:** a [Raspberry Pi Zero with an OLED HAT](#standalone-oled-flasher-raspberry-pi-zero)
  runs the flasher without a PC or screen. The joystick picks the profile and a press
  flashes the device plugged into its USB port.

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

![Raspberry Pi Zero](screenshots/rpizero.png)

A Raspberry Pi Zero (W / 2 W) with a [Waveshare 1.3inch OLED HAT](https://www.waveshare.com/wiki/1.3inch_OLED_HAT)
(SH1106 128x64, joystick and keys) runs the flasher without a desktop. It shows the
selected manifest item's name and description, then the progress and Done or Error.

* Joystick up/down: select the manifest item
* Joystick press: flash it
* KEY1: AUTO on or off. With AUTO, a newly connected device is flashed as soon as its
  port shows up; after Done or Error, unplugging it (port gone for 10 s) gets ready for
  the next one. Devices already connected when AUTO is turned on are not flashed.

It uses PUI's LVGL backend; the OLED UI is `python -m FwFlasher --oled [manifest.json]`.

### Preparing the SD card

Flash Raspberry Pi OS Lite with Raspberry Pi Imager and set a user and Wi-Fi there.
Re-insert the card, then:

```sh
./deploy_rpizero.sh /Volumes/bootfs
```

It replaces `config.txt` (SPI on, pull-ups for the joystick and keys, USB host on
the data port; the original is kept as `config.txt.orig`), copies `startup.sh`,
`init_fw_flasher.sh` and `vendor-data` from `rpizero/bootfs/`, and syncs
`fw-flasher/` (the FwFlasher and PUI packages, and `manifest/` the first time) to the boot partition.
`MANIFEST_DIR` overrides where the manifest comes from: on the card it is
`fw-flasher/manifest/manifest.json`, with its firmware files next to it. It is copied
only to a card without a `fw-flasher/manifest/` (or with an empty one): a manifest
already on the card, perhaps changed there, is kept. To replace it, delete
`fw-flasher/manifest/` on the card and deploy again.

PUI is the commit pinned in the script (`PUI_COMMIT`, a full hash), fetched from
GitHub (`PUI_REPO`, which can also be a local checkout such as `../PUI`). Its LVGL
SPI module is cross-compiled for the board (`PI_BOARD`: `pi_zero_2w`, the default,
for the 64-bit OS, or `pi_zero_w` for 32-bit) with PUI's
`make build_lvgl_spi_<board>`, which needs Homebrew's `llvm`, `lld` and `cmake`, and
cffi in `LVGL_PYTHON` (default `./env/bin/python`). Both are cached by commit hash
in `build/rpizero/pui-<hash>/`; the LVGL source and the Raspberry Pi OS sysroot
there are shared, so only the first build downloads them (a few minutes). Only the
board's module is copied to the card.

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

On Linux (x86_64), `build-package.py` then makes `dist/FwFlasher-v<version>-x86_64.AppImage`
with `tools/linux_appimage.py`: [sharun](https://github.com/VHSgunzo/sharun) bundles
glibc and every native library, also for the bundled openocd, dfu-util and
arm-none-eabi-gdb, so it runs on older distributions too; the AppDir is packed with
[DwarFS](https://github.com/mhx/dwarfs) behind [uruntime](https://github.com/VHSgunzo/uruntime),
which falls back to extracting itself without FUSE. It needs `file`, `readelf`,
`patchelf` and `ldd`; sharun, uruntime and DwarFS are downloaded (checksums pinned) to
`build/linux-tools/`.

`build-package.py` bundles dfu-util and its non-system shared-library dependencies (including Homebrew's libusb) through PyInstaller. End users do not need Homebrew or a separate dfu-util installation. Build with a dfu-util binary matching the package's CPU architecture; a native Homebrew install normally provides this.
