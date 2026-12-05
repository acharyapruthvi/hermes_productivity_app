"""Isolated live desktop/web verification harness; never touches real app data."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["HERMES_ACCESS_KEY"] = "isolated-live-verification-key"
import socket
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import main_window as mw
import web_server

scratch = Path(r"C:\Users\DaVinci\AppData\Local\hermes\cache\scratch")
work = Path(tempfile.mkdtemp(prefix="hermes-live-verify-", dir=scratch))
mw.CONFIG_DIR = work
mw.DATA_FILE = work / "app_data.json"
web_server.tailscale_ip = lambda: None  # loopback-only disposable verification server

app = QApplication.instance() or QApplication([])
app.setApplicationName("Hermes isolated verification")
with patch.object(mw.ProductivityMainWindow, "load_calendar_range", lambda *args: None):
    window = mw.ProductivityMainWindow(auto_plan=False)
window.close_notification = lambda *args, **kwargs: None
project = window.create_project("Live verification project", "Disposable browser and desktop checks")
window.select_project(project["id"])
window.auto_split.setChecked(False)
window.task_input.setText("Verify project deletion and undo")
window.add_task()

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
window.data["web_port"] = port
window.enable_web(True)
window.show()

shot = ROOT / "_live_desktop.png"
def capture():
    window.grab().save(str(shot))
    print(f"SCREENSHOT={shot}", flush=True)
QTimer.singleShot(1500, capture)
print(f"READY port={port} data={work} project={project['id']}", flush=True)
try:
    app.exec()
finally:
    if window.web is not None:
        window.web.stop()
    window._closed = True
    for name in ("pomo_timer", "sync_timer", "review_timer", "checkin_timer", "cal_refresh"):
        timer = getattr(window, name, None)
        if timer is not None:
            timer.stop()
    window.pet.stop_media_watching()
    window.queue.clear()
    window.weather.close()
