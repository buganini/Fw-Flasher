"""Build a Linux AppImage from the PyInstaller onedir (dist/FwFlasher).

sharun bundles the glibc and every native dependency, so the AppImage runs on
distributions older than the build machine; the AppDir is packed with dwarfs
behind uruntime. Adapted from Kikakuka's tools/linux_appimage.py.

    python tools/linux_appimage.py    (build-package.py calls it on Linux)

The tools bundled in _internal/bin (openocd, dfu-util, arm-none-eabi-gdb) also
run through sharun: each _internal/bin entry becomes a script that starts the
AppDir's sharun launcher for it, so FwFlasher finds them where it always does.
"""

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile
import urllib.request
from contextlib import contextmanager


ROOT = Path(__file__).resolve().parents[1]
NAME = "FwFlasher"
TOOLS = {
    "sharun": {
        "version": "v0.8.1",
        "url": "https://github.com/VHSgunzo/sharun/releases/download/v0.8.1/sharun-x86_64",
        "sha256": "18d970f56eca2c527ffd3993b161b6bc340055129db14b394a77cb67d8bbfff9",
    },
    "uruntime": {
        "version": "v0.5.6",
        "url": "https://github.com/VHSgunzo/uruntime/releases/download/v0.5.6/uruntime-appimage-dwarfs-x86_64",
        "sha256": "6416a112fac1e9983b1c0738cd140f17dc1205f515b9bdb36b4607ef98ee2a70",
    },
    "dwarfs": {
        "version": "v0.14.1",
        "url": "https://github.com/mhx/dwarfs/releases/download/v0.14.1/dwarfs-universal-0.14.1-Linux-x86_64",
        "sha256": "f3a117fd6d5b7304944b199af7fdb8086a48c509ea2e9832255d8f9a54c98587",
    },
}
# Executables build-package.py puts in _internal/bin (the rest there are
# OpenOCD's libraries).
BUNDLED_TOOLS = ("openocd", "dfu-util", "arm-none-eabi-gdb")


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download_tool(name, cache):
    spec = TOOLS[name]
    cache = cache / f"{name}-{spec['version']}-x86_64"
    path = cache / name
    cache.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as temporary:
            temporary_path = Path(temporary.name)
            try:
                with urllib.request.urlopen(spec["url"], timeout=60) as response:
                    shutil.copyfileobj(response, temporary)
                temporary.flush()
                if sha256(temporary_path) != spec["sha256"]:
                    raise ValueError(f"Checksum mismatch downloading {name}")
                temporary_path.replace(path)
            finally:
                temporary_path.unlink(missing_ok=True)
    if sha256(path) != spec["sha256"]:
        raise ValueError(f"Checksum mismatch for cached tool {path}; remove it and retry")
    path.chmod(0o755)
    return path


def version():
    scope = {}
    exec((ROOT / "FwFlasher/version.py").read_text(), scope)
    return scope["VERSION"]


def is_elf(path):
    with path.open("rb") as source:
        return source.read(4) == b"\x7fELF"


def elf_files(directory):
    return [path for path in sorted(directory.rglob("*"))
            if path.is_file() and not path.is_symlink() and is_elf(path)]


def bundled_tools(internal):
    """The executables of BUNDLED_TOOLS in _internal/bin."""
    tools = []
    for path in sorted((internal / "bin").iterdir()):
        if (path.is_file() and not path.is_symlink() and os.access(path, os.X_OK)
                and path.name.startswith(BUNDLED_TOOLS) and ".so" not in path.name
                and "gdb-" not in path.name and is_elf(path)):
            tools.append(path)
    return tools


def external_dependencies(files, internal, appdir, environment):
    """Collect dependencies not already carried by onedir or the tools."""
    collected_names = {path.name for path in (appdir / "shared/lib").rglob("*") if path.is_file()}
    dependencies = set()
    for start in range(0, len(files), 100):
        result = subprocess.run(["ldd", *(str(path) for path in files[start:start + 100])],
                                env=environment, capture_output=True, text=True)
        if "=> not found" in result.stdout:
            missing = [line.strip() for line in result.stdout.splitlines() if "=> not found" in line]
            raise RuntimeError("Unresolved native dependencies: " + "; ".join(missing))
        if result.returncode and "not a dynamic executable" not in result.stderr:
            raise RuntimeError(f"ldd dependency collection failed: {result.stderr}")
        for line in result.stdout.splitlines():
            match = re.match(r"\s*(?:\S+\s+=>\s+)?(/.*?)\s+\(0x[0-9a-f]+\)", line)
            if match:
                # Keep the name the library is looked up by (libGL.so.1, not
                # libGL.so.1.7.0): lib4bin stores the file and links that name to it.
                path = Path(match.group(1))
                if (not path.resolve().is_relative_to(internal.resolve())
                        and path.name not in collected_names):
                    dependencies.add(path)
    return sorted(dependencies)


def run(command, **kwargs):
    subprocess.run([str(part) for part in command], check=True, **kwargs)


def link_bootloader_libraries(appdir):
    """Keep PyInstaller's loader re-exec paired with the bundled glibc.

    PyInstaller resets LD_LIBRARY_PATH to _internal and re-execs the loader
    without sharun's --library-path. Host libc with the bundled loader can
    segfault before Python starts, so expose the same glibc in _internal.
    FwFlasher restores the host's LD_LIBRARY_PATH for the processes it starts
    (FwFlasher.common.child_env).
    """
    internal = appdir / "shared/bin/_internal"
    # lib4bin may turn shared/bin/_internal into a link to shared/lib; the
    # links below would then replace the bundled glibc with links to itself.
    if internal.is_symlink() or not internal.is_dir():
        raise RuntimeError("sharun did not preserve PyInstaller's _internal resources")
    libc = appdir / "shared/lib/libc.so.6"
    if not libc.exists() or not libc.resolve().is_file():
        raise RuntimeError("sharun did not bundle glibc in shared/lib")
    bundled_libc = libc.resolve()
    for name in ("libc.so.6", "libdl.so.2", "libpthread.so.0", "libm.so.6",
                 "librt.so.1", "libutil.so.1", "libresolv.so.2", "libanl.so.1"):
        source = appdir / "shared/lib" / name
        target = internal / name
        if source.exists():
            target.unlink(missing_ok=True)
            target.symlink_to(Path("../../lib") / name)
    linked = internal / "libc.so.6"
    if not linked.exists() or linked.resolve() != bundled_libc or not bundled_libc.is_file():
        raise RuntimeError("_internal/libc.so.6 does not lead to the bundled glibc")


@contextmanager
def build_directory():
    (ROOT / "build").mkdir(exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="fwflasher-appimage-", dir=ROOT / "build"))
    try:
        yield directory
    except Exception:
        print(f"Failed build staging retained for diagnosis: {directory}", flush=True)
        raise
    else:
        shutil.rmtree(directory)


def build_appimage(onedir, output_dir, cache):
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise RuntimeError("Linux AppImage packaging currently supports native x86_64 builds")
    for command in ("file", "readelf", "patchelf", "ldd"):
        if not shutil.which(command):
            raise RuntimeError(f"Missing build tool: {command}")
    onedir = onedir.resolve()
    if not (onedir / NAME).is_file():
        raise FileNotFoundError(f"Expected the PyInstaller executable {onedir / NAME}")
    tools = {name: download_tool(name, cache.resolve()) for name in TOOLS}
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir.resolve() / f"{NAME}-v{version()}-x86_64.AppImage"

    # Work on a private copy; never let dependency tools modify dist/onedir.
    with build_directory() as staging:
        source = staging / "source"
        shutil.copytree(onedir, source, symlinks=True)
        appdir = staging / "AppDir"
        environment = os.environ.copy()
        environment["SHARUN"] = str(tools["sharun"])
        libraries = elf_files(source / "_internal")
        search_dirs = sorted({str(path.parent) for path in libraries})
        environment["LD_LIBRARY_PATH"] = os.pathsep.join(
            search_dirs + ([environment["LD_LIBRARY_PATH"]] if environment.get("LD_LIBRARY_PATH") else []))

        executables = bundled_tools(source / "_internal")
        names = {path.name for path in executables}
        for wanted in BUNDLED_TOOLS:
            if not any(name.startswith(wanted) for name in names):
                raise RuntimeError(f"{wanted} is missing from {source / '_internal/bin'}")
        # The bundled tools become sharun programs: bin/<tool> launchers for
        # shared/bin/<tool>, with their libraries in shared/lib.
        run([tools["sharun"], "lib4bin", "--hard-links", "--with-sharun",
             "--with-hooks", "--dst-dir", appdir, *executables], env=environment)
        # Keep the PyInstaller bootloader and its resource directory together.
        # Its automatic lib4bin conversion flattens _internal and unnecessarily
        # patches every bundled module's RPATH; libs-only avoids that conversion.
        shutil.copy2(source / NAME, appdir / "shared/bin" / NAME)
        shutil.copytree(source / "_internal", appdir / "shared/bin/_internal", symlinks=True)
        os.link(appdir / "sharun", appdir / "bin" / NAME)
        # Explicitly include dlopen dependencies (Qt plugins, libusb, ...).
        dependencies = external_dependencies([source / NAME, *libraries], source / "_internal", appdir, environment)
        print(f"Collecting {len(dependencies)} additional native dependencies", flush=True)
        for start in range(0, len(dependencies), 100):
            run([tools["sharun"], "lib4bin", "--libs-only", "--with-hooks",
                 "--dst-dir", appdir, *dependencies[start:start + 100]], env=environment)

        internal = appdir / "shared/bin/_internal"
        link_bootloader_libraries(appdir)
        # FwFlasher looks for its tools in _internal/bin: hand them over to
        # the sharun launchers, which use the bundled loader and libraries.
        for tool in executables:
            wrapper = internal / "bin" / tool.name
            relative = os.path.relpath(appdir / "bin" / tool.name, wrapper.parent)
            wrapper.unlink()
            wrapper.write_text(
                '#!/bin/sh\nroot="$(dirname -- "$(readlink -f "$0")")"\n'
                f'exec "$root/{relative}" "$@"\n')
            wrapper.chmod(0o755)
        (appdir / "usr").mkdir(exist_ok=True)
        (appdir / "usr/bin").symlink_to("../bin")
        if (appdir / "share").is_dir():
            (appdir / "usr/share").symlink_to("../share")

        (appdir / "AppRun").write_text(
            '#!/bin/sh\nset -eu\n'
            'root="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"\n'
            # The host's GIO modules (gvfs, dconf) are built against the host's
            # glib and fail to load into the bundled one: point GIO at nothing.
            'export GIO_MODULE_DIR="$root/shared/lib/gio-modules-none"\n'
            f'exec "$root/bin/{NAME}" "$@"\n')
        (appdir / "AppRun").chmod(0o755)
        shutil.copy(ROOT / "resources/icon.png", appdir / f"{NAME}.png")
        (appdir / ".DirIcon").symlink_to(f"{NAME}.png")
        (appdir / f"{NAME}.desktop").write_text(
            f'[Desktop Entry]\nType=Application\nName=FW Flasher\nExec={NAME} %F\n'
            f'Icon={NAME}\nTerminal=false\nCategories=Development;Electronics;\n'
            f'StartupWMClass={NAME}\n')
        # APPDIR also tells FwFlasher it runs from the AppImage
        # (FwFlasher.common.IN_APPIMAGE).
        (appdir / ".env").write_text(
            'APPDIR=${SHARUN_DIR}\n'
            'QT_PLUGIN_PATH=${SHARUN_DIR}/shared/bin/_internal/PySide6/Qt/plugins\n')
        runtime = staging / "uruntime"
        runtime_data = tools["uruntime"].read_bytes()
        if b"URUNTIME_EXTRACT=3" not in runtime_data:
            raise RuntimeError("Unexpected uruntime extraction configuration")
        # Extract and run where FUSE is unavailable.
        runtime.write_bytes(runtime_data.replace(b"URUNTIME_EXTRACT=3", b"URUNTIME_EXTRACT=2"))
        runtime.chmod(0o755)
        # Each command line invoker runs its tool through the wrapper (and
        # exits 0 either way, so the output is checked).
        smoke = {("openocd", "--version"): "Open On-Chip Debugger",
                 ("dfu-util", "--version"): "dfu-util "}

        def smoke_test(program, environment=None):
            for command, expected in smoke.items():
                result = subprocess.run([str(program), *command], env=environment,
                                        capture_output=True, text=True, timeout=120)
                if expected not in result.stdout + result.stderr:
                    raise RuntimeError(f"{' '.join(command)} failed in {program.name}:\n"
                                       f"{result.stdout}{result.stderr}")

        smoke_test(appdir / "AppRun")
        temporary_output = staging / f"{NAME}.AppImage"
        # The universal binary selects the tool by argv[0].
        mkdwarfs = staging / "mkdwarfs"
        shutil.copy2(tools["dwarfs"], mkdwarfs)
        run([mkdwarfs, "--force", "--set-owner", "0",
             "--set-group", "0", "--no-history", "--no-create-timestamp",
             "--header", runtime, "--input", appdir, "-C", "zstd:level=5",
             "--output", temporary_output])
        temporary_output.chmod(0o755)
        # The runtime's extraction path is also a useful headless smoke test.
        smoke_test(temporary_output, {**os.environ, "APPIMAGE_EXTRACT_AND_RUN": "1"})
        with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as destination:
            destination_path = Path(destination.name)
        try:
            shutil.copy2(temporary_output, destination_path)
            destination_path.replace(output)
        finally:
            destination_path.unlink(missing_ok=True)

    digest = sha256(output)
    output.with_suffix(".AppImage.sha256").write_text(f"{digest}  {output.name}\n")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    dirty = bool(subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT))
    output.with_suffix(".build-info.json").write_text(json.dumps({
        "version": version(), "architecture": "x86_64", "commit": commit,
        "tracked_changes": dirty, "python": platform.python_version(),
        "pyinstaller": importlib.metadata.version("PyInstaller"),
        "extraction_fallback": True, "compression": "zstd:level=5",
        "tools": TOOLS, "appimage_sha256": digest,
    }, indent=2) + "\n")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--onedir", type=Path, default=ROOT / "dist" / NAME)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    parser.add_argument("--tool-cache", type=Path, default=ROOT / "build/linux-tools")
    args = parser.parse_args()
    print(build_appimage(args.onedir, args.output_dir, args.tool_cache))


if __name__ == "__main__":
    main()
