import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QMessageBox

import main_window
import review_view
from tests.qt_cleanup import dispose


class DailyReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        d = Path(self.temp_dir.name)
        self.patches = [patch.object(main_window, "CONFIG_DIR", d),
                        patch.object(main_window, "DATA_FILE", d / "app_data.json"),
                        patch.object(main_window.ProductivityMainWindow, "load_calendar_range", lambda *a: None)]
        for p in self.patches:
            p.start()
        self.w = main_window.ProductivityMainWindow(auto_plan=False)
        self.w.play_chime = lambda mode="work": None
        self.w.ask_what_was_done = lambda: None
        self.w.enqueue = lambda *a: self.enqueued.append(a)
        self.enqueued = []
        self.w.auto_split.setChecked(False)

    def tearDown(self):
        dispose(self.w)
        for p in self.patches:
            p.stop()
        self.temp_dir.cleanup()

    def add(self, title):
        self.w.task_input.setText(title)
        self.w.add_task()

    def test_checking_a_task_is_recorded_and_survives_clear_done(self):
        self.add("Write abstract")
        self.w.tasks_list.item(0).setCheckState(Qt.CheckState.Checked)
        self.w.clear_done()
        s = review_view.day_stats(self.w.data, date.today())
        self.assertEqual(s["done"], ["Write abstract"])

    def test_unchecking_removes_it_again(self):
        self.add("Write abstract")
        self.w.tasks_list.item(0).setCheckState(Qt.CheckState.Checked)
        self.w.tasks_list.item(0).setCheckState(Qt.CheckState.Unchecked)
        self.assertEqual(self.w.day_record()["done"], [])

    def test_finished_session_adds_focus_minutes(self):
        self.w.toggle_timer()
        self.w.remaining = 1
        self.w.tick()
        rec = self.w.day_record()
        self.assertEqual(rec["sessions"], 1)
        self.assertEqual(rec["focus_minutes"], main_window.POMODORO_WORK_DURATION_MINUTES)

    def test_rollover_saves_yesterday(self):
        self.add("Done thing")
        self.add("Open thing")
        self.w.tasks_list.item(0).setCheckState(Qt.CheckState.Checked)
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        self.w.data["history"][yesterday] = self.w.data["history"].pop(date.today().isoformat())
        self.w.data["day"] = yesterday
        self.w.data["sessions"] = 2
        self.w.new_day_rollover()
        rec = self.w.data["history"][yesterday]
        self.assertEqual(rec["done"], ["Done thing"])
        self.assertEqual(rec["left"], ["Open thing"])
        self.assertEqual(rec["sessions"], 2)
        self.assertEqual([t["title"] for t in self.w.data["tasks"]], ["Open thing"])

    def test_streak_counts_consecutive_active_days(self):
        h = self.w.data["history"]
        for i in (1, 2, 3, 5):
            h[(date.today() - timedelta(days=i)).isoformat()] = {"sessions": 1, "done": []}
        self.assertEqual(review_view.streak(self.w.data, date.today()), 3)

    def test_review_request_and_apply(self):
        self.add("Old stale task")
        self.add("Keep me")
        self.w.show_page("review")
        self.w.review_page.request_review()
        kind, prompt, ctx = self.enqueued[-1]
        self.assertEqual(kind, "review")
        self.assertIn("Old stale task", prompt)
        self.w.on_job_done("review", {"summary": "Solid day.", "wins": ["Shipped it"], "keep": ["Keep me"],
                                      "drop": ["Old stale task"], "tomorrow": [{"title": "Plan sprint", "minutes": 20}],
                                      "tip": "Start with the hardest task."}, ctx)
        r = self.w.day_record()["review"]
        self.assertEqual(r["summary"], "Solid day.")
        self.assertEqual(self.w.pet.state, "celebrate")
        page = self.w.review_page
        self.assertFalse(page.add_btn.isHidden())
        page.add_tomorrow()
        self.assertIn("Plan sprint", [t["title"] for t in self.w.data["tasks"]])
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            page.drop_stale()
        self.assertNotIn("Old stale task", [t["title"] for t in self.w.data["tasks"]])

    def test_evening_nudge_once(self):
        self.w.data["review_hour"] = 0
        self.w.check_review_time()
        self.assertEqual(self.w.nav["review"][3].text(), "●")
        self.assertIn("review", self.w.pet.message.lower() + self.w.pet.speech.text().lower())
        self.w.pet.set_state("focus")
        self.w.check_review_time()  # already nudged today
        self.assertEqual(self.w.pet.state, "focus")


if __name__ == "__main__":
    unittest.main()
