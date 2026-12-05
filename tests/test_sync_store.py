"""Tests for portable research data in folder sync."""
import tempfile
import unittest
from pathlib import Path

import sync_store


class ResearchSyncTests(unittest.TestCase):
    def test_projects_and_daily_plan_survive_sync(self):
        with tempfile.TemporaryDirectory() as folder:
            source = {
                "tasks": [],
                "projects": [{"id": "mars", "title": "Mars", "description": "Abstract",
                              "updated": "2026-12-04T09:00"}],
                "daily_plan": {"2026-12-04": {"blocks": [{"task_id": "draft"}]}},
            }
            sync_store.sync(source, folder)
            other = {"tasks": [], "projects": [], "daily_plan": {}}
            sync_store.sync(other, folder)
            self.assertEqual(other["projects"][0]["title"], "Mars")
            self.assertEqual(other["daily_plan"], source["daily_plan"])

    def test_project_edits_receive_a_new_sync_timestamp(self):
        data = {"tasks": [], "projects": [{"id": "mars", "title": "Mars", "updated": "2026-12-04T09:00"}]}
        snapshot = {}
        sync_store.stamp_changes(data, snapshot)
        first = data["projects"][0]["updated"]
        data["projects"][0]["title"] = "Mars revised"
        sync_store.stamp_changes(data, snapshot)
        self.assertGreater(data["projects"][0]["updated"], first)

    def test_newer_project_edit_wins_without_losing_other_projects(self):
        with tempfile.TemporaryDirectory() as folder:
            first = {
                "tasks": [],
                "projects": [
                    {"id": "mars", "title": "Mars old", "updated": "2026-12-04T09:00"},
                    {"id": "europa", "title": "Europa", "updated": "2026-12-04T09:00"},
                ],
            }
            sync_store.sync(first, folder)
            second = {
                "tasks": [],
                "projects": [{"id": "mars", "title": "Mars revised", "updated": "2026-12-04T10:00"}],
            }
            sync_store.sync(second, folder)
            projects = {p["id"]: p for p in second["projects"]}
            self.assertEqual(projects["mars"]["title"], "Mars revised")
            self.assertEqual(projects["europa"]["title"], "Europa")

    def test_merge_combines_tombstones_and_blocks_stale_resurrection(self):
            now = 2_000_000_000.0
            local = {
                "tasks": [], "projects": [],
                "deleted": {"t1": now - 100},
                "deleted_projects": {"p1": now - 200},
            }
            stale = {
                "tasks": [
                    {"id": "t1", "project_id": "p1", "updated": now - 1_000},
                    {"id": "t2", "project_id": "p2", "group_id": "g2", "updated": now - 1_000},
                ],
                "projects": [
                    {"id": "p1", "title": "Stale one", "updated": "2020-01-01T00:00"},
                    {"id": "p2", "title": "Stale two", "updated": "2020-01-01T00:00"},
                ],
                "deleted": {"t1": now - 300},
                "deleted_projects": {"p2": now - 50},
            }

            merged_tasks, deleted = sync_store.merge(local, stale, now=now)
            merged_projects, deleted_projects = sync_store.merge_projects(local, stale, now=now)

            self.assertEqual(merged_projects, [])
            self.assertEqual([t["id"] for t in merged_tasks], ["t2"])
            self.assertEqual(merged_tasks[0]["project_id"], "")
            self.assertEqual(merged_tasks[0]["group_id"], "")
            self.assertEqual(deleted, {"t1": now - 100})
            self.assertEqual(deleted_projects, {"p1": now - 200, "p2": now - 50})

    def test_tombstones_can_be_cleared_selectively_for_undo(self):
        data = {
            "deleted": {"t1": 100.0, "t2": 100.0, "unrelated-task": 200.0},
            "deleted_projects": {"p1": 100.0, "unrelated-project": 200.0},
        }

        sync_store.clear_tombstone(data, "projects", "p1")
        for task_id in ("t1", "t2"):
            sync_store.clear_tombstone(data, "tasks", task_id)
        sync_store.clear_tombstone(data, "projects", "already-absent")

        self.assertEqual(data["deleted"], {"unrelated-task": 200.0})
        self.assertEqual(data["deleted_projects"], {"unrelated-project": 200.0})

    def test_sync_purges_task_and_project_tombstones_after_30_days(self):
            now = 2_000_000_000.0
            old = now - 30 * 86400 - 1
            recent = now - 30 * 86400 + 1
            data = {
                "tasks": [], "projects": [], "daily_plan": {},
                "deleted": {"old-task": old, "recent-task": recent},
                "deleted_projects": {"old-project": old, "recent-project": recent},
            }
            with tempfile.TemporaryDirectory() as folder:
                sync_store.sync(data, folder, now=now)
                shared = sync_store.json.loads(sync_store.sync_file(folder).read_text(encoding="utf-8"))

            self.assertEqual(data["deleted"], {"recent-task": recent})
            self.assertEqual(data["deleted_projects"], {"recent-project": recent})
            self.assertEqual(shared["deleted"], data["deleted"])
            self.assertEqual(shared["deleted_projects"], data["deleted_projects"])


if __name__ == "__main__":
    unittest.main()
