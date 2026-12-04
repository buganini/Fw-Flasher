import esptool
from PUI.PySide6 import *
import PUI
import pyocd

from .version import VERSION
from .common import *
from .core import FlasherCore


class UI(FlasherCore, Application):
    def __init__(self):
        super().__init__(icon=resource_path("icon.ico"))
        self.init_core()

    def content(self):
        title = f"Firmware Flasher v{VERSION} (esptool {esptool.__version__}, PyOCD {pyocd.__version__}, PUI {PUI.__version__} {PUI_BACKEND})"
        with Window(title=title, size=(800, 600), icon=resource_path("icon.ico")).keypress(self.keypress):
            with VBox():
                with HBox():
                    Label("Profile")
                    if self.state.profiles:
                        with ComboBox(text_model=self.state("profile")).change(self.changeProfile):
                            for profile in self.state.profiles.keys():
                                ComboBoxItem(profile)
                    else:
                        Button("Load Manifest").click(lambda e: self.load_manifest())

                    if self.backend and self.backend.list_ports:
                        Label("Port")
                        with ComboBox(text_model=self.state("port")):
                            ComboBoxItem(f"Auto ({len(self.state.ports)})", "Auto")
                            for port in self.state.ports:
                                ComboBoxItem(port)

                    if self.state.profile:
                        if self.backend:
                            if self.backend.erase_flash and self.state.profiles[self.state.profile].get("erase-flash") != "disabled":
                                Checkbox("Erase Flash", self.state("erase_flash"))
                        if self.state.worker is None and not self.state.batch_flash:
                            Button("Flash (Enter)").click(lambda e: self.flash())
                            Button("Batch Flash").click(lambda e: self.batch_start())
                        elif self.state.batch_flash:
                            Button("Stop").click(lambda e: self.batch_stop())

                    Spacer()

                    if self.state.profiles and self.state.worker is None and not self.state.batch_flash:
                        Button("Load Manifest").click(lambda e: self.load_manifest())

                with HBox():
                    Label("Description:")

                    if self.state.profile:
                        desc = self.state.profiles[self.state.profile]["description"]
                        Label(desc)

                    Spacer()

                if self.state.batch_flash:
                    with Scroll().layout(weight=1):
                        with VBox():
                            for context in self.state.batch_context:
                                print(context.port)
                                with HBox():
                                    Label(context.port)
                                    if self.backend and self.backend.show_mac:
                                        Label("MAC:")
                                        TextField(context("mac"))
                                    ProgressBar(progress=context.progress, maximum=100).layout(weight=1)
                                    Label("Done" if context.done and context.ok else ("" if context.ok else "Error"))
                                    Button("Logs").click(lambda e, context: self.set_focus(context), context)
                            if self.state.focus:
                                Label(self.state.focus.port)
                                with Scroll().layout(weight=1).scrollY(Scroll.END):
                                    Text("\n".join(self.state.focus.logs))
                            else:
                                Spacer()
                else:
                    if self.backend and self.backend.show_mac:
                        with HBox():
                            Label("MAC:")
                            TextField(self.context("mac"))

                    if self.backend and self.backend.show_progress:
                        ProgressBar(progress=self.context.progress, maximum=100)
                    with HBox():
                        with Scroll().layout(weight=1).scrollY(Scroll.END):
                            Text("\n".join(self.context.logs), selectable=True)

                        if self.backend and self.backend.show_monitor and self.state.profile and self.state.profiles[self.state.profile].get("monitor"):
                            with Scroll().layout(weight=1).scrollY(Scroll.END):
                                Text("\n".join(self.context.monitor_logs), selectable=True)


    def set_focus(self, context):
        self.state.focus = context

    def keypress(self, e):
        if e.text == "\r":
            self.flash()


    def load_manifest(self):
        file = OpenFile("Open Manifest", types="Manifest JSON (*.json)|.*json", dir=self.manifest_dir)
        if file:
            self.loadFile(file)


