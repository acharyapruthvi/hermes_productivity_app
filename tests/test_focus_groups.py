"""Rules for task groups, Work-on-group, the afternoon check and replanning (no Qt)."""
import copy
import time
import unittest
from datetime import datetime, timedelta

import focus_groups as fg
import sync_store
from planning import parse_quick_add

THU = datetime(2026, 12, 3, 15, 0)  # a Thursday afternoon


def state(**over):
    base = {"settings": {}, "timer_running": False, "timer_paused": False,
            "last_focus_end": (THU - timedelta(minutes=90)).isoformat(),
            "last_task_done": (THU - timedelta(minutes=80)).isoformat(),
            "idle_seconds": 30, "in_meeting": False, "last_nudge": None, "nudges_today": 0}
    base.update(over)
    return base


class ShouldNudgeTests(unittest.TestCase):
    CASES = [
        # (name, state overrides, now, expected)
        ("quiet 80+ min inside the window", {}, THU, True),
        ("before the window", {}, THU.replace(hour=12, minute=59), False),
        ("at the end of the window", {}, THU.replace(hour=17, minute=0), False),
        ("weekend", {}, THU + timedelta(days=2), False),
        ("weekend allowed by setting", {"settings": {"checkin_weekdays_only": False},
                                        "last_focus_end": None, "last_task_done": None},
         THU + timedelta(days=2), True),
        ("timer running", {"timer_running": True}, THU, False),
        ("timer paused", {"timer_paused": True}, THU, False),
        ("away from the computer", {"idle_seconds": 900}, THU, False),
        ("in a meeting", {"in_meeting": True}, THU, False),
        ("focus session ended recently", {"last_focus_end": (THU - timedelta(minutes=30)).isoformat()}, THU, False),
        ("task finished recently", {"last_task_done": (THU - timedelta(minutes=75)).isoformat()}, THU, False),
        ("already nudged in this gap", {"last_nudge": (THU - timedelta(minutes=5)).isoformat()}, THU, False),
        ("nudged before the last session (new gap)",
         {"last_nudge": (THU - timedelta(minutes=120)).isoformat()}, THU, True),
        ("daily cap reached", {"nudges_today": 2}, THU, False),
        ("cap is a setting", {"nudges_today": 2, "settings": {"checkin_daily_cap": 3}}, THU, True),
        ("gap is a setting", {"settings": {"checkin_gap_minutes": 120}}, THU, False),
        ("nothing done yet today", {"last_focus_end": None, "last_task_done": None}, THU, True),
        ("yesterday's session doesn't count", {"last_focus_end": (THU - timedelta(days=1)).isoformat(),
                                               "last_task_done": None}, THU, True),
    ]

    def test_cases(self):
        for name, over, now, expected in self.CASES:
            with self.subTest(name):
                self.assertEqual(fg.should_nudge(state(**over), now), expected)


def T(tid, **kw):
    t = {"id": tid, "title": tid, "done": False, "project_id": "p1", "group_id": "g1", "minutes": 25}
    t.update(kw)
    return t


class NextTaskTests(unittest.TestCase):
    def test_earliest_due_then_priority_then_order(self):
        tasks = [T("a"), T("b", priority="high"), T("c", due="2026-12-05T09:00"),
                 T("d", due="2026-12-04T17:00", priority="low"), T("e", done=True, due="2026-12-01T09:00")]
        self.assertEqual(fg.next_task_in_group(tasks)["id"], "d")
        tasks = [T("a"), T("b", priority="low"), T("c", priority="high"), T("d", priority="high")]
        self.assertEqual(fg.next_task_in_group(tasks)["id"], "c")
        self.assertEqual(fg.next_task_in_group([T("a"), T("b")])["id"], "a")
        self.assertIsNone(fg.next_task_in_group([T("a", done=True)]))


def sample_data():
    return fg.migrate({
        "projects": [{"id": "p1", "title": "MARCI_MOC", "groups": [
            {"id": "g1", "title": "Figures", "order": 0}, {"id": "g2", "title": "Writing", "order": 1}]}],
        "tasks": [T("f1", minutes=30), T("f2", minutes=40), T("f3", done=True),
                  T("w1", group_id="g2", due=(THU + timedelta(days=2)).isoformat(timespec="minutes"))],
    })


class GroupPickerTests(unittest.TestCase):
    def test_summaries_count_open_tasks_and_badge_due_soon_first(self):
        s = fg.group_summaries(sample_data(), THU)
        self.assertEqual([x["title"] for x in s], ["Writing", "Figures"])
        self.assertTrue(s[0]["due_soon"])
        self.assertEqual((s[1]["open"], s[1]["minutes"]), (2, 70))

    def test_due_soon_window_is_a_setting(self):
        data = sample_data()
        data["settings"]["due_soon_days"] = 1
        self.assertFalse(any(x["due_soon"] for x in fg.group_summaries(data, THU)))

    def test_pick_group_prefers_due_soon_then_recent(self):
        data = sample_data()
        self.assertEqual(fg.pick_group(data, THU)["title"], "Writing")
        data["settings"]["due_soon_days"] = 1
        self.assertIsNone(fg.pick_group(data, THU))  # nothing due soon, nothing worked on yet
        data["group_last_worked"] = {"p1/g1": "2026-12-03T10:00", "p1/g2": "2026-12-02T10:00"}
        self.assertEqual(fg.pick_group(data, THU)["title"], "Figures")
        self.assertEqual(fg.nudge_message(fg.pick_group(data, THU)), "Figures has 2 tasks (70 min). Start?")


class MigrationTests(unittest.TestCase):
    def test_old_data_still_opens(self):
        old = {"projects": [{"id": "p1", "name": "Old project"}], "tasks": [{"id": "t1", "title": "x"}]}
        data = fg.migrate(old)
        self.assertEqual(data["projects"][0]["title"], "Old project")
        self.assertNotIn("name", data["projects"][0])
        self.assertEqual(data["projects"][0]["groups"], [])
        self.assertEqual(data["tasks"][0]["group_id"], "")
        self.assertEqual(data["settings"]["due_soon_days"], 3)
        self.assertIsNone(data["active_group"])
        again = fg.migrate(copy.deepcopy(data))
        self.assertEqual(again, data)


class QuickAddTests(unittest.TestCase):
    def test_project_and_group(self):
        r = parse_quick_add("Make spectra plot 30m #MARCI_MOC/Figures")
        self.assertEqual((r["title"], r["project_name"], r["group_name"], r["minutes"]),
                         ("Make spectra plot", "MARCI_MOC", "Figures", 30))
        r = parse_quick_add("Read paper #LPSC")
        self.assertEqual((r["project_name"], r["group_name"]), ("LPSC", ""))

    def test_titles_match_with_underscores_and_case(self):
        data = sample_data()
        data["projects"][0]["groups"].append({"id": "g3", "title": "Final figures", "order": 2})
        p = fg.find_project_by_title(data, "marci-moc")
        self.assertEqual(p["id"], "p1")
        self.assertEqual(fg.find_group_by_title(p, "final_figures")["id"], "g3")


class FreeTimeAndReplanTests(unittest.TestCase):
    def test_free_minutes_skip_events_and_all_day(self):
        events = [{"start": "2026-12-03T15:30:00", "end": "2026-12-03T16:00:00"},
                  {"start": "2026-12-03T15:45:00", "end": "2026-12-03T16:15:00"},
                  {"start": "2026-12-03", "end": "2026-12-04"}]
        self.assertEqual(fg.free_minutes_left(events, THU, 17), 120 - 45)
        self.assertEqual(fg.free_minutes_left([], THU.replace(hour=18), 17), 0)
        self.assertTrue(fg.in_meeting(events, THU.replace(minute=40)))
        self.assertFalse(fg.in_meeting(events, THU))

    def test_replan_only_defers_real_open_tasks_to_tomorrow_9(self):
        tasks = [T("a"), T("b"), T("c", done=True)]
        plan = fg.clean_replan({"keep": ["a"], "defer": ["b", "c", "zzz"], "note": "Fits."}, tasks)
        self.assertEqual(plan, {"keep": ["a"], "defer": ["b"], "note": "Fits."})
        moved = fg.apply_replan(tasks, plan, THU)
        self.assertEqual([t["id"] for t in moved], ["b"])
        self.assertEqual(tasks[1]["due"], "2026-12-04T09:00")
        self.assertNotIn("due", tasks[0])

    def test_ai_groups_accepts_grouped_and_flat_answers(self):
        grouped = fg.ai_groups({"groups": [{"title": "Figures", "tasks": [{"title": "Plot", "minutes": 30}, "Caption"]}]})
        self.assertEqual(grouped, [{"title": "Figures", "tasks": [{"title": "Plot", "minutes": 30},
                                                                  {"title": "Caption", "minutes": 25}]}])
        flat = fg.ai_groups({"tasks": [{"title": "Plot"}]})
        self.assertEqual(flat, [{"title": "", "tasks": [{"title": "Plot", "minutes": 25}]}])
        self.assertEqual(fg.ai_groups("nonsense"), [])


class SyncGroupsTests(unittest.TestCase):
    def test_groups_and_group_ids_survive_stamp_and_merge(self):
        local = sample_data()
        snap = {}
        sync_store.stamp_changes(local, snap)
        remote = copy.deepcopy(local)
        time.sleep(0.01)
        # this computer adds a group and moves a task into it; the other renames a group
        local["projects"][0]["groups"].append({"id": "g9", "title": "Tables", "order": 2})
        local["tasks"][0]["group_id"] = "g9"
        sync_store.stamp_changes(local, snap)
        tasks, _ = sync_store.merge(local, remote)
        self.assertEqual(next(t for t in tasks if t["id"] == "f1")["group_id"], "g9")
        projects = sync_store.merge_records(local["projects"], remote["projects"])
        self.assertEqual([g["id"] for g in projects[0]["groups"]], ["g1", "g2", "g9"])
        self.assertEqual({t["id"] for t in tasks}, {"f1", "f2", "f3", "w1"})


class ProjectDeletionTests(unittest.TestCase):
    def test_delete_project_keeps_tasks_and_returns_deep_copied_undo_state(self):
        data = {
            "projects": [{"id": "p1", "title": "Paper", "groups": [{"id": "g1", "title": "Draft"}]}],
            "tasks": [{"id": "t1", "title": "Write", "project_id": "p1", "group_id": "g1",
                       "in_today": True, "today_order": 2, "scheduled_start": "2026-12-05T09:00"}],
        }
        original = copy.deepcopy(data)

        undo = fg.delete_project(data, "p1")

        self.assertEqual(data["projects"], [])
        self.assertEqual(data["tasks"][0]["project_id"], "")
        self.assertEqual(data["tasks"][0]["group_id"], "")
        self.assertEqual(data["tasks"][0]["in_today"], True)
        self.assertEqual(data["tasks"][0]["today_order"], 2)
        self.assertEqual(data["tasks"][0]["scheduled_start"], "2026-12-05T09:00")
        self.assertEqual(undo["project"], original["projects"][0])
        self.assertEqual(undo["project_index"], 0)
        self.assertEqual(undo["tasks"], original["tasks"])
        self.assertEqual(undo["task_indexes"], [0])
        data["tasks"][0]["title"] = "Changed after deletion"
        self.assertEqual(undo["tasks"][0]["title"], "Write")

    def test_delete_project_can_delete_tasks_and_writes_both_tombstone_kinds(self):
        data = {
            "projects": [{"id": "p1", "title": "Paper", "groups": []},
                         {"id": "p2", "title": "Other", "groups": []}],
            "tasks": [{"id": "t1", "title": "One", "project_id": "p1", "group_id": "g1"},
                      {"id": "t2", "title": "Two", "project_id": "p1", "group_id": ""},
                      {"id": "t3", "title": "Keep", "project_id": "p2"}],
        }
        original = copy.deepcopy(data)

        undo = fg.delete_project(data, "p1", delete_tasks=True, now=1_800_000_000.0)

        self.assertEqual([t["id"] for t in data["tasks"]], ["t3"])
        # Keep the legacy flat task map; projects use their own map.
        self.assertEqual(data["deleted"], {
            "t1": 1_800_000_000.0, "t2": 1_800_000_000.0,
        })
        self.assertEqual(data["deleted_projects"], {"p1": 1_800_000_000.0})
        self.assertEqual(undo["tasks"], original["tasks"][:2])
        self.assertEqual(undo["task_indexes"], [0, 1])
        self.assertEqual(undo["deleted_task_ids"], ["t1", "t2"])
        self.assertEqual(undo["project_tombstone"], ("projects", "p1"))

    def test_delete_project_cleans_dependent_references_for_undo(self):
        data = {
            "projects": [{"id": "p1", "title": "Paper", "groups": [{"id": "g1"}]},
                         {"id": "p2", "title": "Other", "groups": [{"id": "g9"}]}],
            "tasks": [{"id": "t1", "project_id": "p1", "group_id": "g1"},
                      {"id": "t2", "project_id": "p2", "group_id": "g9"}],
            "selected_project_id": "p1",
            "active_group": {"project_id": "p1", "group_id": "g1", "started": "2026-12-04T09:00"},
            "group_last_worked": {"p1/g1": "2026-12-04T09:00", "p2/g9": "2026-12-03T09:00"},
            "ramble_draft": {"text": "Keep this draft", "project_id": "p1"},
            "daily_plan": {"2026-12-04": {"blocks": [{"task_id": "t1"}, {"task_id": "t2"}]}},
            "today_aside": {"day": "2026-12-04", "ids": ["t1", "t2"]},
            "planning_stats": [{"task_id": "t1", "estimate": 20}, {"task_id": "t2", "estimate": 30}],
            "focus_log": [{"task_id": "t1", "project_id": "p1"},
                          {"task_id": "t2", "project_id": "p2"}],
        }
        original = copy.deepcopy(data)

        undo = fg.delete_project(data, "p1", delete_tasks=True, now=1_800_000_000.0)

        self.assertEqual(data["selected_project_id"], "p2")
        self.assertIsNone(data["active_group"])
        self.assertEqual(data["group_last_worked"], {"p2/g9": "2026-12-03T09:00"})
        self.assertEqual(data["ramble_draft"], {"text": "Keep this draft", "project_id": ""})
        self.assertEqual(data["daily_plan"]["2026-12-04"]["blocks"], [{"task_id": "t2"}])
        self.assertEqual(data["today_aside"]["ids"], ["t2"])
        self.assertEqual(data["planning_stats"], [{"task_id": "t2", "estimate": 30}])
        self.assertEqual(data["focus_log"], [{"task_id": "t2", "project_id": "p2"}])
        for key in ("selected_project_id", "active_group", "group_last_worked", "ramble_draft",
                    "daily_plan", "today_aside", "planning_stats", "focus_log"):
            self.assertEqual(undo["references"][key], original[key])
        data["daily_plan"]["2026-12-04"]["blocks"].clear()
        self.assertEqual(len(undo["references"]["daily_plan"]["2026-12-04"]["blocks"]), 2)


if __name__ == "__main__":
    unittest.main()
