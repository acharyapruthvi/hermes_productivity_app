import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QTreeWidget

from projects_view import ProjectsPage, TaskDetailsDialog


class TaskDetailsGroupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_group_selection_round_trips_and_follows_project(self):
        projects = [
            {"id": "p1", "title": "Paper", "groups": [
                {"id": "g1", "title": "Figures", "order": 0},
            ]},
            {"id": "p2", "title": "Analysis", "groups": [
                {"id": "g2", "title": "Models", "order": 0},
            ]},
        ]
        task = {"title": "Draw spectra", "project_id": "p1", "group_id": "g1"}
        dialog = TaskDetailsDialog(None, task, projects)

        self.assertEqual(dialog.group.currentData(), "g1")
        dialog.group.setCurrentIndex(dialog.group.findData(""))
        dialog.apply(task)
        self.assertEqual(task["group_id"], "")

        dialog.project.setCurrentIndex(dialog.project.findData("p2"))
        self.assertEqual(dialog.group.currentData(), "")
        self.assertEqual(dialog.group.findData("g1"), -1)
        dialog.group.setCurrentIndex(dialog.group.findData("g2"))
        dialog.apply(task)
        self.assertEqual(task["project_id"], "p2")
        self.assertEqual(task["group_id"], "g2")
        dialog.deleteLater()


class FakeWindow:
    def __init__(self, project, tasks):
        self.data = {
            "projects": [project],
            "tasks": tasks,
            "selected_project_id": project["id"],
        }
        self.saved = 0
        self.started_groups = []

    def current_project(self):
        return self.data["projects"][0]

    def save_data(self):
        self.saved += 1

    def select_project(self, project_id):
        self.data["selected_project_id"] = project_id

    def start_group(self, project_id, group_id):
        self.started_groups.append((project_id, group_id))

    def __getattr__(self, _name):
        return lambda *args, **kwargs: None


def task(task_id, title, project_id="p1", group_id="", done=False, minutes=25):
    return {
        "id": task_id,
        "title": title,
        "project_id": project_id,
        "group_id": group_id,
        "done": done,
        "minutes": minutes,
        "actual_minutes": 0,
    }


class ProjectGroupListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_headers_show_progress_and_contain_tasks_including_ungrouped(self):
        project = {"id": "p1", "title": "Paper", "groups": [
            {"id": "g1", "title": "Figures", "order": 0},
            {"id": "g2", "title": "Tables", "order": 1},
        ]}
        tasks = [
            task("t1", "One", group_id="g1", done=True),
            task("t2", "Two", group_id="g1", done=True),
            task("t3", "Three", group_id="g1", minutes=30),
            task("t4", "Four", group_id="g1", minutes=25),
            task("t5", "Five", group_id="g1", minutes=15),
            task("t6", "Loose", minutes=20),
        ]
        window = FakeWindow(project, tasks)
        page = ProjectsPage(window)
        page.refresh()

        self.assertIsInstance(page.task_list, QTreeWidget)
        self.assertEqual(page.task_list.topLevelItemCount(), 3)
        figures = page.task_list.topLevelItem(0)
        self.assertEqual(figures.text(0), "Figures — 2/5 done · 70 min left")
        self.assertEqual(figures.childCount(), 5)
        self.assertEqual(figures.child(2).data(0, Qt.ItemDataRole.UserRole), "t3")
        ungrouped = page.task_list.topLevelItem(2)
        self.assertEqual(ungrouped.text(0), "Ungrouped — 0/1 done · 20 min left")
        self.assertEqual(ungrouped.child(0).data(0, Qt.ItemDataRole.UserRole), "t6")
        page.deleteLater()
    def test_collapsed_group_stays_collapsed_when_tasks_refresh(self):
        project = {"id": "p1", "title": "Paper", "groups": [
            {"id": "g1", "title": "Figures", "order": 0},
        ]}
        page = ProjectsPage(FakeWindow(project, [task("t1", "One", group_id="g1")]))
        page.refresh()
        page.task_list.collapseItem(page.task_list.topLevelItem(0))

        page.refresh_tasks()

        self.assertFalse(page.task_list.topLevelItem(0).isExpanded())
        self.assertTrue(page.task_list.topLevelItem(1).isExpanded())
        page.deleteLater()

    def test_work_on_group_action_uses_main_window_callback(self):
        project = {"id": "p1", "title": "Paper", "groups": [
            {"id": "g1", "title": "Figures", "order": 0},
        ]}
        window = FakeWindow(project, [])
        page = ProjectsPage(window)
        page.refresh()

        self.assertEqual(page.work_on_group_button.text(), "Work on group")
        action = next(a for a in page.work_on_group_button.menu().actions() if a.text() == "Figures")
        action.trigger()

        self.assertEqual(window.started_groups, [("p1", "g1")])
        page.deleteLater()

    def test_large_group_hint_appears_only_above_eight_open_tasks(self):
        project = {"id": "p1", "title": "Paper", "groups": [
            {"id": "g1", "title": "Nine", "order": 0},
            {"id": "g2", "title": "Eight", "order": 1},
        ]}
        tasks = [task(f"a{i}", f"Nine {i}", group_id="g1") for i in range(9)]
        tasks += [task(f"b{i}", f"Eight {i}", group_id="g2") for i in range(8)]
        page = ProjectsPage(FakeWindow(project, tasks))

        page.refresh()

        self.assertIn("Large group — split it?", page.task_list.topLevelItem(0).text(0))
        self.assertNotIn("Large group — split it?", page.task_list.topLevelItem(1).text(0))
        page.deleteLater()


class ProjectGroupOperationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_create_group_adds_ordered_model_group_and_refreshes(self):
        project = {"id": "p1", "title": "Paper"}
        window = FakeWindow(project, [])
        page = ProjectsPage(window)

        group = page.create_group("Figures")

        self.assertEqual(project["groups"], [group])
        self.assertEqual(group["title"], "Figures")
        self.assertEqual(group["order"], 0)
        self.assertTrue(group["id"])
        self.assertEqual(window.saved, 1)
        self.assertEqual(page.task_list.topLevelItem(0).text(0), "Figures — 0/0 done · 0 min left")
        page.deleteLater()

    def test_rename_group_updates_title_without_touching_tasks(self):
        project = {"id": "p1", "title": "Paper", "groups": [
            {"id": "g1", "title": "Figures", "order": 0},
        ]}
        original_task = task("t1", "One", group_id="g1")
        window = FakeWindow(project, [original_task])
        page = ProjectsPage(window)

        self.assertTrue(page.rename_group("g1", "Final figures"))

        self.assertEqual(project["groups"][0]["title"], "Final figures")
        self.assertEqual(original_task["group_id"], "g1")
        self.assertIn("Final figures —", page.task_list.topLevelItem(0).text(0))
        self.assertEqual(window.saved, 1)
        page.deleteLater()

    def test_move_group_updates_order_and_visible_sequence(self):
        project = {"id": "p1", "title": "Paper", "groups": [
            {"id": "g1", "title": "Figures", "order": 0},
            {"id": "g2", "title": "Tables", "order": 1},
            {"id": "g3", "title": "References", "order": 2},
        ]}
        window = FakeWindow(project, [])
        page = ProjectsPage(window)

        self.assertTrue(page.move_group("g2", -1))

        self.assertEqual([g["id"] for g in project["groups"]], ["g2", "g1", "g3"])
        self.assertEqual([g["order"] for g in project["groups"]], [0, 1, 2])
        self.assertEqual(page.task_list.topLevelItem(0).data(0, Qt.ItemDataRole.UserRole), "g2")
        self.assertEqual(window.saved, 1)
        page.deleteLater()

    def test_delete_group_moves_tasks_to_ungrouped_without_deleting_them(self):
        project = {"id": "p1", "title": "Paper", "groups": [
            {"id": "g1", "title": "Figures", "order": 0},
        ]}
        tasks = [
            task("t1", "One", group_id="g1"),
            task("t2", "Two", group_id="g1", done=True),
            task("t3", "Loose"),
        ]
        window = FakeWindow(project, tasks)
        page = ProjectsPage(window)

        self.assertTrue(page.delete_group("g1"))

        self.assertEqual(project["groups"], [])
        self.assertEqual(len(window.data["tasks"]), 3)
        self.assertEqual({t["id"] for t in window.data["tasks"]}, {"t1", "t2", "t3"})
        self.assertEqual([t["group_id"] for t in tasks], ["", "", ""])
        self.assertEqual(page.task_list.topLevelItemCount(), 1)
        self.assertEqual(page.task_list.topLevelItem(0).childCount(), 3)
        self.assertEqual(window.saved, 1)
        page.deleteLater()


if __name__ == "__main__":
    unittest.main()
