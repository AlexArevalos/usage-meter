"""Set up a private Python environment and per-user Windows shortcuts."""
import argparse
import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
FILES = ("meter.py", "clients.py", "panel.py", "readings.py")


def finish(shortcuts: bool) -> None:
    from win32com.client import Dispatch
    from win32com.shell import shell, shellcon

    from meter import DATA, TITLE, app_icon, create_app, owns_link, shortcut, startup_shortcut

    app = create_app()
    target = DATA / "meter.py"
    links = []
    if shortcuts:
        wsh = Dispatch("WScript.Shell")
        for location in (shellcon.CSIDL_DESKTOPDIRECTORY, shellcon.CSIDL_PROGRAMS):
            folder = Path(shell.SHGetFolderPath(0, location, None, 0))
            links.append(folder / (TITLE + ".lnk"))
        startup = startup_shortcut()
        if owns_link(startup, target):
            links.append(startup)
        for link in links:
            if link.exists() and not owns_link(link, target):
                raise FileExistsError(f"Unrelated shortcut already exists at {link}")

    for name in FILES:
        out = DATA / name
        if out.is_symlink():
            raise ValueError(f"Unexpected link at {out}")
        shutil.copyfile(SOURCE / name, out)
        if out.read_bytes() != (SOURCE / name).read_bytes():
            raise OSError(f"Could not verify {out}")
    if not app_icon().pixmap(128, 128).save(str(DATA / "meter.ico"), "ICO"):
        raise OSError("Could not create icon")
    for path in links:
        shortcut(path, target)
        check = wsh.CreateShortcut(str(path))
        if (Path(check.TargetPath) != Path(sys.executable).with_name("pythonw.exe")
                or check.Arguments != f'-E -s "{target}"' or Path(check.WorkingDirectory) != DATA):
            raise OSError(f"Could not verify {path}")
    app.quit()
    print("Installed Usage Meter in", DATA)
    if shortcuts:
        print("Open Usage Meter from your desktop or Start menu.")


def install() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-shortcuts", action="store_true", help="Skip Windows shortcuts")
    args = parser.parse_args()
    if (sysconfig.get_platform() != "win-amd64" or sys.version_info[:2] not in ((3, 12), (3, 13))
            or sysconfig.get_config_var("Py_GIL_DISABLED")):
        raise SystemExit("Install standard 64-bit Python 3.12 or 3.13 for Windows from python.org.")

    data = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "Usage Meter"
    runtime = data / "runtime"
    python = runtime / "Scripts/python.exe"
    if data.is_symlink() or data.is_junction() or runtime.is_symlink() or runtime.is_junction():
        raise ValueError("Unexpected installation directory link")
    if Path(sys.executable) == python:
        finish(not args.no_shortcuts)
        return

    if not python.is_file():
        print("Creating the Usage Meter environment...", flush=True)
        subprocess.run([sys.executable, "-I", "-m", "venv", str(runtime)], check=True)
    subprocess.run([str(python), "-I", "-m", "pip", "--isolated", "install",
                    "--disable-pip-version-check", "--only-binary=:all:", "--require-hashes",
                    "-r", str(SOURCE / "requirements.txt")], check=True)
    subprocess.run([str(python), "-E", "-s", str(SOURCE / "install.py"), *sys.argv[1:]], check=True)


if __name__ == "__main__":
    install()
