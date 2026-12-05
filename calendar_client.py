"""Reads today's Google Calendar events through Hermes' google-workspace script."""
import json, os, shutil, subprocess, sys
from datetime import datetime, timedelta
from pathlib import Path
from PyQt6.QtCore import QThread, pyqtSignal

HERMES_HOME = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "hermes"
SCRIPT = HERMES_HOME / "skills/productivity/google-workspace/scripts/google_api.py"


def _python():
    """Find a Python that has the Google libraries (Hermes' own environment)."""
    for py in sorted(HERMES_HOME.glob("installs/*/environments/*/venv/Scripts/python.exe"),
                     key=lambda p: p.stat().st_mtime, reverse=True):
        if (py.parent.parent / "Lib/site-packages/googleapiclient").exists():
            return str(py)
    return shutil.which("python") or sys.executable


def fetch_events(days=1):
    """Return events from now until the end of today (days=1), as a list of dicts."""
    if not SCRIPT.exists():
        raise RuntimeError("Google Workspace skill not found")
    now = datetime.now().astimezone()
    end = (now + timedelta(days=days - 1)).replace(hour=23, minute=59, second=0, microsecond=0)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    r = subprocess.run(
        [_python(), str(SCRIPT), "calendar", "list", "--start", start.isoformat(),
         "--end", end.isoformat(), "--max", "30"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        creationflags=0x08000000 if sys.platform == "win32" else 0)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[-300:] or "calendar failed")
    try:
        return json.loads(r.stdout)
    except ValueError:
        raise RuntimeError("Unexpected calendar reply: " + r.stdout.strip()[:200])


def fmt_time(iso):
    try:
        return datetime.fromisoformat(iso).strftime("%I:%M %p").lstrip("0")
    except ValueError:
        return "All day"


def events_for_prompt(events):
    lines = []
    for e in events:
        s, en = e.get("start", ""), e.get("end", "")
        when = "all day" if len(s) <= 10 else f"{fmt_time(s)}-{fmt_time(en)}"
        lines.append(f"- {when}: {e.get('summary', '(no title)')}")
    return "\n".join(lines)


class CalendarJob(QThread):
    done = pyqtSignal(list)
    failed = pyqtSignal(str)

    def run(self):
        try:
            self.done.emit(fetch_events())
        except Exception as exc:  # noqa
            self.failed.emit(str(exc))


def create_event(summary, start_dt, minutes, category=""):
    """Create an event in Google Calendar. start_dt is a naive local datetime."""
    start = start_dt.astimezone()
    end = start + timedelta(minutes=minutes)
    r = subprocess.run(
        [_python(), str(SCRIPT), "calendar", "create", "--summary", summary,
         "--start", start.isoformat(), "--end", end.isoformat()]
        + (["--description", f"[category: {category}]"] if category else []),
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        creationflags=0x08000000 if sys.platform == "win32" else 0)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[-300:] or "could not create event")


class CreateEventJob(QThread):
    done = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, summary, start_dt, minutes, category=""):
        super().__init__()
        self.args = (summary, start_dt, minutes, category)

    def run(self):
        try:
            create_event(*self.args)
            self.done.emit()
        except Exception as exc:  # noqa
            self.failed.emit(str(exc))


def fetch_range(start_d, end_d):
    """Events from start_d (inclusive) to end_d (exclusive); dates are datetime.date."""
    if not SCRIPT.exists():
        raise RuntimeError("Google Workspace skill not found")
    s = datetime(start_d.year, start_d.month, start_d.day).astimezone()
    e = datetime(end_d.year, end_d.month, end_d.day).astimezone()
    r = subprocess.run(
        [_python(), str(SCRIPT), "calendar", "list", "--start", s.isoformat(),
         "--end", e.isoformat(), "--max", "250"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
        creationflags=0x08000000 if sys.platform == "win32" else 0)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[-300:] or "calendar failed")
    try:
        return json.loads(r.stdout)
    except ValueError:
        raise RuntimeError("Unexpected calendar reply: " + r.stdout.strip()[:200])


class RangeJob(QThread):
    done = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(self, start_d, end_d):
        super().__init__()
        self.rng = (start_d, end_d)

    def run(self):
        try:
            self.done.emit(fetch_range(*self.rng))
        except Exception as exc:  # noqa
            self.failed.emit(str(exc))


class BatchEventsJob(QThread):
    """Create several events: items = [(summary, naive_datetime, minutes, category)]."""
    done = pyqtSignal(int, list)  # created count, error messages

    def __init__(self, items):
        super().__init__()
        self.items = items

    def run(self):
        n, errs = 0, []
        for it in self.items:
            try:
                create_event(*it)
                n += 1
            except Exception as exc:  # noqa
                errs.append(f"{it[0]}: {exc}"[:120])
        self.done.emit(n, errs)



def delete_event(event_id):
    """Delete an event from the primary Google Calendar."""
    r = subprocess.run(
        [_python(), str(SCRIPT), "calendar", "delete", event_id],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        creationflags=0x08000000 if sys.platform == "win32" else 0)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[-300:] or "could not delete event")


class DeleteEventJob(QThread):
    done = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, event_id):
        super().__init__()
        self.event_id = event_id

    def run(self):
        try:
            delete_event(self.event_id)
            self.done.emit()
        except Exception as exc:  # noqa
            self.failed.emit(str(exc))
