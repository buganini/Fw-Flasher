"""Standalone flasher UI for the Waveshare 1.3inch OLED HAT (SH1106, 128x64).

Shows the selected manifest item's name and description and the flashing
progress, then Done or Error. Joystick up/down selects the item, joystick
press starts flashing.

    python -m FwFlasher --oled [--driver <PUI LVGL driver>] [manifest.json]

Needs PUI with the LVGL SPI module for the Pi (deploy_rpizero.sh builds it).
"""
import os
import sys
import time
import textwrap
from threading import Thread

import PUI.lvgl

# Waveshare 1.3inch OLED HAT: 4-wire SPI on CE0, D/C on GPIO 24, reset on
# GPIO 25. 8 px Unscii is the smallest font of the mono theme.
# The panel is turned 180 degrees on the HAT (the joystick is not).
DEFAULT_DRIVER = "sh1106#bus=spi4#spi_bus=0#spi_device=0#dc=24#reset=25#rotate=180#theme=mono#font_size=8"

# BCM numbers of the HAT's joystick; active low, needs pull-ups:
#   gpio=6,19,5,26,13,21,20,16=pu  in /boot/firmware/config.txt
KEY_UP = 6
KEY_DOWN = 19
KEY_PRESS = 13

# 8 px font on a 128 px wide panel.
CHARS_PER_LINE = 16
DESCRIPTION_LINES = 2
ROW_GAP = 4


def _fit(text, chars):
    text = " ".join(str(text).split())
    if len(text) <= chars:
        return text
    return text[:chars - 1] + "~"


def _wrap(text, chars, lines):
    """Word-wrap text into at most `lines` lines, marking a cut with "~"."""
    wrapped = textwrap.wrap(str(text), chars, break_long_words=True)
    if len(wrapped) > lines:
        wrapped = wrapped[:lines]
        wrapped[-1] = _fit(wrapped[-1] + " ~", chars)
    return wrapped


class SysfsKeys():
    """Poll active-low input GPIOs through /sys/class/gpio.

    Same numbering as PUI's SH1106 driver: since kernel 6.6 the Pi's sysfs
    numbers start at the pinctrl gpiochip base, which is added to BCM numbers.
    """
    GPIO = "/sys/class/gpio"

    def __init__(self, pins, callback, interval=0.02):
        self.callback = callback
        self.interval = interval
        base = self._base()
        self.paths = {}
        for pin in pins:
            num = pin + base if pin < base else pin
            path = f"{self.GPIO}/gpio{num}"
            if not os.path.exists(path):
                with open(f"{self.GPIO}/export", "w") as f:
                    f.write(str(num))
                # udev may need a moment to grant group access
                for _ in range(50):
                    if os.access(f"{path}/direction", os.W_OK):
                        break
                    time.sleep(0.02)
            with open(f"{path}/direction", "w") as f:
                f.write("in")
            self.paths[pin] = f"{path}/value"

    def _base(self):
        try:
            for name in os.listdir(self.GPIO):
                if not name.startswith("gpiochip"):
                    continue
                with open(f"{self.GPIO}/{name}/label") as f:
                    if not f.read().startswith("pinctrl-"):
                        continue
                with open(f"{self.GPIO}/{name}/base") as f:
                    return int(f.read())
        except OSError:
            pass
        return 0

    def _read(self, pin):
        with open(self.paths[pin]) as f:
            return f.read(1) == "0"

    def start(self):
        Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        pressed = {pin: self._read(pin) for pin in self.paths}
        while True:
            time.sleep(self.interval)
            for pin in self.paths:
                now = self._read(pin)
                if now and not pressed[pin]:
                    try:
                        self.callback(pin)
                    except Exception:
                        import traceback
                        traceback.print_exc()
                pressed[pin] = now


def create(manifest=None):
    """Build the OLED app (the driver must already be chosen)."""
    from PUI.lvgl import Application, Window, VBox, HBox, Label, ProgressBar, Spacer
    from .core import FlasherCore
    from . import DEFAULT_MANIFEST

    class OLED(FlasherCore, Application):
        def __init__(self):
            super().__init__()
            self.init_core()
            # No room for a monitor on the OLED.
            self.monitor_enabled = False
            self.state.started = False

        @property
        def busy(self):
            return self.state.started and not self.context.done

        def content(self):
            with Window():
                # No outer padding and tight rows: 64 px holds 5 rows of 8 px text.
                with VBox(gap=ROW_GAP).layout(padding=0):
                    names = list(self.state.profiles.keys())
                    if not names:
                        Label("No manifest")
                        return
                    name = self.state.profile
                    desc = self.state.profiles[name].get("description", "")
                    Label(_fit(name, CHARS_PER_LINE))
                    # Padded, so the port line stays on the fourth line.
                    lines = _wrap(desc, CHARS_PER_LINE, DESCRIPTION_LINES)
                    for line in lines + [""] * (DESCRIPTION_LINES - len(lines)):
                        Label(line)
                    ports = self.state.ports
                    if not ports:
                        Label("Port not found")
                    elif len(ports) == 1:
                        Label(_fit(f"Port: {os.path.basename(ports[0])}", CHARS_PER_LINE))
                    else:
                        Label(f"Ports: {len(ports)}")
                    Spacer()
                    if not self.state.started:
                        Label(f"{names.index(name) + 1}/{len(names)}")
                    elif not self.context.done:
                        with HBox(gap=ROW_GAP):
                            ProgressBar(progress=self.context.progress, maximum=100).layout(weight=1)
                            Label(f"{int(self.context.progress):3d}%")
                    elif self.context.ok:
                        Label("Done")
                    else:
                        Label("Error")

        def select(self, step):
            if self.busy:
                return
            names = list(self.state.profiles.keys())
            if not names:
                return
            i = (names.index(self.state.profile) + step) % len(names)
            self.state.profile = names[i]
            self.state.started = False
            self.changeProfile(None)

        # Not start(): Application.run() calls start() to enter the main loop.
        def start_flash(self):
            if self.busy or not self.state.profiles:
                return
            self.context.logs = []
            self.context.done = False
            self.context.ok = True
            self.context.progress = 0
            self.state.started = True
            if not self.flash():
                # precheck failed, e.g. a firmware file is missing
                self.context.ok = False
                self.context.done = True
            Thread(target=self.report, daemon=True).start()

        def report(self):
            while not self.context.done:
                time.sleep(0.2)
            print("\n".join(self.context.logs), flush=True)

        def on_key(self, pin):
            if pin == KEY_UP:
                self.select(-1)
            elif pin == KEY_DOWN:
                self.select(1)
            elif pin == KEY_PRESS:
                self.start_flash()

    ui = OLED()
    if manifest:
        ui.loadFile(manifest)
    elif os.path.exists(DEFAULT_MANIFEST):
        ui.loadFile(DEFAULT_MANIFEST)
    return ui


def main(args):
    driver = None
    manifest = None
    while args:
        arg = args.pop(0)
        if arg == "--driver":
            driver = args.pop(0)
        else:
            manifest = arg

    # PUI_LVGL_DRIVER (e.g. headless for tests) wins over the HAT default.
    if driver or not os.environ.get("PUI_LVGL_DRIVER"):
        PUI.lvgl.setDriver(driver or DEFAULT_DRIVER)

    ui = create(manifest)
    try:
        SysfsKeys([KEY_UP, KEY_DOWN, KEY_PRESS], ui.on_key).start()
    except OSError as e:
        print(f"Joystick GPIO unavailable: {e}", file=sys.stderr)

    ui.run()
