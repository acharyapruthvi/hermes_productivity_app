import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

import main_window
from tests.qt_cleanup import dispose


class PetTimerIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.config_dir = Path(self.temp_dir.name)
        self.config_patch = patch.object(main_window, "CONFIG_DIR", self.config_dir)
        self.data_patch = patch.object(main_window, "DATA_FILE", self.config_dir / "app_data.json")
        self.config_patch.start()
        self.data_patch.start()
        self.cal_patch = patch.object(main_window.ProductivityMainWindow, "load_calendar_range", lambda *a: None)
        self.cal_patch.start()
        self.addCleanup(self.cal_patch.stop)
        self.window = main_window.ProductivityMainWindow(auto_plan=False)
        self.window.play_chime = lambda mode="work": None
        self.window.ask_what_was_done = lambda: None

    def tearDown(self):
        self.window.pomo_timer.stop()
        self.window.wait_for_workers()  # a weather thread still running at teardown aborts the process
        dispose(self.window)
        self.data_patch.stop()
        self.config_patch.stop()
        self.temp_dir.cleanup()

    def test_timer_controls_drive_pet_state(self):
        self.assertEqual(self.window.pet.state, "idle")

        self.window.toggle_timer()
        self.assertEqual(self.window.pet.state, "focus")

        self.window.toggle_timer()
        self.assertEqual(self.window.pet.state, "paused")

        self.window.reset_timer()
        self.assertEqual(self.window.pet.state, "idle")

        self.window.toggle_pomodoro_mode()
        self.assertEqual(self.window.pet.state, "break")

    def test_session_completion_changes_pet_and_break_end_calls_user_back(self):
        self.window.toggle_timer()
        self.window.remaining = 1
        self.window.tick()
        self.assertEqual(self.window.pet.state, "break")
        self.assertIn("break", self.window.pet.message.lower())

        self.window.remaining = 1
        self.window.tick()
        self.assertEqual(self.window.pet.state, "alert")
        self.assertIn("back to work", self.window.pet.message.lower())

    def test_adding_a_task_makes_pet_celebrate(self):
        self.window.auto_split.setChecked(False)
        self.window.task_input.setText("Write LPSC abstract")
        self.window.add_task()

        self.assertEqual(self.window.pet.state, "celebrate")
        self.assertIn("Write LPSC abstract", self.window.pet.message)

    def test_completing_a_task_makes_pet_celebrate(self):
        self.window.auto_split.setChecked(False)
        self.window.task_input.setText("Write LPSC abstract")
        self.window.add_task()
        self.window.pet.set_state("idle")

        self.window.tasks_list.item(0).setCheckState(Qt.CheckState.Checked)

        self.assertEqual(self.window.pet.state, "celebrate")
        self.assertIn("Write LPSC abstract", self.window.pet.message)
        self.assertIn("done", self.window.pet.message.lower())

    def test_focus_message_names_the_selected_task(self):
        self.window.auto_split.setChecked(False)
        self.window.task_input.setText("Write LPSC abstract")
        self.window.add_task()
        self.window.tasks_list.setCurrentRow(0)

        self.window.toggle_timer()

        self.assertEqual(self.window.pet.state, "focus")
        self.assertIn("Write LPSC abstract", self.window.pet.message)

    def test_changing_selected_task_updates_an_active_focus_pet(self):
        self.window.auto_split.setChecked(False)
        for title in ("Write LPSC abstract", "Draft LPSC figures"):
            self.window.task_input.setText(title)
            self.window.add_task()
        self.window.tasks_list.setCurrentRow(0)
        self.window.toggle_timer()

        self.window.tasks_list.setCurrentRow(1)

        self.assertEqual(self.window.pet.state, "focus")
        self.assertIn("Draft LPSC figures", self.window.pet.message)
        self.assertNotIn("Write LPSC abstract", self.window.pet.message)

    def test_off_task_nudge_makes_pet_call_user_back_to_work(self):
        message = "Focus timer: 12 min left. You have 8 min on entertainment."
        with patch.object(main_window.QMessageBox, "show"), patch.object(main_window.QApplication, "beep"):
            self.window.show_nudge(message)

        self.assertEqual(self.window.pet.state, "alert")
        self.assertIn("back to work", self.window.pet.message.lower())
        self.assertIn(message, self.window.pet.message)


if __name__ == "__main__":
    unittest.main()
