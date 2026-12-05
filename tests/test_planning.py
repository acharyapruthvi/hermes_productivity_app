import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from planning import (
    apply_template,
    backup_now,
    build_schedule,
    calibrated_minutes,
    new_project,
    next_due,
    parse_quick_add,
    record_focus,
    reminder_due,
)


class QuickAddTests(unittest.TestCase):
    def test_parses_research_task_metadata(self):
        now = datetime(2026, 1, 7, 9, 0)  # Wednesday
        task = parse_quick_add(
            "Draft LPSC abstract tomorrow 3pm #LPSC !high 45m every week", now=now
        )
        self.assertEqual(task["title"], "Draft LPSC abstract")
        self.assertEqual(task["project_name"], "LPSC")
        self.assertEqual(task["priority"], "high")
        self.assertEqual(task["minutes"], 45)
        self.assertEqual(task["repeat"], "weekly")
        self.assertEqual(task["due"], "2026-01-08T15:00")

    def test_supports_hour_estimates_and_weekday_recurrence(self):
        task = parse_quick_add(
            "Clean spectra !low 1.5h every weekday", now=datetime(2026, 1, 7, 9)
        )
        self.assertEqual(task["minutes"], 90)
        self.assertEqual(task["repeat"], "weekdays")
        self.assertEqual(task["priority"], "low")


class RecurrenceTests(unittest.TestCase):
    def test_next_weekly_occurrence_keeps_time(self):
        self.assertEqual(next_due("2026-01-08T15:00", "weekly"), "2026-01-15T15:00")

    def test_weekdays_skip_weekend(self):
        self.assertEqual(next_due("2026-01-09T09:00", "weekdays"), "2026-01-12T09:00")

    def test_monthly_clamps_short_month(self):
        self.assertEqual(next_due("2026-01-31T10:00", "monthly"), "2026-02-28T10:00")

    def test_reminder_fires_once_inside_window(self):
        task = {"due": "2026-01-08T15:00", "reminder_minutes": 30}
        self.assertFalse(reminder_due(task, datetime(2026, 1, 8, 14, 29)))
        self.assertTrue(reminder_due(task, datetime(2026, 1, 8, 14, 30)))
        task["reminded_at"] = "2026-01-08T14:30"
        self.assertFalse(reminder_due(task, datetime(2026, 1, 8, 14, 31)))


class ProjectTests(unittest.TestCase):
    def test_project_keeps_research_description(self):
        project = new_project("LPSC abstract", "Motivation, methods, results and figures")
        self.assertEqual(project["title"], "LPSC abstract")
        self.assertEqual(project["groups"], [])
        self.assertNotIn("name", project)
        self.assertIn("figures", project["description"])
        self.assertTrue(project["id"])

    def test_template_creates_estimated_project_tasks(self):
        tasks = apply_template("Conference abstract", "p1")
        self.assertGreaterEqual(len(tasks), 4)
        self.assertTrue(all(t["project_id"] == "p1" for t in tasks))
        self.assertTrue(all(t["minutes"] for t in tasks))
        self.assertEqual(len({t["id"] for t in tasks}), len(tasks))


class ScheduleTests(unittest.TestCase):
    def test_schedule_avoids_events_and_reports_overcommitment(self):
        tasks = [
            {"id": "a", "title": "Analysis", "minutes": 60, "priority": "high"},
            {"id": "b", "title": "Figure", "minutes": 45, "priority": "normal"},
            {"id": "c", "title": "References", "minutes": 30, "priority": "low"},
        ]
        events = [{"start": "2026-01-08T10:00", "end": "2026-01-08T11:00", "summary": "Meeting"}]
        result = build_schedule(
            tasks, events, day=date(2026, 1, 8), work_start=9, work_end=12
        )
        self.assertEqual([(b["task_id"], b["start"], b["end"]) for b in result["blocks"]], [
            ("a", "2026-01-08T09:00", "2026-01-08T10:00"),
            ("b", "2026-01-08T11:00", "2026-01-08T11:45"),
        ])
        self.assertEqual([t["id"] for t in result["unscheduled"]], ["c"])
        self.assertEqual(result["available_minutes"], 120)
        self.assertEqual(result["planned_minutes"], 135)
        self.assertTrue(result["overcommitted"])

    def test_schedule_can_be_scoped_to_project(self):
        tasks = [
            {"id": "a", "title": "A", "minutes": 30, "project_id": "p1"},
            {"id": "b", "title": "B", "minutes": 30, "project_id": "p2"},
        ]
        result = build_schedule(tasks, [], day=date(2026, 1, 8), project_id="p1")
        self.assertEqual([b["task_id"] for b in result["blocks"]], ["a"])

    def test_completed_and_unestimated_tasks_are_not_scheduled(self):
        tasks = [
            {"id": "a", "title": "Done", "minutes": 30, "done": True},
            {"id": "b", "title": "Unknown", "minutes": None},
        ]
        result = build_schedule(tasks, [], day=date(2026, 1, 8), default_minutes=25)
        self.assertEqual([b["task_id"] for b in result["blocks"]], ["b"])
        self.assertEqual(result["blocks"][0]["end"], "2026-01-08T09:25")


class EstimateFeedbackTests(unittest.TestCase):
    def test_focus_time_updates_task_and_history(self):
        task = {"id": "t1", "project_id": "p1", "title": "Read paper", "minutes": 30}
        log = []
        record_focus(task, log, 2700, "2026-01-08T10:00", "2026-01-08T10:45")
        self.assertEqual(task["actual_seconds"], 2700)
        self.assertEqual(log[0]["planned_minutes"], 30)
        self.assertEqual(log[0]["actual_minutes"], 45)
        self.assertEqual(log[0]["project_id"], "p1")

    def test_project_history_calibrates_future_estimates(self):
        task = {"id": "new", "project_id": "p1", "title": "New analysis", "minutes": 30}
        log = [
            {"project_id": "p1", "planned_minutes": 30, "actual_minutes": 60},
            {"project_id": "p1", "planned_minutes": 30, "actual_minutes": 45},
            {"project_id": "p2", "planned_minutes": 30, "actual_minutes": 10},
        ]
        estimate = calibrated_minutes(task, log)
        self.assertEqual(estimate["minutes"], 55)
        self.assertEqual(estimate["samples"], 2)


class BackupTests(unittest.TestCase):
    def test_backup_is_real_and_rotation_is_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "data.json"
            paths = [backup_now({"tasks": [{"id": str(i)}]}, target, keep=3) for i in range(4)]
            self.assertTrue(all(p.exists() for p in paths[-3:]))
            self.assertEqual(len(list((Path(tmp) / "backups").glob("hermes-*.json"))), 3)


if __name__ == "__main__":
    unittest.main()
