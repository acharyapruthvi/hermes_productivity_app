"""Focus watcher: notices what window you're in and nudges you back to your to-do list.

Everything stays on this computer. Only per-app time totals are saved (no keystrokes,
no screenshots, no window titles). Checks only run while the Focus timer is running
in work mode.
"""
import ctypes
import sys
import time
from ctypes import wintypes
from datetime import date

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

POLL_SECONDS = 5
OFF_TASK_LIMIT = 3 * 60      # on a distracting site/app this long -> nudge
IDLE_LIMIT = 5 * 60          # no mouse/keyboard this long during work -> nudge
NO_PROGRESS_LIMIT = 40 * 60  # work this long without ticking anything off -> nudge
COOLDOWN = 8 * 60            # minimum gap between nudges

DEFAULT_DISTRACTIONS = [
    "youtube", "netflix", "reddit", "twitter", "x.com", "facebook", "instagram",
    "tiktok", "twitch", "steam", "discord", "disneyplus", "hulu", "9gag",
]


def _foreground():
    """Return (process_name, window_title) of the active window, or ('', '')."""
    if sys.platform != "win32":
        return "", ""
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    hwnd = u32.GetForegroundWindow()
    if not hwnd:
        return "", ""
    n = u32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    u32.GetWindowTextW(hwnd, buf, n + 1)
    pid = wintypes.DWORD()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    exe = ""
    h = k32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if h:
        size = wintypes.DWORD(520)
        path = ctypes.create_unicode_buffer(520)
        if k32.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(size)):
            exe = path.value.replace("\\", "/").rsplit("/", 1)[-1]
        k32.CloseHandle(h)
    return exe, buf.value


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def idle_seconds():
    if sys.platform != "win32":
        return 0
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info))
    return (ctypes.windll.kernel32.GetTickCount() - info.dwTime) / 1000.0


class ActivityWatcher(QObject):
    nudge = pyqtSignal(str)

    def __init__(self, data, is_working, open_task, tasks_done, parent=None):
        """data: app data dict. is_working(): True while focus timer runs in work mode.
        open_task(): title of top unfinished task or ''. tasks_done(): count of done tasks."""
        super().__init__(parent)
        self.data, self.is_working = data, is_working
        self.open_task, self.tasks_done = open_task, tasks_done
        self.enabled = bool(data.get("watch_enabled", False))
        self.off_since = None
        self.work_since = None
        self.done_at_start = 0
        self.last_nudge = 0.0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(POLL_SECONDS * 1000)

    def set_enabled(self, on):
        self.enabled = on
        self.data["watch_enabled"] = on
        self.off_since = self.work_since = None

    def distractions(self):
        return [w.lower() for w in self.data.get("distractions", DEFAULT_DISTRACTIONS)]

    def log(self, app):
        day = self.data.setdefault("activity", {})
        today = day.setdefault(date.today().isoformat(), {})
        today[app] = today.get(app, 0) + POLL_SECONDS
        for old in sorted(day)[:-14]:  # keep two weeks
            del day[old]

    def poll(self):
        if not self.enabled:
            return
        exe, title = _foreground()
        idle = idle_seconds()
        if exe and idle < IDLE_LIMIT:
            self.log(exe)
        now = time.time()
        if not self.is_working():
            self.off_since = self.work_since = None
            return
        if self.work_since is None:
            self.work_since, self.done_at_start = now, self.tasks_done()
        if self.tasks_done() > self.done_at_start:
            self.work_since, self.done_at_start = now, self.tasks_done()

        hay = (exe + " " + title).lower()
        hit = next((w for w in self.distractions() if w in hay), None)
        distracted = hit is not None
        if hit:
            self.last_hit = hit
        self.off_since = (self.off_since or now) if distracted else None

        task = self.open_task()
        goal = f' Next up: "{task}".' if task else ""
        msg = None
        if self.off_since and now - self.off_since >= OFF_TASK_LIMIT:
            mins = int((now - self.off_since) // 60)
            msg = f"You've been on {getattr(self, 'last_hit', 'a distraction')} for {mins} min while your focus timer is running.{goal}"
        elif idle >= IDLE_LIMIT:
            msg = f"No activity for {int(idle // 60)} min but your focus timer is running. Still there?{goal}"
        elif now - self.work_since >= NO_PROGRESS_LIMIT:
            msg = f"{int((now - self.work_since) // 60)} min of work without ticking anything off. Update your to-do list.{goal}"
        if msg and now - self.last_nudge >= COOLDOWN:
            self.last_nudge = now
            self.off_since = None
            self.work_since = now
            self.nudge.emit(msg)
