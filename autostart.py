"""Start Hermes when you log in to Windows (a shortcut in the Startup folder).

The shortcut runs `pythonw main_window.py --minimized`, so there's no console window and
the app starts in the system tray, ready for your Mac to connect.
"""
import os
import subprocess
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
SHORTCUT = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup/Hermes.lnk"


def supported():
    return sys.platform == "win32" and bool(os.environ.get("APPDATA"))


def pythonw():
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def is_enabled():
    return supported() and SHORTCUT.exists()


def _ps_quote(s):
    return "'" + str(s).replace("'", "''") + "'"


def enable():
    if not supported():
        raise RuntimeError("Start at login is only set up automatically on Windows")
    script = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut(" + _ps_quote(SHORTCUT) + ");"
        "$s.TargetPath = " + _ps_quote(pythonw()) + ";"
        "$s.Arguments = " + _ps_quote(f'"{APP_DIR / "main_window.py"}" --minimized') + ";"
        "$s.WorkingDirectory = " + _ps_quote(APP_DIR) + ";"
        "$s.Description = 'Hermes Productivity Hub';"
        "$s.Save()"
    )
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, text=True, timeout=30, creationflags=0x08000000)
    if r.returncode != 0 or not SHORTCUT.exists():
        raise RuntimeError((r.stderr or r.stdout).strip()[-200:] or "could not create the shortcut")


def disable():
    try:
        SHORTCUT.unlink()
    except FileNotFoundError:
        pass


if __name__ == "__main__":
    if "--off" in sys.argv:
        disable()
        print("Start at login: off")
    else:
        enable()
        print(f"Start at login: on ({SHORTCUT})")
