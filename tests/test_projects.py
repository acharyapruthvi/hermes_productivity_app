import copy
import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QMessageBox, QPushButton

import focus_groups as fg
import main_window as mw
import weather_widget
from tests.qt_cleanup import dispose
from projects_view import TaskDetailsDialog


class ProjectWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_dir, self.old_file = mw.CONFIG_DIR, mw.DATA_FILE
        mw.CONFIG_DIR = Path(self.tmp.name)
        mw.DATA_FILE = mw.CONFIG_DIR / "app_data.json"
        self.weather = patch.object(mw.ProductivityMainWindow, "load_calendar_range", lambda *a: None)
        self.weather.start()
        self.w = mw.ProductivityMainWindow(auto_plan=False)
        self.w.close_notification = lambda *a, **k: None

    def tearDown(self):
        self.w.pomo_timer.stop()
        self.w.sync_timer.stop()
        self.w.cal_refresh.stop()
        self.w.wait_for_workers()
        dispose(self.w)
        self.weather.stop()
        mw.CONFIG_DIR, mw.DATA_FILE = self.old_dir, self.old_file
        self.tmp.cleanup()

    def test_new_tasks_inherit_selected_project(self):
        project = self.w.create_project("Mars spectroscopy", "Finish the LPSC analysis")
        self.w.select_project(project["id"])
        self.w.task_input.setText("Fit the calibration spectra")
        self.w.auto_split.setChecked(False)
        self.w.add_task()
        task = self.w.data["tasks"][-1]
        self.assertEqual(task["project_id"], project["id"])
        self.assertEqual(task["minutes"], 25)
        self.assertEqual(task["actual_minutes"], 0)
        self.assertEqual(self.w.projects_page.visible_tasks(), [task])
    def test_quick_add_parses_research_metadata(self):
        project = self.w.create_project("LPSC", "Conference abstract")
        self.w.select_project(project["id"])
        self.w.auto_split.setChecked(False)
        self.w.task_input.setText("Draft calibration section for 45m tomorrow 14:00 #LPSC !high every week")
        self.w.add_task()
        task = self.w.data["tasks"][0]
        self.assertEqual(task["title"], "Draft calibration section for")
        self.assertEqual(task["minutes"], 45)
        self.assertEqual(task["priority"], "high")
        self.assertEqual(task["repeat"], "weekly")
        self.assertEqual(task["project_id"], project["id"])
        self.assertTrue(task["due"].endswith("T14:00"))

    def test_completed_focus_session_updates_actual_effort(self):
        self.w.auto_split.setChecked(False)
        self.w.task_input.setText("Analyze spectra 25m")
        self.w.add_task()
        task = self.w.data["tasks"][0]
        self.w.tasks_list.setCurrentRow(0)
        self.w.pomodoro_mode = "work"
        self.w.remaining = 1
        with patch.object(self.w, "play_chime"), patch.object(self.w, "notify"), patch.object(self.w, "ask_what_was_done"):
            self.w.tick()
        self.assertEqual(task["actual_seconds"], 25 * 60)
        self.assertEqual(task["actual_minutes"], 25)
        self.assertEqual(self.w.data["sessions"], 1)

    def test_completing_repeating_task_creates_next_occurrence(self):
        project = self.w.create_project("Observing", "Weekly instrument checks")
        self.w.select_project(project["id"])
        self.w.auto_split.setChecked(False)
        self.w.task_input.setText("Check calibration every week")
        self.w.add_task()
        original = self.w.data["tasks"][0]
        original["due"] = "2026-12-03T09:00"
        self.w.tasks_list.item(0).setCheckState(Qt.CheckState.Checked)
        self.assertTrue(original["done"])
        following = next(t for t in self.w.data["tasks"] if t["id"] != original["id"])
        self.assertFalse(following["done"])
        self.assertEqual(following["due"], "2026-12-10T09:00")
        self.assertEqual(following["repeat"], "weekly")
        self.assertEqual(following["project_id"], project["id"])

    def test_due_task_reminder_fires_only_once(self):
        self.w.auto_split.setChecked(False)
        self.w.task_input.setText("Submit abstract tomorrow 14:00")
        self.w.add_task()
        task = self.w.data["tasks"][0]
        now = datetime.fromisoformat(task["due"]) - timedelta(minutes=5)
        with patch.object(self.w, "notify") as notify:
            self.w.check_task_reminders(now)
            self.w.check_task_reminders(now)
        notify.assert_called_once()
        self.assertTrue(task["reminded_at"])

    def test_task_details_round_trip_planning_fields(self):
        project = self.w.create_project("LPSC", "Conference abstract")
        task = mw.new_task("Draft abstract", 45)
        task.update({"project_id": project["id"], "due": "2026-12-04T14:00",
                     "repeat": "weekly", "reminder_minutes": 30,
                     "scheduled_start": "2026-12-04T09:00"})
        dialog = TaskDetailsDialog(self.w, task, self.w.data["projects"])
        dialog.apply(task)
        self.assertEqual(task["due"], "2026-12-04T14:00")
        self.assertEqual(task["repeat"], "weekly")
        self.assertEqual(task["reminder_minutes"], 30)
        self.assertEqual(task["scheduled_start"], "2026-12-04T09:00")
        dialog.deleteLater()

    def test_research_template_creates_tasks_in_project(self):
        project = self.w.create_project("LPSC", "Conference abstract")
        created = self.w.add_template_tasks("Conference abstract", project["id"])
        self.assertEqual(len(created), 5)
        self.assertTrue(all(task["project_id"] == project["id"] for task in created))
        self.assertEqual(created[0]["title"], "Define the research question and main result")

    def test_project_scheduling_places_tasks_in_free_time(self):
        project = self.w.create_project("LPSC", "Conference abstract")
        for title in ("Draft abstract", "Make figure"):
            task = mw.new_task(title, 30)
            task["project_id"] = project["id"]
            self.w.data["tasks"].append(task)
        self.w.calendar_events = [{"start": "2026-12-03T09:00", "end": "2026-12-03T10:00"}]
        result = self.w.schedule_project_tasks(project["id"], day=date(2026, 12, 3))
        self.assertEqual([block["start"] for block in result["blocks"]],
                         ["2026-12-03T10:00", "2026-12-03T10:30"])
        self.assertFalse(result["overcommitted"])

    # ---- AI suggest (used to crash: project["name"] on projects that only have "title")
    def test_ai_suggest_builds_prompt_for_project_made_in_app(self):
        project = self.w.create_project("MARCI MOC", "Seasonal cap mosaics")
        with patch.object(self.w, "enqueue") as enqueue:
            self.w.generate_project_tasks(project["id"])
        kind, prompt, ctx = enqueue.call_args.args
        self.assertEqual((kind, ctx), ("project_tasks", project["id"]))
        self.assertIn('"MARCI MOC"', prompt)
        self.assertIn('"groups"', prompt)
        self.assertNotIn("\\n", prompt)

    def test_ai_suggest_creates_groups_and_tasks(self):
        project = self.w.create_project("MARCI MOC", "")
        answer = {"groups": [{"title": "Figures", "tasks": [{"title": "Plot cap edge", "minutes": 30},
                                                            {"title": "Caption", "minutes": 15}]},
                             {"title": "Writing", "tasks": [{"title": "Draft intro"}]}]}
        self.w.on_job_done("project_tasks", answer, project["id"])
        self.assertEqual([g["title"] for g in project["groups"]], ["Figures", "Writing"])
        figures = project["groups"][0]["id"]
        mine = [t for t in self.w.data["tasks"] if t["project_id"] == project["id"]]
        self.assertEqual([(t["title"], t["group_id"] == figures) for t in mine],
                         [("Plot cap edge", True), ("Caption", True), ("Draft intro", False)])
        self.w.on_job_done("project_tasks", answer, project["id"])  # asking again doesn't duplicate
        self.assertEqual(len([t for t in self.w.data["tasks"] if t["project_id"] == project["id"]]), 3)

    def test_quick_add_sets_project_and_group(self):
        project = self.w.create_project("MARCI MOC", "")
        self.w.auto_split.setChecked(False)
        self.w.task_input.setText("Plot spectra 20m #MARCI_MOC/Figures")
        self.w.add_task()
        task = self.w.data["tasks"][-1]
        self.assertEqual(task["project_id"], project["id"])
        self.assertEqual(fg.find_group(project, task["group_id"])["title"], "Figures")
        self.w.task_input.setText("Second plot #MARCI_MOC/figures")
        self.w.add_task()
        self.assertEqual(self.w.data["tasks"][-1]["group_id"], task["group_id"])  # same group, no duplicate
        self.assertEqual(len(project["groups"]), 1)

    # ---- Work on group
    def _group_with_tasks(self):
        project = self.w.create_project("MARCI MOC", "")
        group = fg.add_group(project, "Figures")
        for title, extra in (("Later", {}), ("Urgent", {"due": "2026-12-04T09:00"}), ("Other group", None)):
            t = mw.new_task(title, 25)
            t.update(project_id=project["id"], group_id=group["id"] if extra is not None else "", **(extra or {}))
            self.w.data["tasks"].append(t)
        self.w.render_tasks()
        return project, group

    def test_start_group_selects_next_task_and_starts_focus(self):
        project, group = self._group_with_tasks()
        self.w.start_group(project["id"], group["id"])
        self.assertEqual(self.w.data["active_group"]["group_id"], group["id"])
        self.assertTrue(self.w.pomo_timer.isActive())
        self.assertEqual(self.w.find_task(self.w.current_task_id())["title"], "Urgent")
        self.assertEqual(self.w.tasks_list.item(0).text(), "Urgent")  # group's tasks first
        self.assertIn("Working on: MARCI MOC → Figures", self.w.banner_text.text())
        self.assertFalse(self.w.banner.isHidden())

    def test_ticking_off_moves_on_and_finishing_the_group_exits(self):
        project, group = self._group_with_tasks()
        self.w.start_group(project["id"], group["id"])
        self.w.tasks_list.item(0).setCheckState(Qt.CheckState.Checked)  # Urgent
        QApplication.processEvents()
        self.assertEqual(self.w.find_task(self.w.current_task_id())["title"], "Later")
        row = next(i for i in range(self.w.tasks_list.count()) if self.w.tasks_list.item(i).text() == "Later")
        with patch.object(self.w, "notify") as notify:
            self.w.tasks_list.item(row).setCheckState(Qt.CheckState.Checked)
            QApplication.processEvents()
        self.assertIsNone(self.w.data["active_group"])
        self.assertEqual(self.w.pet.state, "celebrate")
        notify.assert_called_once()

    def test_focus_time_is_logged_per_group(self):
        project, group = self._group_with_tasks()
        self.w.start_group(project["id"], group["id"])
        self.w.remaining = 1
        with patch.object(self.w, "play_chime"), patch.object(self.w, "notify"), \
                patch.object(self.w, "ask_what_was_done"):
            self.w.tick()
        rec = self.w.day_record()
        self.assertEqual(rec["group_minutes"], {"MARCI MOC → Figures": 25})
        self.assertTrue(self.w.data["checkin"]["last_focus_end"])
        self.assertEqual(len(self.w.data["focus_log"]), 1)

    # ---- afternoon check and replan
    def test_afternoon_check_offers_a_group_once_per_gap(self):
        project, group = self._group_with_tasks()
        now = datetime(2026, 12, 3, 15, 0)
        with patch.object(mw.activity_watch, "idle_seconds", return_value=20), \
                patch.object(self.w, "notify") as notify:
            self.assertTrue(self.w.check_afternoon(now))
            self.assertFalse(self.w.check_afternoon(now + timedelta(minutes=5)))
        notify.assert_called_once()
        self.assertEqual(self.w.pet.state, "alert")
        self.assertIn("Figures has 2 tasks (50 min). Start?", self.w.banner_text.text())
        start = self.w.banner_buttons[0]
        self.assertEqual(start.text(), "Start")
        start.click()
        self.assertEqual(self.w.data["active_group"]["group_id"], group["id"])

    def test_overload_check_runs_once_and_only_when_over(self):
        for i in range(6):
            self.w.data["tasks"].append(mw.new_task(f"Task {i}", 30))
        now = datetime(2026, 12, 3, 16, 0)
        with patch.object(self.w, "notify") as notify:
            self.assertTrue(self.w.check_overload(now))   # 180 min of work, 60 min left
            self.assertFalse(self.w.check_overload(now + timedelta(minutes=5)))
        self.assertIn("~120 min over", notify.call_args.args[1])

    def test_replan_changes_nothing_until_confirmed(self):
        keep, move = mw.new_task("Keep me", 25), mw.new_task("Move me", 25)
        self.w.data["tasks"] += [keep, move]
        with patch.object(self.w, "enqueue") as enqueue:
            self.w.replan_rest_of_day()
        self.assertEqual(enqueue.call_args.args[0], "replan")
        self.w.on_job_done("replan", {"keep": [keep["id"]], "defer": [move["id"]], "note": "Too much."}, None)
        self.assertFalse(move.get("due"))
        box = self.w._replan_box
        box.button(QMessageBox.StandardButton.Yes).click()
        self.assertTrue(move["due"].endswith("T09:00"))
        self.assertFalse(keep.get("due"))

    def test_backup_contains_current_research_projects(self):
        self.w.create_project("LPSC", "Conference abstract")
        backup = self.w.create_backup()
        self.assertTrue(backup.is_file())
        saved = json.loads(backup.read_text(encoding="utf-8"))
        self.assertEqual(saved["projects"][0]["title"], "LPSC")

    def test_clear_today_sets_tasks_aside_without_deleting(self):
        project = self.w.create_project("MARCI")
        group = fg.add_group(project, "Figures")
        a, b = mw.new_task("Plot edge", 30), mw.new_task("Reply to Sam", 10)
        a.update(project_id=project["id"], group_id=group["id"])
        self.w.data["tasks"] += [a, b]
        self.w.start_group(project["id"], group["id"])
        self.w.pomo_timer.stop()
        self.w.clear_today()
        self.assertEqual(self.w.tasks_list.count(), 0)
        self.assertEqual(len(self.w.data["tasks"]), 2)  # nothing deleted
        self.assertIsNone(self.w.active_group())
        self.assertEqual(self.w.banner_state()["kind"], "aside")
        self.assertEqual(self.w.clear_btn.text(), "Bring back")
        self.assertIn("set aside", self.w.empty_hint.text())
        self.w.select_project(project["id"])
        self.assertEqual(self.w.projects_page.visible_tasks(), [a])  # still in its project
        self.w.auto_split.setChecked(False)
        self.w.task_input.setText("Fix the printer")
        self.w.add_task()
        self.assertEqual([self.w.tasks_list.item(i).text() for i in range(self.w.tasks_list.count())],
                         ["Fix the printer"])
        saved = json.loads(mw.DATA_FILE.read_text(encoding="utf-8"))
        self.assertEqual(set(saved["today_aside"]["ids"]), {a["id"], b["id"]})
        self.w.bring_back_today()
        self.assertEqual(self.w.tasks_list.count(), 3)
        self.assertNotIn("today_aside", self.w.data)
        self.assertEqual(self.w.clear_btn.text(), "Clear")

    def test_set_aside_ends_with_the_day_and_when_starting_a_group(self):
        t = mw.new_task("Old task", 25)
        self.w.data["tasks"].append(t)
        self.w.data["today_aside"] = {"day": "2020-01-01", "ids": [t["id"]]}
        self.w.render_tasks()
        self.assertEqual(self.w.tasks_list.count(), 1)  # yesterday's Clear doesn't hide today's list
        project = self.w.create_project("P")
        group = fg.add_group(project, "G")
        t.update(project_id=project["id"], group_id=group["id"])
        self.w.clear_today()
        self.w.start_group(project["id"], group["id"])
        self.w.pomo_timer.stop()
        self.assertEqual(self.w.tasks_list.count(), 1)

    def test_clear_today_for_good_moves_tasks_off_until_put_back(self):
        project = self.w.create_project("MARCI")
        group = fg.add_group(project, "Figures")
        a, b = mw.new_task("Plot edge", 30), mw.new_task("Reply to Sam", 10)
        a.update(project_id=project["id"], group_id=group["id"])
        self.w.data["tasks"] += [a, b]
        self.w.render_tasks()
        self.assertEqual(self.w.move_off_today(), 2)
        self.assertEqual(self.w.tasks_list.count(), 0)
        self.assertEqual(len(self.w.data["tasks"]), 2)                  # nothing deleted
        self.assertIn("Today is clear", self.w.empty_hint.text())
        self.assertEqual(self.w.clear_btn.text(), "Clear")             # not "Bring back"
        self.assertEqual([t["title"] for t in self.w.cleared_tasks()], ["Plot edge", "Reply to Sam"])
        self.w.select_project(project["id"])
        self.assertEqual(self.w.projects_page.visible_tasks(), [a])    # still in its project
        # it lasts past today (unlike Set aside): a new window on the saved data still hides them
        saved = json.loads(mw.DATA_FILE.read_text(encoding="utf-8"))
        self.assertTrue(all(t.get("off_today") for t in saved["tasks"]))
        # new tasks show up as normal
        self.w.auto_split.setChecked(False)
        self.w.task_input.setText("Fix the printer")
        self.w.add_task()
        self.assertEqual(self.w.tasks_list.count(), 1)
        # put one back
        self.assertEqual(self.w.put_back_on_today([b["id"]]), 1)
        self.assertEqual(sorted(self.w.tasks_list.item(i).text() for i in range(self.w.tasks_list.count())),
                         ["Fix the printer", "Reply to Sam"])
        # starting the group brings its cleared tasks back
        self.w.start_group(project["id"], group["id"])
        self.w.pomo_timer.stop()
        self.assertNotIn("off_today", a)

    def test_clear_today_for_good_has_undo_and_set_aside_tasks_are_included(self):
        project = self.w.create_project("P")
        group = fg.add_group(project, "G")
        a, b = mw.new_task("A", 25), mw.new_task("B", 25)
        a.update(project_id=project["id"], group_id=group["id"])
        self.w.data["tasks"] += [a, b]
        self.w.start_group(project["id"], group["id"])
        self.w.pomo_timer.stop()
        self.w.clear_today()                                             # set aside first...
        self.w.move_off_today()                                          # ...then clear for good
        self.assertNotIn("today_aside", self.w.data)
        self.assertTrue(a.get("off_today") and b.get("off_today"))
        self.assertFalse(self.w._undo_toast.isHidden())
        self.w._undo_toast_button.click()                                # Undo
        self.assertNotIn("off_today", a)
        self.assertNotIn("off_today", b)
        self.assertEqual(len(self.w.aside_ids()), 2)                    # back to "set aside"
        self.w.move_off_today()
        self.w._expire_undo()
        with self.assertRaises(ValueError):
            self.w.undo_move_off_today()

    def test_task_details_show_on_today_checkbox(self):
        from projects_view import TaskDetailsDialog
        t = mw.new_task("Weekly sync", 25)
        t.update(off_today=True)
        dlg = TaskDetailsDialog(self.w, t, [])
        self.assertFalse(dlg.on_today.isChecked())
        dlg.on_today.setChecked(True)
        dlg.apply(t)
        self.assertNotIn("off_today", t)
        dlg.on_today.setChecked(False)
        dlg.apply(t)
        self.assertTrue(t["off_today"])
        dlg.deleteLater()

    # ---- Hermes Chat adds to Today
    def test_chat_reads_a_plain_text_list_when_hermes_skips_json(self):
        from hermes_client import chat_from_text
        text = ("Created 3 tasks for today:\n1. **Draft abstract structure** – LPSC outline with sections  \n"
                "2. Gather CRISM data - export footprints\n- Call mom (15 min)\nHope that helps!")
        data = chat_from_text(text)
        self.assertEqual([t["title"] for t in data["tasks"]],
                         ["Draft abstract structure", "Gather CRISM data", "Call mom (15 min)"])
        self.assertEqual(data["tasks"][2]["minutes"], 15)
        self.assertEqual(chat_from_text("Just a normal answer.")["tasks"], [])
        broken = chat_from_text('Here is the JSON: {"reply": "On it.", "tasks": [{"title": "Email Sam", '
                                '"minutes": 10}, {"title": "Buy milk"', )
        self.assertEqual(broken["reply"], "On it.")
        self.assertEqual([t["title"] for t in broken["tasks"]], ["Email Sam", "Buy milk"])
        from hermes_client import extract_json
        self.assertEqual(extract_json('{"reply": "ok", "tasks": [{"title": "A",},],}')["tasks"], [{"title": "A"}])
        with patch.object(self.w, "notify"):
            self.w.apply_chat(data)
        shown = [self.w.tasks_list.item(i).text() for i in range(self.w.tasks_list.count())]
        self.assertIn("Draft abstract structure", shown)
        self.assertIn("(Added 3 to Today.)", self.w.chat_history[-1][1])

    def test_chat_puts_cleared_tasks_back_on_today_instead_of_copying(self):
        a, b = mw.new_task("Draft LPSC abstract", 25), mw.new_task("Make CRISM figure", 25)
        self.w.data["tasks"] += [a, b]
        self.w.move_off_today()
        prompts = []
        with patch.object(self.w, "enqueue", lambda kind, prompt, ctx=None: prompts.append(prompt)):
            self.w.chat_input.setText("make my todos")
            self.w.send_chat()
        self.assertIn("On Today now:\n(empty)", prompts[0])
        self.assertIn("not on Today (in projects or cleared):\n- Draft LPSC abstract\n- Make CRISM figure", prompts[0])
        with patch.object(self.w, "notify"):
            self.w.apply_chat({"reply": "Here you go.", "today": ["draft lpsc abstract"],
                               "tasks": [{"title": "Make CRISM figure"}, {"title": "Email Sam", "minutes": 10},
                                         {"title": "Draft LPSC abstract."}]})  # near-copy: not added
        titles = [t["title"] for t in self.w.data["tasks"]]
        self.assertEqual(titles.count("Make CRISM figure"), 1)          # brought back, not copied
        self.assertNotIn("off_today", a)
        self.assertNotIn("off_today", b)
        shown = [self.w.tasks_list.item(i).text() for i in range(self.w.tasks_list.count())]
        self.assertEqual(sorted(shown), ["Draft LPSC abstract", "Email Sam", "Make CRISM figure"])
        self.assertIn("(Added 1 to Today. Put 2 back on Today.)", self.w.chat_history[-1][1])

    def test_task_ticked_off_mid_session_keeps_the_minutes_worked(self):
        a, b = mw.new_task("Write intro", 25), mw.new_task("Never timed", 10)
        self.w.data["tasks"] += [a, b]
        self.w.render_tasks()
        row = next(i for i in range(self.w.tasks_list.count())
                   if self.w.tasks_list.item(i).data(Qt.ItemDataRole.UserRole) == a["id"])
        self.w.tasks_list.setCurrentRow(row)
        self.w.pomodoro_mode = "work"
        for _ in range(130):
            self.w.tick()
        shown = []
        with patch.object(self.w.statusBar(), "showMessage", lambda m, *_: shown.append(m)):
            self.w.tasks_list.item(row).setCheckState(Qt.CheckState.Checked)
            self.assertEqual(a["actual_seconds"], 130)
            self.assertEqual(a["actual_minutes"], 2)
            self.assertIn("took 2m", " | ".join(shown))
            self.assertEqual(self.w.data["focus_log"][-1]["actual_seconds"], 130)
            item_b = next(self.w.tasks_list.item(i) for i in range(self.w.tasks_list.count())
                          if self.w.tasks_list.item(i).data(Qt.ItemDataRole.UserRole) == b["id"])
            item_b.setCheckState(Qt.CheckState.Checked)
        self.assertIn("No focus time", shown[-1])
        self.assertNotIn("took 0m", " | ".join(shown))

    def test_small_talk_keeps_the_chat_prompt_short_and_moves_nothing(self):
        a = mw.new_task("Draft LPSC abstract", 25)
        self.w.data["tasks"].append(a)
        self.w.move_off_today()
        sent = []
        with patch.object(self.w, "enqueue", lambda kind, prompt, ctx=None: sent.append((prompt, ctx))):
            self.w.chat_input.setText("hi, how are you?")
            self.w.send_chat()
        prompt, ctx = sent[0]
        self.assertNotIn("Draft LPSC abstract", prompt)
        self.assertEqual(ctx, {"existing": False})
        with patch.object(self.w, "notify"):  # a small model may still name tasks: ignore them
            self.w.apply_chat({"reply": "Hi!", "today": ["Draft LPSC abstract"]}, ctx)
        self.assertTrue(a.get("off_today"))
        self.assertEqual(self.w.chat_history[-1][1], "Hi!")

    def test_chat_says_so_when_hermes_claims_to_add_but_sends_nothing(self):
        with patch.object(self.w, "notify"):
            self.w.apply_chat({"reply": "Added those to your list!", "tasks": []})
        self.assertIn("Nothing was added", self.w.chat_history[-1][1])
        with patch.object(self.w, "notify"):
            self.w.apply_chat({"reply": "Mars has two moons.", "tasks": []})
        self.assertEqual(self.w.chat_history[-1][1], "Mars has two moons.")

    def test_schedule_today_and_ai_suggest_buttons_use_the_selected_project(self):
        project = self.w.create_project("Button project")
        task = mw.new_task("Plan me", 25)
        task["project_id"] = project["id"]
        self.w.data["tasks"].append(task)
        self.w.select_project(project["id"])
        self.w.projects_page.refresh()
        buttons = {b.text(): b for b in self.w.projects_page.findChildren(QPushButton)}
        calls = []
        with patch.object(self.w, "schedule_project_tasks", lambda pid: calls.append(("schedule", pid))), \
             patch.object(self.w, "generate_project_tasks", lambda pid: calls.append(("suggest", pid))):
            for text, b in buttons.items():
                if text.startswith("Schedule") or text.startswith("AI suggest"):
                    b.click()
        self.assertEqual(sorted(calls), [("schedule", project["id"]), ("suggest", project["id"])])
        result = self.w.schedule_project_tasks(self.w.projects_page.selected_project_id())
        self.assertIn("blocks", result)

    def test_schedule_today_brings_cleared_tasks_of_a_groupless_project_onto_today(self):
        project = self.w.create_project("Papers to Read")
        papers = [mw.new_task(f"Paper {i}", 40) for i in range(3)]
        other = mw.new_task("Unrelated", 25)
        for t in papers:
            t["project_id"] = project["id"]
            t["off_today"] = True          # moved off Today earlier
        self.w.data["tasks"] += papers + [other]
        self.w.data["today_aside"] = {"day": date.today().isoformat(), "ids": [papers[0]["id"], other["id"]]}
        self.w.select_project(project["id"])
        self.w.schedule_project_tasks(project["id"])
        self.w.render_tasks()
        shown = [self.w.tasks_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.w.tasks_list.count())]
        for t in papers:
            self.assertIn(t["id"], shown)
        self.assertNotIn(other["id"], shown)   # other set-aside tasks stay aside
        for t in papers:                        # never planned into time already gone
            if t.get("scheduled_start"):
                self.assertGreaterEqual(t["scheduled_start"], datetime.now().replace(second=0, microsecond=0).isoformat()[:16])

    def test_a_project_without_groups_can_be_worked_on(self):
        project = self.w.create_project("Papers to Read")
        task = mw.new_task("Read the glacier paper", 40)
        task["project_id"] = project["id"]
        task["off_today"] = True
        self.w.data["tasks"].append(task)
        summary = next((s for s in fg.group_summaries(self.w.data) if s["project_id"] == project["id"]), None)
        self.assertIsNotNone(summary, "Work on group should list a project whose tasks have no group")
        self.assertEqual(summary["title"], "All tasks")
        with patch.object(self.w, "toggle_timer", lambda: None):
            self.w.start_group(summary["project_id"], summary["group_id"])
        self.assertIsNotNone(self.w.active_group())
        self.assertNotIn("off_today", task)
        self.assertEqual(self.w.current_task_id(), task["id"])
        self.assertIn("Papers to Read → All tasks", fg.group_label(self.w.data, project["id"], ""))

    def test_project_delete_button_keeps_tasks_and_offers_immediate_undo(self):
        project = self.w.create_project("Disposable project")
        task = mw.new_task("Keep this task", 25)
        task["project_id"] = project["id"]
        self.w.data["tasks"].append(task)
        original_task = copy.deepcopy(task)
        self.w.select_project(project["id"])
        self.w.projects_page.refresh()

        delete = next((b for b in self.w.projects_page.findChildren(QPushButton)
                       if b.text() == "Delete project…"), None)
        self.assertIsNotNone(delete, "The desktop project panel needs a Delete project button")
        page = self.w.projects_page
        real_build = page.build_delete_box

        def build(p):
            box = real_build(p)
            box.exec = lambda: 0
            box.clickedButton = lambda: box.keep_button
            return box

        with patch.object(page, "build_delete_box", build):
            delete.click()
        self.assertEqual(self.w.data["projects"], [])
        self.assertEqual(task["project_id"], "")
        self.assertFalse(self.w._undo_toast.isHidden())
        self.assertIn("Disposable project", self.w._undo_toast_label.text())
        self.w._undo_toast_button.click()          # the toast's Undo
        self.assertEqual([p["id"] for p in self.w.data["projects"]], [project["id"]])
        self.assertEqual(self.w.data["tasks"], [original_task])
        self.assertEqual(self.w.data["tasks"][0]["project_id"], project["id"])
        self.assertIsNone(self.w._deleted_project_undo)

    def test_delete_project_keep_tasks_and_undo_restores_every_reference(self):
        from copy import deepcopy
        first = self.w.create_project("First")
        second = self.w.create_project("Second")
        group = fg.add_group(first, "Writing")
        task = mw.new_task("Draft", 30)
        task.update(project_id=first["id"], group_id=group["id"])
        other = mw.new_task("Other", 15)
        other["project_id"] = second["id"]
        self.w.data["tasks"] += [task, other]
        self.w.select_project(first["id"])
        self.w.data["active_group"] = {"project_id": first["id"], "group_id": group["id"]}
        self.w.render_tasks()
        self.w.tasks_list.setCurrentRow(0)
        self.w.pomo_timer.start(1000)
        self.w.remaining = 123
        self.w._replan_plan = {"keep": [], "defer": [task["id"]], "note": "x"}
        expected = deepcopy(self.w.data)

        self.w.delete_project(first["id"], keep_tasks=True)
        self.assertEqual([p["id"] for p in self.w.data["projects"]], [second["id"]])
        self.assertEqual(task["project_id"], "")
        self.assertEqual(task["group_id"], "")
        self.assertEqual(self.w.data["selected_project_id"], second["id"])
        self.assertIsNone(self.w.data["active_group"])
        self.assertFalse(self.w.pomo_timer.isActive())
        self.assertIsNone(self.w.current_task_id())
        self.assertEqual(self.w._replan_plan["defer"], [])

        self.w.undo_delete_project()
        self.assertIsNone(self.w._deleted_project_undo)
        self.assertEqual(self.w.data["projects"], expected["projects"])
        self.assertEqual(self.w.data["tasks"], expected["tasks"])
        self.assertEqual(self.w.data["selected_project_id"], expected["selected_project_id"])
        self.assertEqual(self.w.data["active_group"], expected["active_group"])
        self.assertEqual(self.w._replan_plan, {"keep": [], "defer": [task["id"]], "note": "x"})
        self.assertEqual((self.w.current_task_id(), self.w.pomo_timer.isActive(), self.w.remaining),
                         (task["id"], True, 123))

    def test_delete_project_and_tasks_only_deletes_tasks_in_that_project(self):
        first = self.w.create_project("First")
        second = self.w.create_project("Second")
        mine = mw.new_task("Mine", 25)
        mine["project_id"] = first["id"]
        other = mw.new_task("Other", 25)
        other["project_id"] = second["id"]
        self.w.data["tasks"] += [mine, other]
        original_tasks = copy.deepcopy([mine, other])
        with patch.object(self.w, "create_backup", wraps=self.w.create_backup) as backup:
            self.w.delete_project(first["id"], keep_tasks=False)
        backup.assert_called_once_with()
        self.assertEqual(self.w.data["tasks"], [other])
        self.w.undo_delete_project()
        self.assertEqual(self.w.data["tasks"], original_tasks)

    def test_delete_dialog_names_counts_and_defaults_to_keeping_tasks(self):
        project = self.w.create_project("Thesis")
        for title, done in (("A", False), ("B", False), ("C", True)):
            t = mw.new_task(title, 25)
            t.update(project_id=project["id"], done=done)
            self.w.data["tasks"].append(t)
        box = self.w.projects_page.build_delete_box(project)
        self.assertIn("Thesis", box.text())
        self.assertIn("2 open and 1 done", box.text())
        self.assertIs(box.defaultButton(), box.keep_button)
        self.assertEqual(box.keep_button.text(), "Delete project, keep tasks")
        self.assertEqual(box.delete_button.text(), "Delete project and its tasks")

    def test_undo_toast_expiry_drops_the_in_memory_undo(self):
        project = self.w.create_project("Short-lived")
        self.w.delete_project(project["id"], keep_tasks=True)
        self.assertIsNotNone(self.w._deleted_project_undo)
        self.assertTrue(self.w._undo_timer.isActive())
        self.w._expire_undo()
        self.assertIsNone(self.w._deleted_project_undo)
        with self.assertRaises(ValueError):
            self.w.undo_delete_project()

    def test_deleted_project_does_not_return_from_an_older_copy_and_undo_clears_tombstone(self):
        import sync_store
        project = self.w.create_project("Gone")
        t = mw.new_task("Inside", 25)
        t["project_id"] = project["id"]
        self.w.data["tasks"].append(t)
        older = copy.deepcopy(self.w.data)          # e.g. the Mac's stale copy
        self.w.delete_project(project["id"], keep_tasks=False)
        tasks, _ = sync_store.merge(copy.deepcopy(self.w.data), copy.deepcopy(older))
        projects, _ = sync_store.merge_projects(copy.deepcopy(self.w.data), copy.deepcopy(older))
        self.assertNotIn(project["id"], [p["id"] for p in projects])
        self.assertNotIn(t["id"], [x["id"] for x in tasks])
        self.w.undo_delete_project()
        self.assertNotIn(project["id"], self.w.data.get("deleted_projects", {}))
        self.assertNotIn(t["id"], self.w.data.get("deleted", {}))


if __name__ == "__main__":
    unittest.main()
