import sys
import os
import esptool
from .py_ocd import sequencer as pyocd_sequencer
from .openocd import openocd_exec
from .dfu import dfu_util_exec
from .esp import install_progress_logger

from .version import VERSION as __version__

DEFAULT_MANIFEST = "manifest/manifest.json"

def main(args=None):
    if args is None:
        args = sys.argv[1:]

    if len(args) > 0:
        if args[0] == "esptool":
            install_progress_logger()
            esptool.main(args[1:])
            return
        if args[0] == "openocd":
            openocd_exec(args[1:])
            return
        if args[0] == "dfu-util":
            dfu_util_exec(args[1:])
            return
        if args[0] == "pyocd":
            sys.argv.pop(0)
            from pyocd import __main__ as pyocd_main
            pyocd_main.main()
            return
        if args[0] == "pyocd_seq":
            port = args[1]
            target = args[2]
            frequency = int(args[3])
            seq = args[4:]
            pyocd_sequencer(port, target, frequency, seq)
            return
        if args[0] == "--oled":
            # Imported here so the OLED build never loads PySide6.
            from .oled import main as oled_main
            oled_main(args[1:])
            return

    # Imported here so subprocess subcommands above never load PySide6.
    from .FwFlasher import UI
    ui = UI()

    if len(args) > 0:
        ui.loadFile(args[0])
    elif os.path.exists(DEFAULT_MANIFEST):
        ui.loadFile(DEFAULT_MANIFEST)

    ui.run()
