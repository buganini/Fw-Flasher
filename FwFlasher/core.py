import os
import json
import time
import tempfile
import atexit
import shutil
from threading import Thread
from collections import OrderedDict

from PUI import State, StateObject

from .common import *
from .bmp import BMPBackend
from .dfu import DFUBackend
from .esp import ESPBackend
from .openocd import OpenOCDBackend
from .py_ocd import PyOCDBackend

class TaskContext(StateObject):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.port = None
        self.done = False
        self.ok = True
        self.mac = ""
        self.t0 = 0
        self.t1 = 0
        self.progress = 0
        self.logs = []
        self.monitor_proc = None
        self.monitor_logs = []

class FlasherCore():
    """Manifest, backend and flashing logic shared by the desktop and OLED UIs.

    Mixed into a PUI Application: backends call context.main.wait().
    """
    def init_core(self):
        self.temp_dir = tempfile.mkdtemp(prefix="fw_flasher_")
        atexit.register(self.cleanup)

        self.state = state = State()
        self.state.port = ""
        self.state.profile = ""
        self.state.profiles = {}
        self.state.root = ""
        self.state.worker = None
        self.state.init_ports = set()
        self.state.working_ports = set()
        self.state.idle_ports = set()
        self.state.batch_worker = OrderedDict()
        self.state.batch_flash = False
        self.state.erase_flash = False
        self.state.ports = []
        self.state.batch_context = []
        self.state.focus = None

        self.context = TaskContext(self)

        self.manifest_dir = None
        self.backend = None

        # Backends with a monitor (the "monitor" profile option) start one
        # after flashing only when the UI shows it.
        self.monitor_enabled = True
        # Ports a monitor has open; list_ports leaves them alone.
        self.monitor_ports = set()

        Thread(target=self.ports_watcher, daemon=True).start()

    def cleanup(self):
        proc = self.context.monitor_proc
        self.context.monitor_proc = None
        if proc:
            proc.terminate()
        for context in self.state.batch_context:
            if context.monitor_proc:
                context.monitor_proc.terminate()
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)

    def stop_monitor(self, context, timeout=0):
        """Stop context's monitor; with a timeout, wait for it to release its port."""
        proc = context.monitor_proc
        context.monitor_proc = None
        if proc:
            proc.terminate()
            if timeout:
                try:
                    proc.wait(timeout)
                except Exception:
                    pass

    def ports_watcher(self):
        while True:
            try:
                profile = self.state.profiles.get(self.state.profile)
                if profile:
                    backend = self.getBackend(profile)
                    if backend and backend.list_ports:
                        ports = backend.list_ports(self.context, self.state.profiles[self.state.profile])
                    else:
                        ports = []
                    self.state.ports = ports
                    if self.state.batch_flash:
                        current_ports = set(ports)
                        removed_ports = (self.state.init_ports | self.state.working_ports | self.state.idle_ports) - current_ports

                        new_ports = current_ports - self.state.init_ports - self.state.working_ports - self.state.idle_ports
                        # print("Removed ports: ", removed_ports)
                        # print("New ports: ", new_ports)

                        for p in removed_ports:
                            try:
                                self.state.idle_ports.remove(p)
                            except KeyError:
                                pass
                            try:
                                self.state.working_ports.remove(p)
                            except KeyError:
                                pass
                            try:
                                self.state.init_ports.remove(p)
                            except KeyError:
                                pass
                        self.state.batch_context = [c for c in self.state.batch_context if c.port not in removed_ports]

                        for p in new_ports:
                            self.state.working_ports.add(p)
                            Thread(target=self.batch_worker, args=[profile, backend, p], daemon=True).start()

                        self.state.init_ports -= removed_ports
                        self.state.working_ports -= removed_ports
                        self.state.idle_ports -= removed_ports
            except:
                import traceback
                traceback.print_exc()
            time.sleep(1)

    def changeProfile(self, e):
        self.state.batch_flash = False
        self.stop_monitor(self.context)
        backend = self.getBackend(self.state.profiles[self.state.profile])
        if backend and backend != self.backend:
            self.context.logs = []
            backend.precheck(self, self.context, self.state.profiles[self.state.profile])
            self.backend = backend
            self.state.port = "Auto"
        self.state.erase_flash = self.state.profiles[self.state.profile].get("erase-flash", False)

    def loadFile(self, file):
        self.context.logs = []
        with open(file, "r") as f:
            try:
                self.state.profiles = json.load(f, object_pairs_hook=OrderedDict)
            except Exception as e:
                import traceback
                self.context.logs.append(f"Error: {traceback.format_exc()}")
                return
            use_bmp = False
            if self.state.profiles:
                self.manifest_dir = os.path.dirname(file)
                for name, profile in self.state.profiles.items():
                    backend = self.getBackend(profile)
                    if not backend:
                        self.context.logs.append(f"Unsupported chip type \"{profile.get('type')}\" in profile \"{name}\"")
                self.state.profile = list(self.state.profiles.keys())[0]
                self.state.root = os.path.abspath(os.path.dirname(file))
                self.changeProfile(None)

    def getBackend(self, profile):
        if not profile:
            return None
        if profile.get("type", "").startswith("esp"):
            return ESPBackend
        elif profile.get("type", "") == "bmp":
            return BMPBackend
        elif profile.get("type", "") == "openocd":
            return OpenOCDBackend
        elif profile.get("type", "") == "dfu":
            return DFUBackend
        elif profile.get("type", "") == "pyocd":
            return PyOCDBackend
        else:
            print("Unsupported chip type: %s" % profile.get("type"))
            return None

    def flash(self):
        """Start flashing the selected profile; return True if a worker started."""
        if not self.backend.precheck(self, self.context, self.state.profiles[self.state.profile]):
            return False

        self.context.t0 = time.time()
        self.context.progress = 0
        self.context.done = False
        profile = self.state.profiles.get(self.state.profile)
        if not profile:
            return False

        port = self.state.port

        backend = self.getBackend(profile)
        if backend:
            Thread(target=self.thread_watcher, args=[backend.flash, self.context, port, profile, backend], daemon=True).start()
            return True
        return False

    def batch_start(self):
        self.state.init_ports = set(self.state.ports)
        self.state.batch_new_ports = set()
        self.state.working_ports = set()
        self.state.batch_worker = OrderedDict()
        self.state.batch_flash = True

    def batch_stop(self):
        self.state.batch_flash = False

    def batch_worker(self, profile, backend, port):
        context = TaskContext(self)
        context.port = port
        self.state.batch_context.append(context)
        t = Thread(target=self.thread_watcher, args=[backend.flash, context, port, profile, backend], daemon=True)
        t.start()
        t.join()

    # esp*.main quit current thread without returning, so wrap it in a thread for post-return processing
    def thread_watcher(self, func, context, port, profile, backend):
        # The previous run's monitor holds the port: release it first.
        self.stop_monitor(context, timeout=2)
        try:
            port = backend.determine_port(context, profile, port)
        except Exception as e:
            context.ok = False
            context.logs.append(f"Error: no port found ({e!r})")
            context.done = True
            return
        self.state.working_ports.add(port)
        context.ok = False

        worker = Thread(target=func, args=[context, port, profile], daemon=True)
        self.state.worker = worker
        worker.start()
        worker.join()
        context.t1 = time.time()
        if context.ok:
            print("Done")
            context.logs.append("Done")
        else:
            context.logs.append("Error")
        context.logs.append(f"Elapsed time: {int(context.t1 - context.t0)} seconds")
        self.state.worker = None
        self.state.idle_ports.add(port)
        self.state.working_ports.remove(port)
        context.done = True
