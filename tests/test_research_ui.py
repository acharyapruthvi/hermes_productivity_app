"""Research features in the running app: deadlines, reading list, run log and weekly review,
on the desktop window and through the web API."""
import http.cookiejar
import json
import os
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

import main_window
import research
import web_server
from tests.qt_cleanup import dispose

META = {"title": "Hydrated minerals in Jezero", "authors": ["Ada Lovelace", "Carl Sagan", "Vera Rubin"],
        "year": "2023", "abstract": "We map hydrated minerals with CRISM.", "url": "https://arxiv.org/abs/2301.01234"}


class _Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        d = Path(self.temp_dir.name)
        self.patches = [patch.object(main_window, "CONFIG_DIR", d),
                        patch.object(main_window, "DATA_FILE", d / "app_data.json"),
                        patch.object(main_window.ProductivityMainWindow, "load_calendar_range", lambda *a: None),
                        patch.object(research, "fetch_metadata", lambda paper, opener=None: dict(META))]
        for p in self.patches:
            p.start()
        self.w = main_window.ProductivityMainWindow(auto_plan=False)
        self.w.play_chime = lambda mode="work": None
        self.jobs = []
        self.w.enqueue = lambda kind, prompt, ctx=None: self.jobs.append((kind, prompt, ctx))
        self.w.notify = lambda *a, **k: None

    def tearDown(self):
        self.w.wait_for_workers()
        self.app.processEvents()
        dispose(self.w)
        for p in self.patches:
            p.stop()
        self.temp_dir.cleanup()

    def settle(self):
        """Let the lookup thread finish and its signals arrive."""
        for _ in range(50):
            self.w.wait_for_workers(2000)
            self.app.processEvents()
            if not any(j.isRunning() for j in list(getattr(self.w, "_jobs", ()))):
                break
        self.app.processEvents()

    def project(self, title="LPSC abstract"):
        p = self.w.create_project(title, "CRISM spectra")
        self.w.select_project(p["id"])
        return p


class DesktopResearchTests(_Window):
    def test_old_data_file_loads_with_research_defaults(self):
        main_window.DATA_FILE.write_text(json.dumps({"projects": [{"id": "p1", "title": "Old"}], "tasks": []}),
                                         encoding="utf-8")
        data = self.w.load_data()
        self.assertEqual(data["projects"][0]["papers"], [])
        self.assertEqual(data["completions"], [])

    def test_deadline_countdown_and_plan_backward(self):
        p = self.project()
        for i in range(6):
            t = main_window.new_task(f"Step {i}", 60)
            t["project_id"] = p["id"]
            self.w.data["tasks"].append(t)
        due = (date.today() + timedelta(days=35)).isoformat()
        self.w.set_project_deadline(p["id"], due, "LPSC abstract")
        page = self.w.projects_page
        page.refresh()
        self.assertIn("6 tasks over 5 weeks", page.deadline_lbl.text())
        self.assertTrue(page.plan_back_action.isEnabled())
        self.assertTrue(page.remove_deadline_action.isEnabled())
        self.assertIn("35d", page.project_list.currentItem().text())
        n = self.w.apply_deadline_plan(p["id"])
        self.assertEqual(n, 6)
        dues = [t["due"] for t in self.w.data["tasks"] if t["project_id"] == p["id"]]
        self.assertEqual(dues, sorted(dues))
        self.assertTrue(all(d[:10] < due for d in dues))

    def test_behind_warning_once_a_day(self):
        p = self.project()
        t = main_window.new_task("Late step", 60)
        t.update(project_id=p["id"], due="2020-01-01T09:00")
        self.w.data["tasks"].append(t)
        self.w.set_project_deadline(p["id"], (date.today() + timedelta(days=10)).isoformat(), "Abstract")
        now = datetime.combine(date.today(), datetime.min.time()).replace(hour=10)
        msg = self.w.check_deadlines(now)
        self.assertIn("behind for Abstract", msg)
        self.assertIsNone(self.w.check_deadlines(now))  # once a day

    def test_reading_list_lookup_summary_and_timed_reading(self):
        p = self.project()
        panel = self.w.projects_page.reading
        panel.ref.setText("arXiv:2301.01234")
        panel.add()
        self.settle()
        paper = p["papers"][0]
        self.assertEqual(paper["title"], META["title"])
        kinds = [k for k, *_ in self.jobs]
        self.assertEqual(kinds, ["paper_summary"])
        self.assertIn("We map hydrated minerals", self.jobs[0][1])
        self.w.on_job_done("paper_summary", {"summary": ["Q", "Method", "Result"]}, self.jobs[0][2])
        self.assertEqual(paper["summary"], ["Q", "Method", "Result"])
        self.assertEqual(paper["lookup"], "done")
        self.w.projects_page.refresh()
        self.assertIn("Lovelace et al. (2023)", panel.list.item(0).text())
        self.assertIn("Result", panel.detail.text())
        with self.assertRaises(ValueError):  # the same paper twice
            self.w.add_paper(p["id"], "https://arxiv.org/abs/2301.01234")

        task = self.w.start_reading(p["id"], paper["id"])
        self.assertEqual(paper["status"], "reading")
        self.assertTrue(task["title"].startswith("Read: Hydrated"))
        self.assertEqual(self.w.current_task_id(), task["id"])
        group = next(g for g in p["groups"] if g["id"] == task["group_id"])
        self.assertEqual(group["title"], "Reading")
        # ticking the reading task off marks the paper read and logs the completion
        item = self.w.tasks_list.item(self.w.tasks_list.currentRow())
        item.setCheckState(Qt.CheckState.Checked)
        self.assertEqual(paper["status"], "read")
        self.assertEqual(self.w.data["completions"][-1]["task_id"], task["id"])

    def test_failed_lookup_still_asks_hermes(self):
        def broken(paper, opener=None):
            raise ValueError("offline")
        with patch.object(research, "fetch_metadata", broken):
            p = self.project()
            paper = self.w.add_paper(p["id"], "10.1016/j.icarus.2021.114321")
            self.settle()
        self.assertEqual(paper["lookup_error"], "offline")
        self.assertIn("arXiv search or web tools", self.jobs[-1][1])
        self.w.on_job_failed("paper_summary", "Hermes took too long to answer", self.jobs[-1][2])
        self.assertEqual(paper["lookup"], "failed")

    def test_run_log_and_hermes_drafts(self):
        p = self.project()
        panel = self.w.projects_page.runs
        self.w.add_run(p["id"], {"what": "CRISM ratio map", "params": "binning = 2", "output": "D:/out/1"})
        with self.assertRaises(ValueError):
            self.w.draft_runs(p["id"], "")  # nothing typed and nothing logged today
        self.w.draft_runs(p["id"], "ran MARCI mosaic, band 4, out in D:/marci")
        kind, prompt, ctx = self.jobs[-1]
        self.assertEqual(kind, "run_draft")
        self.assertIn("binning = 2", prompt)  # earlier entries show Hermes the style
        self.w.on_job_done("run_draft", {"runs": [{"what": "MARCI mosaic", "params": {"band": 4},
                                                    "result": "ok", "output": "D:/marci"}]}, ctx)
        drafts = [r for r in p["runs"] if r["draft"]]
        self.assertEqual(len(drafts), 1)
        panel.refresh()
        self.assertEqual(panel.tree.topLevelItemCount(), 2)
        texts = [panel.tree.topLevelItem(i).text(1) for i in range(2)]
        self.assertIn("Draft · MARCI mosaic", texts)
        panel.search.setText("binning")
        self.assertEqual(panel.tree.topLevelItemCount(), 1)
        self.w.update_run(p["id"], drafts[0]["id"], {"draft": False})
        self.assertFalse(drafts[0]["draft"])
        self.w.delete_run(p["id"], drafts[0]["id"])
        self.assertEqual(len(p["runs"]), 1)

    def test_weekly_review_page(self):
        p = self.project("Active")
        self.project("Stale")["created"] = (date.today() - timedelta(days=30)).isoformat()
        self.project("Brand new")  # created today: not "quiet for 2+ weeks"
        t = main_window.new_task("Done thing", 30)
        t["project_id"] = p["id"]
        self.w.data["tasks"].append(t)
        self.w.render_tasks()
        for i in range(self.w.tasks_list.count()):
            if self.w.tasks_list.item(i).data(Qt.ItemDataRole.UserRole) == t["id"]:
                self.w.tasks_list.item(i).setCheckState(Qt.CheckState.Checked)
        self.w.show_page("weekly")
        page = self.w.weekly_page
        self.assertIn("Done thing", page.projects_lbl.text())
        self.assertIn("Stale", page.idle_lbl.text())
        self.assertNotIn("Brand new", page.idle_lbl.text())
        self.w.request_weekly_review()
        kind, prompt, start = self.jobs[-1]
        self.assertEqual(kind, "weekly_review")
        self.assertIn("Active", prompt)
        self.w.on_job_done("weekly_review", {"summary": "Good week.", "push": [
            {"project": "Active", "why": "Close", "next": [{"title": "Write intro", "minutes": 60}]}]}, start)
        page.refresh()
        self.assertIn("Write intro", page.result.text())
        self.assertTrue(page.add_btn.isVisibleTo(page))
        self.assertEqual(self.w.add_weekly_steps(), 1)
        self.assertTrue(any(x["title"] == "Write intro" and x["project_id"] == p["id"] for x in self.w.data["tasks"]))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class WebResearchTests(_Window):
    def setUp(self):
        super().setUp()
        self.env = patch.dict(os.environ, {"HERMES_ACCESS_KEY": "test-key-123"})
        self.env.start()
        self.ts = patch.object(web_server, "tailscale_ip", lambda: None)
        self.ts.start()
        self.port = free_port()
        self.w.data["web_port"] = self.port
        self.w.enable_web(True)
        self.base = f"http://127.0.0.1:{self.port}"
        jar = http.cookiejar.CookieJar()

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect)
        self.call("/login", urllib.parse.urlencode({"key": "test-key-123"}).encode(),
                  {"Content-Type": "application/x-www-form-urlencoded"})

    def tearDown(self):
        self.w.enable_web(False)
        self.ts.stop()
        self.env.stop()
        super().tearDown()

    def call(self, path, data=None, headers=None):
        out = {}

        def run():
            req = urllib.request.Request(self.base + path, data=data, headers=headers or {})
            try:
                with self.opener.open(req, timeout=10) as r:
                    out["status"], out["body"] = r.status, r.read()
            except urllib.error.HTTPError as e:
                out["status"], out["body"] = e.code, e.read()
        t = threading.Thread(target=run)
        t.start()
        end = time.time() + 15
        while t.is_alive() and time.time() < end:
            self.app.processEvents()
            time.sleep(0.005)
        t.join(0.1)
        return out["status"], json.loads(out["body"] or b"{}")

    def action(self, **body):
        return self.call("/api/action", json.dumps(body).encode(), {"Content-Type": "application/json", "X-Hermes": "1"})

    def test_deadline_and_plan_backward_from_the_web(self):
        _, st = self.action(type="create_project", title="Thesis ch. 2")
        pid = st["selected_project_id"]
        for title in ("Outline 60m", "Draft methods 90m", "Figures 120m"):
            self.action(type="add_project_task", project_id=pid, title=title)
        due = (date.today() + timedelta(days=28)).isoformat()
        status, st = self.action(type="set_deadline", project_id=pid, date=due, label="Chapter 2")
        self.assertEqual(status, 200)
        dl = st["research"]["deadlines"][pid]
        self.assertIn("3 tasks over 4 weeks", dl["headline"])
        _, st = self.action(type="plan_backward", project_id=pid)
        self.assertEqual(len(st["plan"]["changes"]), 3)
        self.assertFalse(any(t.get("due") for t in st["tasks"] if t["project_id"] == pid))  # preview only
        _, st = self.action(type="plan_backward", project_id=pid, apply=True)
        self.assertTrue(all(t.get("due") for t in st["tasks"] if t["project_id"] == pid))
        _, st = self.action(type="set_deadline", project_id=pid, date="")
        self.assertNotIn(pid, st["research"]["deadlines"])

    def test_papers_and_runs_from_the_web(self):
        _, st = self.action(type="create_project", title="Dust")
        pid = st["selected_project_id"]
        status, st = self.action(type="add_paper", project_id=pid, text="2301.01234")
        self.assertEqual(status, 200)
        paper_id = st["paper_id"]
        self.settle()
        _, st = self.call("/api/state")
        paper = st["projects"][0]["papers"][0]
        self.assertEqual(paper["title"], META["title"])
        self.assertEqual(paper["lookup"], "summarising")
        self.assertEqual(self.jobs[-1][0], "paper_summary")
        _, st = self.action(type="update_paper", project_id=pid, paper_id=paper_id, status="read", notes="Key figure 3")
        paper = st["projects"][0]["papers"][0]
        self.assertEqual((paper["status"], paper["notes"]), ("read", "Key figure 3"))
        status, st = self.action(type="update_paper", project_id=pid, paper_id=paper_id, status="skimmed")
        self.assertEqual(status, 400)

        _, st = self.action(type="add_run", project_id=pid, what="CRISM run", params="binning = 2", date="2026-12-01")
        run_id = st["run_id"]
        _, st = self.action(type="update_run", project_id=pid, run_id=run_id, result="worked")
        self.assertEqual(st["projects"][0]["runs"][0]["result"], "worked")
        status, _ = self.action(type="add_run", project_id=pid, what="")
        self.assertEqual(status, 400)
        self.action(type="draft_runs", project_id=pid, notes="ran it again")
        self.assertEqual(self.jobs[-1][0], "run_draft")
        _, st = self.action(type="delete_run", project_id=pid, run_id=run_id)
        self.assertEqual(st["projects"][0]["runs"], [])
        _, st = self.action(type="delete_paper", project_id=pid, paper_id=paper_id)
        self.assertEqual(st["projects"][0]["papers"], [])

    def test_weekly_endpoint(self):
        _, st = self.action(type="create_project", title="Idle one")
        self.w.data["projects"][0]["created"] = "2026-01-01"
        status, wk = self.call("/api/weekly")
        self.assertEqual(status, 200)
        self.assertTrue(wk["is_current"])
        self.assertEqual([r["title"] for r in wk["idle"]], ["Idle one"])
        self.action(type="weekly_write", start=wk["start"])
        self.assertEqual(self.jobs[-1][0], "weekly_review")
        _, last = self.call("/api/weekly?start=2026-01-07")
        self.assertEqual(last["start"], "2026-01-05")

    def test_page_has_the_new_controls(self):
        html = (Path(web_server.__file__).parent / "web" / "app.html").read_text(encoding="utf-8")
        for needle in ('data-page="weekly"', 'id="page-weekly"', "data-ptab", '"add_paper"', '"draft_runs"',
                       '"plan_backward"', '"weekly_write"', "/api/weekly"):
            self.assertIn(needle, html)


if __name__ == "__main__":
    unittest.main()
