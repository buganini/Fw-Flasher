"""Standalone flasher UI for the Waveshare 1.3inch OLED HAT (SH1106, 128x64).

Shows the selected manifest item's name and description and the flashing
progress, then Done or Error. Joystick up/down selects the item, joystick
press starts flashing. KEY1 turns AUTO on or off: a newly connected device
is then flashed as soon as its port shows up.

    python -m FwFlasher --oled [--driver <PUI LVGL driver>] [manifest.json]

Needs PUI with the LVGL SPI module for the Pi (deploy_rpizero.sh builds it).
"""
import os
import sys
import time
from threading import Thread

import PUI.lvgl

# Waveshare 1.3inch OLED HAT: 4-wire SPI on CE0, D/C on GPIO 24, reset on
# GPIO 25. Tom Thumb 3x5 rather than the mono theme's Unscii 8: 4 px per
# character, so 32 instead of 16 characters fit a line.
# The panel is turned 180 degrees on the HAT (the joystick is not).
DEFAULT_DRIVER = "sh1106#bus=spi4#spi_bus=0#spi_device=0#dc=24#reset=25#rotate=180#theme=mono#font=tom_thumb"

# BCM numbers of the HAT's joystick and KEY1; active low, needs pull-ups:
#   gpio=6,19,5,26,13,21,20,16=pu  in /boot/firmware/config.txt
KEY_UP = 6
KEY_DOWN = 19
KEY_PRESS = 13
KEY1 = 21

PANEL_WIDTH = 128
DESCRIPTION_LINES = 2
# Tom Thumb lines are 6 px high: 5 rows and 4 gaps of 8 px fill 64 px.
ROW_GAP = 8
ROW_HEIGHT = 6
# Done or Error is cleared once a port has been gone this long: longer than
# a chip's reset after flashing, or AUTO would flash it again.
UNPLUG_SECONDS = 10


def _width(text):
    """Pixel width of text in the theme's font (font= in the driver string)."""
    from PUI.lvgl.base import ffi, lib
    size = ffi.new("lv_point_t *")
    lib.lv_text_get_size(size, str(text).encode(), lib.pui_lvgl_font(), 0, 0, 1 << 20, 0)
    return size.x


def _fit(text, width=PANEL_WIDTH):
    """Text on one line, cut and marked with "~" if it is too wide."""
    text = " ".join(str(text).split())
    if _width(text) <= width:
        return text
    while text and _width(text + "~") > width:
        text = text[:-1]
    return text.rstrip() + "~"


def _wrap(text, lines, width=PANEL_WIDTH):
    """Word-wrap text into at most `lines` lines, marking a cut with "~"."""
    wrapped = []
    line = ""
    for word in str(text).split():
        candidate = f"{line} {word}" if line else word
        if _width(candidate) <= width:
            line = candidate
            continue
        if line:
            wrapped.append(line)
        # A word wider than a line is broken.
        while _width(word) > width:
            cut = len(word)
            while cut > 1 and _width(word[:cut]) > width:
                cut -= 1
            wrapped.append(word[:cut])
            word = word[cut:]
        line = word
    if line:
        wrapped.append(line)
    if len(wrapped) > lines:
        wrapped = wrapped[:lines]
        wrapped[-1] = _fit(wrapped[-1] + " ~", width)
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
    from PUI.lvgl import Application, Window, VBox, HBox, Label, ProgressBar
    from .core import FlasherCore
    from . import DEFAULT_MANIFEST

    class OLED(FlasherCore, Application):
        def __init__(self):
            super().__init__()
            self.init_core()
            # No room for a monitor on the OLED.
            self.monitor_enabled = False
            self.state.started = False
            self.state.auto = False
            Thread(target=self.watch_ports, daemon=True).start()

        def update(self, prev=None):
            first = self.ui is None
            super().update(prev)
            if first:
                # The first content is declared before the display (and its
                # font) exists, so the lines were cut with the default font.
                self.redraw()

        @property
        def busy(self):
            return self.state.started and not self.context.done

        def content(self):
            with Window():
                # No outer padding and tight rows: 64 px holds 5 rows of text.
                with VBox(gap=ROW_GAP).layout(padding=0):
                    names = list(self.state.profiles.keys())
                    if not names:
                        Label("No manifest")
                        return
                    name = self.state.profile
                    desc = self.state.profiles[name].get("description", "")
                    Label(_fit(name))
                    # Padded, so the port line stays on the fourth line.
                    lines = _wrap(desc, DESCRIPTION_LINES)
                    for line in lines + [""] * (DESCRIPTION_LINES - len(lines)):
                        Label(line)
                    ports = self.state.ports
                    if not ports:
                        port = "Port not found"
                    elif len(ports) == 1:
                        port = f"Port: {os.path.basename(ports[0])}"
                    else:
                        port = f"Ports: {len(ports)}"
                    if self.state.auto:
                        with HBox(gap=4):
                            Label(_fit(port, PANEL_WIDTH - 4 - _width("AUTO"))).layout(weight=1)
                            Label("AUTO")
                    else:
                        Label(_fit(port))
                    if not self.state.started:
                        Label(f"{names.index(name) + 1}/{len(names)}")
                    elif not self.context.done:
                        with HBox(gap=4):
                            ProgressBar(progress=self.context.progress, maximum=100).layout(weight=1, height=ROW_HEIGHT)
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

        def watch_ports(self):
            """Follow the ports for Done/Error and AUTO.

            After flashing, Done or Error goes back to the item number once a
            port that was there is gone for UNPLUG_SECONDS: the device was
            unplugged, not just reset (a USB-Serial-JTAG chip re-enumerates).
            While idle with AUTO on, a port that was not there before starts
            flashing; devices already connected when AUTO is turned on or the
            screen goes idle are not flashed.
            """
            seen = set()        # ports since flashing finished
            gone_since = None
            idle_ports = None   # ports while idle, None: not idle
            while True:
                time.sleep(0.2)
                ports = set(self.state.ports)
                if not self.state.started:
                    if idle_ports is not None and self.state.auto and ports - idle_ports:
                        idle_ports = None
                        self.start_flash()
                        continue
                    idle_ports = ports
                    seen, gone_since = set(), None
                    continue
                idle_ports = None
                if not self.context.done:
                    seen, gone_since = set(), None
                    continue
                if seen - ports:
                    if gone_since is None:
                        gone_since = time.monotonic()
                    elif time.monotonic() - gone_since >= UNPLUG_SECONDS:
                        self.state.started = False
                        continue
                else:
                    gone_since = None
                seen |= ports

        def toggle_auto(self):
            self.state.auto = not self.state.auto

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
            elif pin == KEY1:
                self.toggle_auto()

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
        SysfsKeys([KEY_UP, KEY_DOWN, KEY_PRESS, KEY1], ui.on_key).start()
    except OSError as e:
        print(f"Joystick GPIO unavailable: {e}", file=sys.stderr)

    ui.run()
