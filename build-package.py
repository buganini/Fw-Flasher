import PyInstaller.__main__
import platform
import subprocess
import os
import sys
import itertools
import glob
import shutil
import esptool
import espefuse

from PyInstaller.utils.hooks import get_package_paths, collect_entry_point

from FwFlasher.bmp import find_arm_none_eabi_gdb
from FwFlasher.openocd import find_openocd
from FwFlasher.dfu import find_dfu_util

datas_probe, hiddenimports_probe = collect_entry_point('pyocd.probe')
datas_rtos, hiddenimports_rtos = collect_entry_point('pyocd.rtos')

pyocd_path = get_package_paths('pyocd')[1]
pylink_path = get_package_paths('pylink')[1]
cmsis_pack_manager_path = get_package_paths('cmsis_pack_manager')[1]

# macOS
## brew install create-dmg
## xcrun notarytool store-credentials notarytool-creds  --apple-id your@apple.id --team-id "XXXXXXXXXX" --password "xxxx-xxxx-xxxx-xxxx"

espefuse_defs = os.path.join(os.path.dirname(espefuse.__file__), "efuse_defs")
esptool_targets_stub_flasher = os.path.join(os.path.dirname(esptool.__file__), "targets", "stub_flasher")

create_dmg = False
codesign_identity = None

pyinstaller_args = []
create_dmg_args = []
if platform.system()=="Darwin":
    pyinstaller_args.extend(["-i", 'resources/icon.icns'])
    subprocess.run(["security", "find-identity", "-v", "-p", "codesigning"])
    codesign_identity = input("Enter the codesign identity \"Developer ID Application: XXXXXX (XXXXXXXXXX)\" (leave empty for no signing): ").strip()
    if codesign_identity:
        create_dmg_args.extend(["--codesign", codesign_identity])
        create_dmg_args.extend(["--notarize", "notarytool-creds"])
    create_dmg = True
else:
    pyinstaller_args.extend(["-i", 'resources/icon.ico'])

pyinstaller_args.extend(["--collect-data", "esptool"])
pyinstaller_args.extend(["--add-binary", espefuse_defs + ":espefuse/efuse_defs"])
pyinstaller_args.extend(["--add-binary", esptool_targets_stub_flasher + ":esptool/targets/stub_flasher"])

arm_none_eabi_gdb = find_arm_none_eabi_gdb()
if arm_none_eabi_gdb:
    pyinstaller_args.extend(["--add-binary", arm_none_eabi_gdb + ":bin"])
else:
    print("arm-none-eabi-gdb not found")
    sys.exit(1)

openocd = find_openocd()
if openocd:
    pyinstaller_args.extend(["--add-binary", openocd[0] + ":bin"])
    if not sys.platform.startswith('win'):
        pyinstaller_args.extend(["--add-binary", os.path.join(os.path.dirname(openocd[0]), "..", "libexec") + ":bin"])
    pyinstaller_args.extend(["--add-data", openocd[1] + ":openocd/"])
else:
    print("openocd not found")
    sys.exit(1)

dfu_util = find_dfu_util()
if dfu_util:
    pyinstaller_args.extend(["--add-binary", dfu_util + ":bin"])
else:
    print("dfu-util not found")
    sys.exit(1)

print(pyinstaller_args)

pyinstaller_main_args = [
    'launcher.py',
    "--name", "FwFlasher",
    "--onedir",
    "--noconfirm",
    "--windowed" if platform.system() == "Darwin" else "--console",
    "--add-data=resources/icon.ico:.",
    "--add-data=resources/icon.png:.",
    f"--add-data={pyocd_path}:pyocd",
    f"--add-data={pylink_path}:pylink",
    f"--add-data={cmsis_pack_manager_path}:cmsis_pack_manager",
    *[f"--add-data={data[0]}:{data[1]}" for data in datas_probe],
    *[f"--add-data={data[0]}:{data[1]}" for data in datas_rtos],
    *[f"--hidden-import={data}" for data in hiddenimports_probe],
    *[f"--hidden-import={data}" for data in hiddenimports_rtos],
    *pyinstaller_args
]
print(pyinstaller_main_args)
PyInstaller.__main__.run(pyinstaller_main_args)

# Linux: an AppImage with its own glibc and libraries (sharun) on dwarfs.
## needs file, readelf (binutils), patchelf and ldd; x86_64 only
if platform.system() == "Linux":
    from pathlib import Path
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools"))
    from linux_appimage import build_appimage

    base = Path(__file__).resolve().parent
    print(build_appimage(base / "dist/FwFlasher", base / "dist", base / "build/linux-tools"))

if codesign_identity:
    for path in itertools.chain(
        glob.glob("dist/FwFlasher.app/**/*.so", recursive=True),
        glob.glob("dist/FwFlasher.app/**/bin/*", recursive=True),
        glob.glob("dist/FwFlasher.app/**/*.dylib", recursive=True),
        glob.glob("dist/FwFlasher.app/**/Python3", recursive=True),
        ["dist/FwFlasher.app"],
    ):
        print("codesign", path)
        subprocess.run(["codesign",
            "--sign", codesign_identity,
            "--entitlements", "resources/entitlements.plist",
            "--timestamp",
            "--deep",
            str(path),
            "--force",
            "--options", "runtime"
        ])

if create_dmg:
    if os.path.exists("FwFlasher.dmg"):
        os.unlink("FwFlasher.dmg")
    subprocess.run([
        "create-dmg",
        "--volname", "FwFlasher",
        "--volicon", "resources/icon.icns",
        "--app-drop-link", "0", "0",
        *create_dmg_args,
        "FwFlasher.dmg", "dist/FwFlasher.app"
    ])
    if codesign_identity:
        subprocess.run(["spctl", "-a", "-t", "open", "--context", "context:primary-signature", "-v", "FwFlasher.dmg"])
