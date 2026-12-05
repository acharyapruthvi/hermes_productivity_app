"""Visible-desktop smoke check for Pixel; uses temporary app data."""
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication

import main_window


def settle(app, seconds=0.12):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def main():
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.gettempdir()) / "pixel-visual-smoke"
    output.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(main_window.STYLE)

    with tempfile.TemporaryDirectory() as temp_dir:
        data_file = Path(temp_dir) / "app_data.json"
        with patch.object(main_window, "CONFIG_DIR", Path(temp_dir)), patch.object(main_window, "DATA_FILE", data_file):
            window = main_window.ProductivityMainWindow(auto_plan=False)
            # Keep the visual check offline: both background loads start after 200 ms.
            window.load_calendar_range = lambda *args: None
            window.weather.refresh_weather = lambda: None
            window.play_chime = lambda mode="work": None
            window.ask_what_was_done = lambda: None
            window.resize(1200, 800)
            window.show()
            settle(app)

            window.auto_split.setChecked(False)
            window.task_input.setText("Draft LPSC figures")
            window.add_task()
            window.tasks_list.setCurrentRow(0)
            window.toggle_timer()
            settle(app)
            window.grab().save(str(output / "app-focus.png"))
            window.pet.grab().save(str(output / "pet-focus.png"))

            window.reset_timer()
            window.toggle_pomodoro_mode()
            settle(app)
            window.pet.grab().save(str(output / "pet-break.png"))

            window.pet.set_state("alert", "Back to work! Pixel is ready when you are.")
            settle(app)
            window.pet.grab().save(str(output / "pet-alert.png"))

            for name in ("app-focus.png", "pet-focus.png", "pet-break.png", "pet-alert.png"):
                path = output / name
                if not path.exists() or path.stat().st_size == 0:
                    raise RuntimeError(f"Screenshot was not created: {path}")
                print(path)
            window.close()
            settle(app)


if __name__ == "__main__":
    main()
