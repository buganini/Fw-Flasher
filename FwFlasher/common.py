import sys
import os
import re
import glob
import serial
import subprocess
import json
import time
from threading import Event, Thread, Timer

# The Linux AppImage (tools/linux_appimage.py) sets APPDIR; the PyInstaller
# bundle is inside it.
IN_APPIMAGE = bool(
    hasattr(sys, "_MEIPASS") and os.environ.get("APPDIR")
    and os.path.realpath(sys._MEIPASS).startswith(os.path.realpath(os.environ["APPDIR"]) + os.sep))

# How to run ourselves again for a subcommand (esptool, openocd, ...).
try:
    base_path = sys._MEIPASS
    if IN_APPIMAGE:
        # The sharun launcher, which runs the bundle with its own glibc.
        ARGV0 = [os.path.join(os.environ["APPDIR"], "bin", "FwFlasher")]
    else:
        ARGV0 = [sys.argv[0]]
except Exception:
    if sys.argv[0] in ("-m", "-c", "") or os.path.basename(sys.argv[0]) == "__main__.py":
        # python -m FwFlasher: sys.argv[0] is still "-m" while the package
        # is imported, and __main__.py cannot run as a script.
        ARGV0 = [sys.executable, "-m", __package__ or "FwFlasher"]
    else:
        ARGV0 = [sys.executable, sys.argv[0]]

def child_env():
    """Environment for processes we start.

    In the AppImage, PyInstaller's LD_LIBRARY_PATH points at _internal, which
    holds the bundled glibc: a host program (/bin/sh running a tool wrapper)
    must not load it. The tools themselves run through sharun, which sets up
    their libraries on its own.
    """
    if not IN_APPIMAGE:
        return None
    env = dict(os.environ)
    orig = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if orig:
        env["LD_LIBRARY_PATH"] = orig
    else:
        env.pop("LD_LIBRARY_PATH", None)
    return env

def spawn(command, print_output=True, timeout=30, **kwargs):
    kwargs.setdefault("env", child_env())
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        universal_newlines=True,
        text=True,
        bufsize=1,
        **kwargs
    )

    def timeout_handler(process):
        process.terminate()
        print("Command timed out")

    timer = Timer(timeout, timeout_handler, args=[process])
    timer.start()

    # Read output line by line and print simultaneously
    for line in process.stdout:
        timer.cancel()
        timer = Timer(timeout, timeout_handler, args=[process])
        timer.start()
        if sys.stdout: # sometimes None on Windows
            sys.stdout.flush()   # Force immediate output
        line = line.rstrip("\r\n")
        if print_output:
            print(line)
        yield line

    # Wait for process to complete and get return code
    return_code = process.wait()
    timer.cancel()

    return return_code

def spawn_gdbmi(command):
    for line in spawn(command):
        if line:
            if line[0] in "@&":
                yield json.loads(line[1:]).rstrip("\r\n")
            elif line[0] in "=~":
                continue
            else:
                yield line
        else:
            yield ""

def strip(s):
    s = re.sub(r'\x1b\[[0-9;]*m', '', s)
    s = re.sub(r'\x1b\[[0-9;]*[a-zA-Z]', '', s)
    return s

def resource_path(relative_path):
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath("resources")

    return os.path.join(base_path, relative_path)

class SerialMonitor():
    """Read a serial port into context.monitor_logs in a thread.

    Stands in for a monitor process: context.monitor_proc holds it, and
    terminate(), wait() and poll() behave like subprocess.Popen's.

    DTR and RTS are kept deasserted, so opening the port does not reset an
    ESP through its auto-reset circuit or hold it in the bootloader. The port
    is reopened for a few seconds when it goes away, as a USB-Serial-JTAG
    chip's does when it resets. While it runs, the port is in
    main.monitor_ports, which list_ports does not open.
    """
    MAX_LINES = 2000
    IDLE_FLUSH = 0.3

    def __init__(self, context, port, baudrate=115200, eol="\r\n", reopen_timeout=5.0):
        self.context = context
        self.port = port
        self.baudrate = baudrate
        self.eol = eol
        self.reopen_timeout = reopen_timeout
        self._ser = None
        self._stop = Event()
        self._thread = Thread(target=self._run, daemon=True)

    def start(self):
        self.context.main.monitor_ports.add(self.port)
        self._thread.start()
        return self

    def terminate(self):
        self._stop.set()

    def wait(self, timeout=None):
        self._thread.join(timeout)

    def poll(self):
        return None if self._thread.is_alive() else 0

    def send(self, text):
        """Write a line to the device; False when the port is not open."""
        ser = self._ser
        if ser is None:
            return False
        try:
            ser.write((text + self.eol).encode("utf-8"))
            return True
        except (OSError, serial.SerialException):
            return False

    def _open(self):
        deadline = time.monotonic() + self.reopen_timeout
        while not self._stop.is_set():
            ser = serial.Serial()
            ser.port = self.port
            ser.baudrate = self.baudrate
            ser.timeout = 0.1
            ser.dtr = False
            ser.rts = False
            try:
                ser.open()
                return ser
            except (OSError, serial.SerialException):
                if time.monotonic() > deadline:
                    return None
                time.sleep(0.2)
        return None

    def _append(self, lines):
        context = self.context
        for line in lines:
            context.monitor_logs.append(strip(line.decode("utf-8", errors="replace").rstrip("\r")))
        if len(context.monitor_logs) > self.MAX_LINES * 5 // 4:
            context.monitor_logs = list(context.monitor_logs[-self.MAX_LINES:])
        context.main.wait()

    def _run(self):
        context = self.context
        ser = None
        buf = b""
        last = time.monotonic()
        try:
            while not self._stop.is_set():
                if ser is None:
                    ser = self._ser = self._open()
                    if ser is None:
                        if not self._stop.is_set():
                            context.logs.append(f"Monitor: cannot open {self.port}")
                        break
                try:
                    data = ser.read(ser.in_waiting or 1)
                except (OSError, serial.SerialException):
                    ser.close()
                    ser = self._ser = None
                    continue
                now = time.monotonic()
                if data:
                    last = now
                    *lines, buf = (buf + data).split(b"\n")
                    if lines:
                        self._append(lines)
                elif buf and now - last > self.IDLE_FLUSH:
                    # A prompt or a line still being written: show it anyway.
                    self._append([buf])
                    buf = b""
            if buf:
                self._append([buf])
        except Exception as e:
            context.logs.append(f"Monitor: {e!r}")
        finally:
            self._ser = None
            if ser is not None:
                ser.close()
            context.main.monitor_ports.discard(self.port)
            if context.monitor_proc is self:
                context.monitor_proc = None
            context.logs.append("Monitor stopped")


class Backend():
    show_mac = False
    show_progress = False
    show_monitor = False
    erase_flash = False

    @staticmethod
    def determine_port(context, profile, port):
        return port

    @staticmethod
    def list_ports(context, profile):
        result = []
        # Ports being flashed or monitored are in use: opening them here
        # would disturb that.
        busy_ports = context.main.state.working_ports | context.main.monitor_ports

        if sys.platform.startswith('win'):
            from serial.tools import list_ports
            ports = list_ports.comports()
            ports = [p.name for p in ports if p.vid]
        elif sys.platform.startswith('linux'):
            # USB serial devices only (ttyACM*, ttyUSB*): not the board's
            # own UARTs such as ttyAMA0 (Bluetooth on a Pi) or ttyS0.
            from serial.tools import list_ports
            ports = sorted(p.device for p in list_ports.comports() if p.vid)
        elif sys.platform.startswith('cygwin'):
            # this excludes your current terminal "/dev/tty"
            ports = glob.glob('/dev/tty[A-Za-z]*')
        elif sys.platform.startswith('darwin'):
            ports = [p for p in glob.glob('/dev/tty.*') if all([b not in p for b in ["Bluetooth", "debug"]])]
        else:
            raise EnvironmentError('Unsupported platform')

        for port in ports:
            if port in busy_ports:
                result.append(port)
                continue
            try:
                s = serial.Serial(port)
                s.close()
                result.append(port)
            except (OSError, serial.SerialException):
                pass
        return result

    @staticmethod
    def precheck(main, context, profile):
        return True

    @staticmethod
    def flash(context, port, profile):
        pass
