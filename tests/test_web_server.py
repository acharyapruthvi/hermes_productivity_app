"""End-to-end tests for the web server embedded in the desktop app."""
import http.cookiejar
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication

import main_window
import web_server
from tests.qt_cleanup import dispose


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class WebServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        d = Path(self.temp_dir.name)
        self.patches = [patch.object(main_window, "CONFIG_DIR", d),
                        patch.object(main_window, "DATA_FILE", d / "app_data.json"),
                        patch.object(web_server, "tailscale_ip", lambda: None),
                        patch.object(main_window.ProductivityMainWindow, "load_calendar_range", lambda *a: None),
                        patch.dict(os.environ, {"HERMES_ACCESS_KEY": "test-key-123"})]
        for p in self.patches:
            p.start()
        self.w = main_window.ProductivityMainWindow(auto_plan=False)
        self.w.play_chime = lambda mode="work": None
        self.w.ask_what_was_done = lambda: None
        self.w.enqueue = lambda *a, **k: None  # never call the real Hermes
        self.w.load_calendar_range = lambda *a: None  # or Google Calendar
        self.port = free_port()
        self.w.data["web_port"] = self.port
        self.w.enable_web(True)
        self.base = f"http://127.0.0.1:{self.port}"
        self.jar = http.cookiejar.CookieJar()

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), NoRedirect)

    def tearDown(self):
        self.w.enable_web(False)
        self.w.wait_for_workers()
        self.app.processEvents()
        dispose(self.w)
        for p in self.patches:
            p.stop()
        self.temp_dir.cleanup()

    # requests run on a worker thread while this (GUI) thread keeps the event loop going
    def call(self, path, data=None, headers=None, method=None):
        out = {}

        def run():
            req = urllib.request.Request(self.base + path, data=data, headers=headers or {}, method=method)
            try:
                with self.opener.open(req, timeout=10) as r:
                    out["status"], out["body"], out["headers"] = r.status, r.read(), r.headers
            except urllib.error.HTTPError as e:
                out["status"], out["body"], out["headers"] = e.code, e.read(), e.headers
        t = threading.Thread(target=run)
        t.start()
        end = time.time() + 15
        while t.is_alive() and time.time() < end:
            self.app.processEvents()
            time.sleep(0.005)
        t.join(0.1)
        return out["status"], out["body"], out["headers"]

    def login(self):
        return self.call("/login", urllib.parse.urlencode({"key": "test-key-123"}).encode(),
                         {"Content-Type": "application/x-www-form-urlencoded"})

    def action(self, **body):
        status, raw, _ = self.call("/api/action", json.dumps(body).encode(),
                                   {"Content-Type": "application/json", "X-Hermes": "1"})
        return status, json.loads(raw or b"{}")

    def test_projects_groups_and_work_on_group_from_the_web(self):
        self.login()
        status, st = self.action(type="create_project", title="MARCI MOC", description="Cap mosaics")
        self.assertEqual(status, 200)
        pid = st["selected_project_id"]
        _, st = self.action(type="create_group", project_id=pid, title="Figures")
        gid = st["projects"][0]["groups"][0]["id"]
        for title in ("Plot cap edge 30m", "Caption figures !high"):
            _, st = self.action(type="add_project_task", project_id=pid, group_id=gid, title=title)
        tasks = [t for t in st["tasks"] if t["project_id"] == pid]
        self.assertEqual([(t["title"], t["group_id"], t["minutes"]) for t in tasks],
                         [("Plot cap edge", gid, 30), ("Caption figures", gid, 25)])
        self.assertEqual(st["group_summaries"][0]["open"], 2)
        # details: move a task out of the group and give it a due date
        _, st = self.action(type="edit_task", id=tasks[0]["id"], group_id="", due="2026-12-04T09:00", minutes=45)
        moved = next(t for t in st["tasks"] if t["id"] == tasks[0]["id"])
        self.assertEqual((moved["group_id"], moved["due"], moved["minutes"]), ("", "2026-12-04T09:00", 45))
        status, _ = self.action(type="edit_task", id=tasks[0]["id"], group_id="nope")
        self.assertEqual(status, 400)
        # work on the group: high priority task is picked, the banner shows it
        _, st = self.action(type="start_group", project_id=pid, group_id=gid)
        self.assertEqual(st["active_group"]["group_id"], gid)
        self.assertEqual(st["banner"]["kind"], "group")
        self.assertIn("MARCI MOC → Figures", st["banner"]["text"])
        self.assertEqual(st["order"][0], tasks[1]["id"])
        self.assertTrue(st["timer"]["running"])
        _, st = self.action(type="exit_group")
        self.assertIsNone(st["active_group"])
        self.assertIsNone(st["banner"])
        # rename, then delete the group: its task stays, ungrouped
        _, st = self.action(type="rename_group", project_id=pid, group_id=gid, title="Final figures")
        self.assertEqual(st["projects"][0]["groups"][0]["title"], "Final figures")
        _, st = self.action(type="delete_group", project_id=pid, group_id=gid)
        self.assertEqual(st["projects"][0]["groups"], [])
        self.assertEqual(len([t for t in st["tasks"] if t["project_id"] == pid]), 2)

    def test_checkin_offer_and_replan_confirm_from_the_web(self):
        self.login()
        a, b = main_window.new_task("Keep me", 25), main_window.new_task("Move me", 25)
        self.w.data["tasks"] += [a, b]
        self.w.render_tasks()
        pressed = []
        self.w.show_offer("Figures has 2 tasks (50 min). Start?",
                          [("Start", lambda: pressed.append("start"), True), ("Not now", self.w.dismiss_offer, False)])
        _, st = self.call_state()
        self.assertEqual(st["banner"]["kind"], "offer")
        self.assertEqual([x["label"] for x in st["banner"]["actions"]], ["Start", "Not now"])
        self.action(type="offer", index=0)
        self.assertEqual(pressed, ["start"])
        _, st = self.action(type="offer", index=1)
        self.assertIsNone(st["banner"])
        # Hermes's replan waits for a yes from either screen
        self.w.on_job_done("replan", {"keep": [a["id"]], "defer": [b["id"]], "note": "Too much."}, None)
        st = self.call_state()[1]
        self.assertEqual(st["replan"]["defer"], [{"id": b["id"], "title": "Move me"}])
        self.assertFalse(b.get("due"))
        _, st = self.action(type="replan_confirm", accept=True)
        self.assertIsNone(st["replan"])
        self.assertTrue(b["due"].endswith("T09:00"))
        self.assertFalse(a.get("due"))

    def test_clear_today_from_the_web(self):
        self.login()
        self.action(type="add_task", title="One")
        _, st = self.action(type="clear_today")
        self.assertEqual(len(st["aside"]), 1)
        self.assertEqual(st["order"], [])
        self.assertEqual(st["banner"]["kind"], "aside")
        self.assertEqual(len(st["tasks"]), 1)
        _, st = self.action(type="bring_back_today")
        self.assertEqual(st["aside"], [])
        self.assertEqual(len(st["order"]), 1)

    def test_clear_today_for_good_from_the_web(self):
        self.login()
        self.action(type="add_task", title="One")
        _, st = self.action(type="add_task", title="Two")
        ids = [t["id"] for t in st["tasks"]]
        status, st = self.action(type="move_off_today")
        self.assertEqual(status, 200)
        self.assertEqual(st["order"], [])
        self.assertTrue(all(t["off_today"] for t in st["tasks"]))
        status, _ = self.action(type="move_off_today")
        self.assertEqual(status, 400)                       # already empty
        _, st = self.action(type="undo_move_off_today")
        self.assertEqual(len(st["order"]), 2)
        self.action(type="move_off_today")
        _, st = self.action(type="put_back_today", ids=[ids[0]])
        self.assertEqual(st["order"], [ids[0]])
        _, st = self.action(type="edit_task", id=ids[1], on_today=True)
        self.assertEqual(sorted(st["order"]), sorted(ids))
        _, st = self.action(type="edit_task", id=ids[1], on_today=False)
        self.assertEqual(st["order"], [ids[0]])

    def test_theme_from_the_web(self):
        import theme
        from PyQt6.QtCore import QEvent, QThread
        # Restyling repolishes every widget in the process. Earlier test modules leave their closed main
        # windows alive, which makes one restyle take >10 s here (0.06 s in the real app), so free them.
        for old in QApplication.topLevelWidgets():
            if (isinstance(old, main_window.ProductivityMainWindow) and old is not self.w and not old.isVisible()
                    and not any(t.isRunning() for t in old.findChildren(QThread))):
                old.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.login()
        try:
            _, st = self.call_state()
            self.assertEqual(st["theme"]["theme"], "classic")
            self.assertIn("--accent", st["theme"]["light"])
            self.assertIn("--accent", st["theme"]["dark"])
            self.assertEqual([t["key"] for t in st["themes"]], list(theme.THEMES))
            status, st = self.action(type="set_theme", theme="ocean")
            self.assertEqual(status, 200)
            self.assertEqual(st["theme"]["theme"], "ocean")
            self.assertEqual(self.w.appearance()["theme"], "ocean")
            self.assertEqual(self.w.pet.color_name, "Ocean")
            _, st = self.action(type="set_theme", mode="dark", accent="#ffff00")
            self.assertEqual((st["theme"]["appearance"], st["theme"]["accent"]), ("dark", "#FFFF00"))
            self.assertTrue(theme.IS_DARK)
            status, st = self.action(type="set_theme", accent="red")
            self.assertEqual(status, 400)
            status, _ = self.action(type="set_theme", theme="nope")
            self.assertEqual(status, 400)
            _, st = self.action(type="set_theme", accent="")
            self.assertEqual(st["theme"]["accent"], "")
        finally:
            theme.configure("classic", "system", "")
            theme.apply(self.app)

    def test_ramble_from_the_web(self):
        import ramble
        jobs = []
        self.w.enqueue = lambda kind, prompt, ctx=None: jobs.append((kind, prompt, ctx))
        self.w.notify = lambda *a, **k: None
        self.login()
        _, st = self.call_state()
        self.assertEqual(st["ramble_state"]["status"], "idle")
        _, st = self.action(type="ramble_text", text="draft from the Mac", project_id="")
        self.assertEqual(st["ramble_state"]["transcript"], "draft from the Mac")
        self.assertEqual(self.w.data["ramble_draft"]["text"], "draft from the Mac")
        status, st = self.action(type="ramble_plan", text="The cap paper, figures first")
        self.assertEqual(status, 200)
        self.assertEqual(st["ramble_state"]["status"], "thinking")
        self.assertEqual(jobs[-1][0], "ramble")
        status, _ = self.action(type="ramble_plan", text="again")  # one at a time
        self.assertEqual(status, 400)
        plan = {"title": "Cap paper", "groups": [{"title": "Figures", "tasks": [
            {"title": "Plot edge", "minutes": 30, "priority": "high"}, {"title": "Mosaic", "minutes": 45}]}],
            "questions": ["Which years?"]}
        self.w.on_job_done("ramble", plan, jobs[-1][2])
        if self.w._ramble_dlg is not None:
            self.w._ramble_dlg.hide()
        _, st = self.call_state()
        self.assertEqual(st["ramble_state"]["status"], "ready")
        self.assertEqual(st["ramble_state"]["plan"]["groups"][0]["tasks"][0]["title"], "Plot edge")
        rows = st["ramble_state"]["rows"]
        self.assertEqual([r["title"] for r in rows], ["Plot edge", "Mosaic"])
        status, _ = self.action(type="ramble_update", answers={}, note="", edits=rows)
        self.assertEqual(status, 400)                      # nothing answered, no note
        _, st = self.action(type="ramble_answers", answers={"Which years?": "MY 3"}, note="draft")
        self.assertEqual(self.w.data["ramble_draft"]["answers"], {"Which years?": "MY 3"})
        rows[1]["ticked"] = False                           # untick "Mosaic"
        status, st = self.action(type="ramble_update", answers={"Which years?": "MY 32 and 33"},
                                 note="Shorten the introduction", edits=rows)
        self.assertEqual(status, 200)
        self.assertEqual(st["ramble_state"]["status"], "updating")
        self.assertEqual(st["ramble_state"]["answers"], {"Which years?": "MY 32 and 33"})
        self.assertEqual(jobs[-1][0], "ramble_update")
        self.assertIn("MY 32 and 33", jobs[-1][1])
        self.assertIn("Shorten the introduction", jobs[-1][1])
        self.assertIn("Unticked (removed by the user, never re-add): Mosaic", jobs[-1][1])
        updated = json.loads(json.dumps(plan))             # Hermes re-adds Mosaic: it must stay out
        updated["groups"][0]["tasks"][0]["minutes"] = 50
        self.w.on_job_done("ramble_update", updated, jobs[-1][2])
        _, st = self.call_state()
        R = st["ramble_state"]
        self.assertEqual([t["title"] for t in R["plan"]["groups"][0]["tasks"]], ["Plot edge"])
        self.assertEqual(R["plan"]["groups"][0]["tasks"][0]["minutes"], 50)
        self.assertEqual(R["plan"]["questions"], [])       # answered -> gone
        self.assertEqual(R["qa"], [["Which years?", "MY 32 and 33"]])
        self.assertEqual(R["change_summary"], "1 changed")
        self.assertEqual(R["versions"], 1)
        status, st = self.action(type="ramble_undo_update")
        self.assertEqual(status, 200)
        self.assertEqual(st["ramble_state"]["plan"]["groups"][0]["tasks"][0]["minutes"], 30)
        self.assertEqual(st["ramble_state"]["answers"], {"Which years?": "MY 32 and 33"})
        self.assertEqual(st["ramble_state"]["versions"], 0)
        status, _ = self.action(type="ramble_undo_update")
        self.assertEqual(status, 400)
        edited = dict(st["ramble_state"]["plan"], title="Cap paper v2")
        edited["groups"] = [{"title": "Figures", "tasks": [{"title": "Plot edge", "minutes": 20, "priority": "low"}]}]
        status, st = self.action(type="ramble_create", plan=edited, project_id="")
        self.assertEqual(status, 200)
        p = next(p for p in st["projects"] if p["title"] == "Cap paper v2")
        self.assertEqual(p["open_questions"], [])         # answered, so it is a note, not open
        self.assertEqual(p["notes"], "The cap paper, figures first\n\nQ: Which years?\nA: MY 32 and 33")
        tasks = [t for t in st["tasks"] if t["project_id"] == p["id"]]
        self.assertEqual([(t["title"], t["minutes"], t["priority"]) for t in tasks], [("Plot edge", 20, "low")])
        self.assertEqual(st["ramble_state"]["status"], "idle")
        self.assertNotIn("ramble_draft", self.w.data)
        status, _ = self.action(type="ramble_create", plan={"groups": []})
        self.assertEqual(status, 400)
        self.assertEqual(len(st["projects"]), 1)

    def test_ramble_audio_upload(self):
        import ramble
        headers = {"Content-Type": "audio/webm", "X-Hermes": "1"}
        status, _, _ = self.call("/api/ramble/audio", b"x" * 100, headers)
        self.assertEqual(status, 401)
        self.login()
        status, _, _ = self.call("/api/ramble/audio", b"x" * 100, {"Content-Type": "audio/webm"})
        self.assertEqual(status, 400)  # the CSRF header is required
        with patch.object(ramble, "whisper_available", lambda: False):
            status, raw, _ = self.call("/api/ramble/audio", b"x" * 100, headers)
        self.assertEqual(status, 400)
        self.assertIn("pip install faster-whisper", json.loads(raw)["error"])
        seen = {}

        def fake(audio, name):
            seen["bytes"], seen["name"], seen["gui"] = audio.read(), name, threading.current_thread().name
            return "Spoken words."
        self.w.ramble_text_changed("Typed first.", "")
        with patch.object(ramble, "whisper_available", lambda: True), \
                patch.object(ramble, "model_downloaded", lambda name: True), \
                patch.object(ramble, "transcribe", fake):
            status, raw, _ = self.call("/api/ramble/audio", b"webm-bytes", headers)
            st = json.loads(raw)
        self.assertEqual(status, 200)
        self.assertEqual(seen["bytes"], b"webm-bytes")
        self.assertEqual(seen["name"], "small.en")
        self.assertNotEqual(seen["gui"], threading.main_thread().name)  # never on the GUI thread
        self.assertEqual(st["heard"], "Spoken words.")
        self.assertEqual(st["ramble_state"]["transcript"], "Typed first.\nSpoken words.")
        self.assertEqual(st["ramble_state"]["status"], "idle")
        with patch.object(ramble, "whisper_available", lambda: True), \
                patch.object(ramble, "MAX_UPLOAD_BYTES", 10):
            status, _, _ = self.call("/api/ramble/audio", b"x" * 11, headers)
        self.assertEqual(status, 413)

    def call_state(self):
        status, raw, _ = self.call("/api/state")
        return status, json.loads(raw)

    def test_requires_sign_in(self):
        status, _, _ = self.call("/api/state")
        self.assertEqual(status, 401)
        status, _, headers = self.call("/")
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/login")
        status, _, headers = self.call("/login", urllib.parse.urlencode({"key": "wrong"}).encode())
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/login?bad=1")
        status, body, _ = self.call("/login?bad=1")
        self.assertIn(b"didn't work", body)
        status, _, _ = self.call("/api/state")
        self.assertEqual(status, 401)

    def test_login_and_state(self):
        status, _, headers = self.login()
        self.assertEqual(status, 303)
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        status, body, _ = self.call("/")
        self.assertEqual(status, 200)
        self.assertIn(b"<canvas id=\"pixel\"", body)
        status, raw, _ = self.call("/api/state")
        self.assertEqual(status, 200)
        st = json.loads(raw)
        for key in ("tasks", "timer", "pet", "hermes", "weather", "session_question"):
            self.assertIn(key, st)

    def test_key_link_signs_in(self):
        status, _, headers = self.call("/?key=test-key-123")
        self.assertEqual(status, 303)
        status, _, _ = self.call("/api/state")
        self.assertEqual(status, 200)

    def test_post_needs_header(self):
        self.login()
        status, _, _ = self.call("/api/action", json.dumps({"type": "add_task", "title": "x"}).encode(),
                                 {"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertNotIn("x", [t["title"] for t in self.w.data["tasks"]])

    def test_task_actions_change_desktop(self):
        self.login()
        status, st = self.action(type="add_task", title="Write the report")
        self.assertEqual(status, 200)
        task = next(t for t in st["tasks"] if t["title"] == "Write the report")
        self.assertIn("Write the report", [t["title"] for t in self.w.data["tasks"]])
        _, st = self.action(type="toggle_task", id=task["id"])
        self.assertTrue(next(t for t in st["tasks"] if t["id"] == task["id"])["done"])
        self.assertTrue(self.w.find_task(task["id"])["done"])
        _, st = self.action(type="rename_task", id=task["id"], title="Send the report")
        self.assertEqual(self.w.find_task(task["id"])["title"], "Send the report")
        _, st = self.action(type="delete_task", id=task["id"])
        self.assertIsNone(self.w.find_task(task["id"]))
        status, st = self.action(type="toggle_task", id="nope")
        self.assertEqual(status, 400)

    def test_delete_project_keeps_tasks_and_can_be_undone_from_web(self):
        self.login()
        _, st = self.action(type="create_project", title="Old project")
        project = next(p for p in st["projects"] if p["title"] == "Old project")
        _, st = self.action(type="add_project_task", project_id=project["id"], title="Keep this task")
        task_id = next(t for t in st["tasks"] if t["title"] == "Keep this task")["id"]

        status, st = self.action(type="delete_project", project_id=project["id"], keep_tasks=True)
        self.assertEqual(status, 200)
        self.assertNotIn(project["id"], [p["id"] for p in st["projects"]])
        self.assertNotEqual(st["selected_project_id"], project["id"])
        self.assertEqual(self.w.find_task(task_id)["project_id"], "")

        status, st = self.action(type="undo_delete_project")
        self.assertEqual(status, 200)
        self.assertIn(project["id"], [p["id"] for p in st["projects"]])
        self.assertEqual(self.w.find_task(task_id)["project_id"], project["id"])

    def test_delete_project_and_its_tasks_can_be_undone_from_web(self):
        self.login()
        _, st = self.action(type="create_project", title="Discard project")
        project = next(p for p in st["projects"] if p["title"] == "Discard project")
        _, st = self.action(type="add_project_task", project_id=project["id"], title="Remove this task")
        task_id = next(t for t in st["tasks"] if t["title"] == "Remove this task")["id"]

        status, st = self.action(type="delete_project", project_id=project["id"], keep_tasks=False)
        self.assertEqual(status, 200)
        self.assertIsNone(self.w.find_task(task_id))
        self.assertNotIn(project["id"], [p["id"] for p in st["projects"]])

        _, st = self.action(type="undo_delete_project")
        self.assertEqual(self.w.find_task(task_id)["project_id"], project["id"])
        self.assertIn(project["id"], [p["id"] for p in st["projects"]])

    def test_research_fields_survive_web_state(self):
        project = self.w.create_project("Mars spectroscopy", "Finish the LPSC abstract")
        self.w.task_input.setText("Draft results figure 30m")
        self.w.add_task()
        task = self.w.data["tasks"][-1]
        task.update({"project_id": project["id"], "actual_minutes": 12,
                     "due": "2026-12-10T17:00", "scheduled_start": "2026-12-04T09:00",
                     "repeat": "weekly", "reminder_minutes": 20})
        self.login()
        status, raw, _ = self.call("/api/state")
        self.assertEqual(status, 200)
        state = json.loads(raw)
        self.assertEqual(state["projects"][0]["title"], "Mars spectroscopy")
        sent = next(t for t in state["tasks"] if t["id"] == task["id"])
        for field in ("project_id", "actual_minutes", "due", "scheduled_start", "repeat", "reminder_minutes"):
            self.assertEqual(sent[field], task[field])

    def test_timer_and_pet(self):
        self.login()
        _, st = self.action(type="timer", op="start")
        self.assertTrue(st["timer"]["running"])
        self.assertEqual(st["pet"]["state"], "focus")
        _, st = self.action(type="timer", op="pause")
        self.assertFalse(st["timer"]["running"])
        _, st = self.action(type="timer", op="break")
        self.assertEqual(st["timer"]["mode"], "break")
        _, st = self.action(type="pet_color", color="Mint")
        self.assertEqual(self.w.pet.color_name, "Mint")
        from pet_widget import PET_COLORS
        self.assertEqual(st["pet"]["colors"], {name: list(colors) for name, colors in PET_COLORS.items()})
        self.assertEqual(st["pet"]["color"], "Mint")
        self.assertEqual(self.w.data["pet_color"], "Mint")
        status, _ = self.action(type="pet_color", color="Plaid")
        self.assertEqual(status, 400)

    def test_web_colour_wakes_dozing_orb_and_survives_restart_until_a_theme_is_picked(self):
        import theme
        self.login()
        self.w.pet.set_state("sleepy")
        self.w.pet._base_message = None          # dozed because the PC mouse was idle
        _, st = self.action(type="pet_color", color="Ember")
        self.assertEqual((st["pet"]["state"], st["pet"]["color"]), ("idle", "Ember"))
        self.assertEqual(self.w.data["pet_color"], "Ember")
        self.w.apply_appearance(save=False)       # a refresh/restart re-applies the theme only
        self.assertEqual(self.w.pet.color_name, "Ember")
        key = next(k for k, t in theme.THEMES.items() if t.get("orb") and t["orb"] != "Ember")
        _, st = self.action(type="set_theme", theme=key)
        self.assertEqual(st["pet"]["color"], theme.THEMES[key]["orb"])

    def test_model_picker(self):
        import hermes_client as hc
        self.login()
        _, st = self.action(type="refresh_weather")
        self.assertIn("models", st)
        self.assertEqual(st["models"][st["model_index"]]["label"], "Hermes default")
        pick = next(m for m in st["models"] if m["kind"] == "model" and m["i"] > 0)
        _, st = self.action(type="set_model", index=pick["i"])
        self.assertEqual(st["model_index"], next(m["i"] for m in st["models"] if m["label"] == pick["label"]))
        self.assertEqual(self.w.model_box.currentText(), pick["label"])
        _, st = self.action(type="set_model", provider="openrouter", model="some/model")
        self.assertEqual((hc.CURRENT_PROVIDER, hc.CURRENT_MODEL), ("openrouter", "some/model"))
        self.assertEqual(self.w.data["model"], "some/model")
        self.assertEqual(st["models"][st["model_index"]]["label"], "openrouter: some/model")
        header = next(m for m in st["models"] if m["kind"] == "header")
        self.assertEqual(self.action(type="set_model", index=header["i"])[0], 400)
        self.action(type="set_model", index=0)
        self.assertEqual((hc.CURRENT_PROVIDER, hc.CURRENT_MODEL), ("", ""))

    def test_weather_retries_after_network_error(self):
        from unittest.mock import patch as p
        with p.object(main_window.QTimer, "singleShot") as later:
            self.w.weather._on_failed("Can't reach the weather service")
            self.assertEqual(later.call_args[0][0], 30_000)
            self.w.weather._on_failed("Can't reach the weather service")
            self.assertEqual(later.call_args[0][0], 60_000)
            later.reset_mock()
            self.w.weather._on_failed('City "Nowhere" not found')
            later.assert_not_called()

    def test_review_and_session_answer(self):
        self.login()
        status, raw, _ = self.call("/api/review?day=")
        self.assertEqual(status, 200)
        r = json.loads(raw)
        self.assertEqual(len(r["week"]), 7)
        self.action(type="review_mood", day=r["day"], mood=4)
        self.assertEqual(self.w.day_record(r["day"])["mood"], 4)
        sent = []
        self.w.enqueue = lambda kind, *a, **k: sent.append(kind)
        self.w.ask_what_was_done = main_window.ProductivityMainWindow.ask_what_was_done.__get__(self.w)
        self.w.ask_what_was_done()
        self.assertTrue(self.action(type="add_task", title="probe")[1]["session_question"])
        _, st = self.action(type="session_answer", text="Finished the outline")
        self.assertFalse(st["session_question"])
        self.assertEqual(sent[-1], "after")


    def test_public_files_need_no_sign_in(self):
        for path in ("/sw.js", "/manifest.webmanifest", "/icon.png"):
            status, body, _ = self.call(path)
            self.assertEqual(status, 200, path)
        status, body, _ = self.call("/sw.js")
        self.assertIn(b"showNotification", body)
        self.assertEqual(json.loads(self.call("/manifest.webmanifest")[1])["scope"], "/")

    def test_push_subscribe_and_unsubscribe(self):
        status, _, _ = self.call("/api/push")
        self.assertEqual(status, 401)
        self.login()
        status, raw, _ = self.call("/api/push")
        info = json.loads(raw)
        self.assertEqual(status, 200)
        self.assertTrue(info["available"])
        self.assertGreater(len(info["key"]), 80)  # base64url of a 65-byte P-256 point
        sent = []
        push = self.w.web.push
        with patch.object(push, "send", lambda *a, **k: sent.append((a, k))):
            status, _, _ = self.call("/api/push/subscribe", json.dumps({"subscription": {"endpoint": "nope"}}).encode(),
                                     {"Content-Type": "application/json", "X-Hermes": "1"})
            self.assertEqual(status, 400)
            sub = {"endpoint": "https://example.invalid/x", "keys": {"p256dh": "abc", "auth": "def"}}
            status, raw, _ = self.call("/api/push/subscribe", json.dumps({"subscription": sub, "device": "iPhone"}).encode(),
                                       {"Content-Type": "application/json", "X-Hermes": "1"})
            self.assertEqual(status, 200)
            self.assertTrue(push.has(sub["endpoint"]))
            self.assertEqual(sent[-1][1]["only"], sub["endpoint"])  # welcome notification
            info = json.loads(self.call("/api/push?endpoint=" + urllib.parse.quote(sub["endpoint"]))[1])
            self.assertTrue(info["subscribed"])
            self.w.notify("Break's over", "Back to it", "hermes-timer")
            self.assertEqual(sent[-1][0][:2], ("Break's over", "Back to it"))
            self.call("/api/push/unsubscribe", json.dumps({"endpoint": sub["endpoint"]}).encode(),
                      {"Content-Type": "application/json", "X-Hermes": "1"})
            self.assertFalse(push.has(sub["endpoint"]))


@unittest.skipUnless(shutil.which("node"), "Node.js is needed to execute the web orb JavaScript")
class WebOrbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (Path(__file__).resolve().parents[1] / "web" / "app.html").read_text(encoding="utf-8")
        cls.script = re.search(r"<script>(.*?)</script>", cls.html, re.S).group(1)
        cls.orb = re.search(r"^class Orb \{.*?^\}", cls.script, re.M | re.S).group(0)
        cls.state_colors = re.search(r"^const ORB_STATE_COLORS = \{.*?^\};", cls.script, re.M | re.S).group(0)

    def const_source(self, name):
        """`const NAME = { ... };` from the page (for tables of functions such as PET_PAINT)."""
        match = re.search(rf"^const {name} = \{{", self.script, re.M)
        self.assertIsNotNone(match, f"web const {name} is missing")
        return self._balanced(match, name) + ";"

    def function_source(self, name):
        match = re.search(rf"^function {name}\([^\n]*\) \{{", self.script, re.M)
        self.assertIsNotNone(match, f"web orb function {name} is missing")
        return self._balanced(match, name)

    def _balanced(self, match, name):
        start, opening = match.start(), self.script.find("{", match.start())
        depth, quote, escaped = 0, None, False
        for i in range(opening, len(self.script)):
            ch = self.script[i]
            if quote:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == quote:
                    quote = None
                continue
            if ch in "'\"`":
                quote = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return self.script[start:i + 1]
        self.fail(f"web orb function {name} has unbalanced braces")

    def run_js(self, *functions, orb=False, declarations="", body=""):
        chunks = ["const assert = require('node:assert/strict');"]
        if orb:
            chunks.extend([self.state_colors, self.orb])
        chunks.append(declarations)
        for name in functions:
            chunks.insert(1 if orb else len(chunks), self.function_source(name))
        chunks.append(body)
        # explicit UTF-8: Windows would otherwise use cp1252 and fail on characters like ✓ in app.html
        result = subprocess.run(["node", "-"], input="\n".join(chunks), text=True, encoding="utf-8",
                                capture_output=True, timeout=10, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_resting_colour_shows_when_ready_and_dimmed_when_dozing(self):
        # The original bug: the PC's orb dozes ("sleepy") after 4 idle minutes on the PC,
        # and the web orb then drew sleepy grey instead of the chosen colour.
        self.run_js("hex", "mix", orb=True, declarations="""
            const palette = {Blue: ["#64D2FF", "#0A84FF", "#5E5CE6"],
                             Mint: ["#7AF0CF", "#30D158", "#30B0C7"]};
            const orb = Object.create(Orb.prototype);
            Object.assign(orb, {state: "idle", color: "Blue", ripples: [], t: 0,
                                colors: palette, happiness: 1, thinking: false, late: false});
            const low = a => a.map(c => c.toLowerCase());
        """, body="""
            orb.sync({color: "Mint", state: "idle", colors: palette, happiness: 1, thinking: false, late: false});
            assert.deepEqual(low(orb.target()), low(palette.Mint));
            orb.sync({color: "Mint", state: "sleepy", colors: palette, happiness: 1, thinking: false, late: false});
            const dim = orb.target();
            assert.notDeepEqual(low(dim), low(ORB_STATE_COLORS.sleepy));
            assert.deepEqual(low(dim), low(palette.Mint.map((c, i) => mix(c, ORB_STATE_COLORS.sleepy[i], .45))));
            for (const state of ["focus", "paused", "break", "celebrate", "alert"]) {
                orb.sync({color: "Mint", state, colors: palette, happiness: 1, thinking: false, late: false});
                assert.deepEqual(low(orb.target()), low(ORB_STATE_COLORS[state]));
            }
        """)

    def test_picker_sends_choice_and_follows_the_pc_afterwards(self):
        self.run_js("hex", "mix", orb=True, declarations="""
            const calls = {items: null, actions: []};
            const palette = {Blue: ["#64D2FF", "#0A84FF", "#5E5CE6"],
                             Mint: ["#7AF0CF", "#30D158", "#30B0C7"],
                             Ocean: ["#7CDAFF", "#32ADE6", "#5856D6"]};
            const orb = Object.create(Orb.prototype);
            Object.assign(orb, {state: "sleepy", color: "Blue", ripples: [], t: 0,
                                colors: palette, happiness: 1, thinking: false, late: false});
            function menu(anchor, items) { calls.items = items; }
            function act(action) { calls.actions.push(action); }
            function renderOrbSwatches() {}
            const S = null;  // no snapshot yet: the menu still offers the orb and its colours
            const low = a => a.map(c => c.toLowerCase());
            const labels = () => calls.items.filter(Boolean).map(item => item[0]);
            const pick = text => calls.items.find(item => item && item[0].endsWith(text));
        """, body="""
            orb.colorMenu({});
            assert.deepEqual(labels(), ["✓ Orb", "✓ Colour: Blue", "   Colour: Mint", "   Colour: Ocean"]);
            assert.ok(calls.items.filter(Boolean).every(item => !item[3]));  // colours enabled for the orb
            pick("Colour: Mint")[1]();
            assert.deepEqual(calls.actions, [{type: "pet_color", color: "Mint"}]);
            assert.equal(orb.state, "idle");                     // picking wakes it
            assert.deepEqual(low(orb.target()), low(palette.Mint));
            // a change made on the desktop arrives with the next snapshot; no sticky override
            orb.sync({color: "Ocean", state: "idle", colors: palette, happiness: 1, thinking: false, late: false});
            assert.equal(orb.color, "Ocean");
            orb.colorMenu({});
            assert.ok(labels().includes("✓ Colour: Ocean"));
        """)

    def test_web_pets_paint_every_state_and_match_the_desktop_table(self):
        # The JS painters run headless against a stub canvas: every character x state, several sizes,
        # zero and huge context values. They read the very table pet_characters.PET_SPECS sends.
        import json as _json
        from pet_characters import CHARACTER_KEYS, PET_SPECS
        names = ["hex", "mix", "rgba", "easeTo", "tinted", "pen", "poly", "rrect", "paintEyes", "eyeShape"]
        out = self.run_js(*names, declarations=f"""
            const SPECS = {_json.dumps(PET_SPECS)};
            const KEYS = {_json.dumps([k for k in CHARACTER_KEYS if k != "orb"])};
            {self.const_source("PET_PAINT")}
            const calls = {{n: 0}};
            const ctx = new Proxy({{}}, {{get(target, k) {{
                if (k in target) return target[k];
                if (k === "createLinearGradient" || k === "createRadialGradient") return () => ({{addColorStop() {{}}}});
                return (...args) => {{ calls.n++; for (const a of args) if (typeof a === "number" && !Number.isFinite(a)) throw new Error("bad number in " + String(k)); }};
            }}, set(target, k, v) {{ target[k] = v; return true; }}}});
        """, body="""
            const states = ["idle", "focus", "paused", "break", "celebrate", "alert", "media", "sleepy"];
            for (const key of KEYS) for (const state of states) for (const [W, R] of [[40, 9], [280, 60], [900, 200]])
              for (const c of [{sessions: 0, tasks_done: 0, open_tasks: 0, focus_minutes: 0},
                               {sessions: 999, tasks_done: 5000, open_tasks: 400, focus_minutes: 1e6, overloaded: true}]) {
                const s = {t: 3.3, dt: .033, state, cols: SPECS[key].accent, tintK: SPECS.tint[state], sx: 1, sy: 1, W,
                           running: true, ms: 1, reduced: false, mem: {}, c: {...c, nudge_t: 2, group_done_t: 2.5}};
                for (let f = 0; f < 4; f++) {
                  const [eyes, rect] = PET_PAINT[key](ctx, W / 2, W / 2, R, s, SPECS[key]);
                  for (const v of [eyes.x, eyes.y, eyes.r, rect.x, rect.y, rect.w, rect.h]) assert.ok(Number.isFinite(v), key + " " + state);
                  const [kind, hk] = eyeShape(state, false);
                  paintEyes(ctx, eyes, kind, hk);
                }
              }
            console.log(calls.n > 1000 ? "ok" : "too few draw calls");
        """)
        self.assertIn("ok", out)

    def test_visible_pet_picker_and_character_action(self):
        self.assertIn('id="petSwatches"', self.html)
        self.assertIn('type: "pet_character"', self.html)
        self.assertIn("prefers-reduced-motion", self.html)
        self.assertLess(self.html.index('id="petPick"'), self.html.index('id="orbPick"'))

    def test_visible_orb_colour_picker_sits_next_to_theme(self):
        self.assertIn('id="orbSwatches"', self.html)
        self.assertIn('aria-label="Orb colour"', self.html)
        self.assertIn('aria-checked="${n === current}"', self.html)
        self.assertLess(self.html.index('id="themeBtn"'), self.html.index('id="orbPick"'))

    def test_ramble_preview_can_answer_refine_and_undo(self):
        self.assertIn('data-ramble-update', self.html)
        self.assertIn('data-ramble-undo', self.html)
        self.assertIn('name="ramble-edits"', self.html)
        self.assertIn('type: "ramble_update"', self.html)
        self.assertIn('type: "ramble_undo_update"', self.html)
        self.assertIn('data-ramble-answer', self.html)

    def test_ramble_preview_stays_visible_while_updating(self):
        self.assertIn('R.plan && ["ready", "updating"].includes(R.status)', self.html)
        self.assertIn("Hermes is updating the tasks", self.html)
        self.assertIn(">Update tasks<", self.html)

    def test_ramble_update_reads_the_rendered_task_rows(self):
        self.run_js("rambleRowsFromPreview", "ramblePlanFromPreview", declarations="""
            const S = {ramble_state: {plan: {title: "P", groups: [{title: "Read", tasks: [
                {title: "Old title", minutes: 25, priority: "normal"},
                {title: "Discard me", minutes: 30, priority: "low"},
            ]}], questions: []}}};
            function row(src, group, checked, title, minutes, priority, mark) {
                return {dataset: {t: "0", group, src, mark}, querySelector(selector) {
                    if (selector === "input[type=checkbox]") return {checked};
                    if (selector === "input[type=text]") return {value: title};
                    if (selector === "input[type=number]") return {value: String(minutes)};
                    if (selector === "select") return {value: priority};
                    throw new Error("Unexpected row selector: " + selector);
                }};
            }
            const rows = [row("0,0", "Read", true, "Edited title", 45, "high", "changed"),
                          row("0,1", "Read", false, "Discard me", 30, "low", ""),
                          row("", "Read", true, "Brought back", 20, "normal", "removed")];
            const box = {querySelector() { return null; }, querySelectorAll(selector) {
                assert.equal(selector, ".pt[data-t]");
                return rows;
            }};
        """, body="""
            const edits = rambleRowsFromPreview(box);
            assert.deepEqual(edits[0], {group: "Read", title: "Edited title", minutes: 45, priority: "high",
                                        ticked: true, src: [0, 0], mark: "changed"});
            assert.equal(edits[1].ticked, false);
            assert.equal(edits[2].src, null);
            const plan = ramblePlanFromPreview(box);
            assert.deepEqual(plan.groups, [{title: "Read", tasks: [
                {title: "Edited title", minutes: 45, priority: "high"},
                {title: "Brought back", minutes: 20, priority: "normal"}]}]);
            assert.equal(S.ramble_state.plan.groups[0].tasks.length, 2);
        """)

    def test_project_dialog_deletes_with_task_choice_and_immediate_undo(self):
        self.assertIn('data-del-project', self.html)
        self.assertIn('data-pa="delete"', self.html)
        self.assertIn('type: "delete_project"', self.html)
        self.assertIn('keep_tasks: keep', self.html)
        self.assertIn('label: "Undo", type: "undo_delete_project"', self.html)
        self.assertIn('Delete project, keep tasks', self.html)
        self.assertIn('Delete project and its tasks', self.html)
        self.assertIn('data-del-counts', self.html)

    def test_popup_closes_before_color_action(self):
        compact_css = re.sub(r"\s+", "", self.html)
        self.assertIn(".pop{position:fixed", compact_css)
        self.run_js("menu", "closeMenu", orb=True, declarations="""
            const calls = [];
            let present = false;
            const pop = {style: {}, children: [], offsetWidth: 190, offsetHeight: 120,
                         appendChild(b) { this.children.push(b); }, remove() { present = false; calls.push("close"); }};
            global.document = {
                createElement(tag) { return tag === "div" ? pop : {style: {}}; },
                body: {appendChild() { present = true; calls.push("open"); }},
                addEventListener() {},
            };
            global.innerWidth = 500; global.innerHeight = 800;
            global.setTimeout = () => {};
            function $(selector) { return selector === "#pop" && present ? pop : null; }
            function act(action) { calls.push(action.color); }
            function renderOrbSwatches() {}
            const S = null;
            const orb = Object.create(Orb.prototype);
            Object.assign(orb, {color: "Blue", state: "idle",
                                colors: {Blue: [], Mint: []}});
        """, body="""
            orb.colorMenu({getBoundingClientRect: () => ({left: 40, right: 40, top: 50, bottom: 50})});
            pop.children.find(b => (b.textContent || "").endsWith("Colour: Mint")).onclick();
            assert.deepEqual(calls, ["open", "close", "Mint"]);
            assert.equal(orb.color, "Mint");
            assert.equal(pop.style.left, "40px");
            assert.equal(pop.style.top, "54px");
        """)

    def test_context_menu_and_long_press_cancel_native_and_compatibility_events(self):
        compact_css = re.sub(r"\s+", "", self.html)
        self.assertIn("canvas#pixel{", compact_css)
        self.assertTrue("-webkit-touch-callout:none" in compact_css)
        self.assertTrue("-webkit-user-select:none" in compact_css)
        self.run_js(orb=True, declarations="""
            const listeners = {};
            const canvas = {addEventListener(name, fn) { listeners[name] = fn; }};
            const timeouts = [];
            global.setTimeout = (fn, delay) => { timeouts.push({fn, delay, cleared: false}); return timeouts.length - 1; };
            global.clearTimeout = id => { if (timeouts[id]) timeouts[id].cleared = true; };
            const opened = [];
            const orb = Object.create(Orb.prototype);
            orb.colorMenu = anchor => opened.push(anchor);
            function event(x, y) {
                return {clientX: x, clientY: y, prevented: 0, stopped: 0, immediate: 0,
                        preventDefault() { this.prevented++; }, stopPropagation() { this.stopped++; },
                        stopImmediatePropagation() { this.immediate++; }};
            }
        """, body="""
            orb.bindColorMenu(canvas);
            const rightClick = event(41, 52);
            listeners.contextmenu(rightClick);
            assert.equal(rightClick.prevented, 1);
            assert.equal(rightClick.stopped, 1);
            assert.equal(rightClick.immediate, 1);
            assert.deepEqual(opened[0].getBoundingClientRect(),
                             {left: 41, right: 41, top: 52, bottom: 52});

            listeners.touchstart({touches: [{identifier: 7, clientX: 80, clientY: 90}]});
            assert.equal(timeouts[0].delay, 550);
            timeouts[0].fn();
            assert.equal(opened.length, 2);
            assert.deepEqual(opened[1].getBoundingClientRect(),
                             {left: 80, right: 80, top: 90, bottom: 90});
            const touchEnd = event(80, 90);
            listeners.touchend(touchEnd);
            assert.equal(touchEnd.prevented, 1);
            assert.equal(touchEnd.stopped, 1);
            assert.equal(touchEnd.immediate, 1);
            const compatibilityClick = event(80, 90);
            listeners.click(compatibilityClick);
            assert.equal(compatibilityClick.prevented, 1);
            assert.equal(compatibilityClick.stopped, 1);
            assert.equal(compatibilityClick.immediate, 1);

            listeners.touchstart({touches: [{identifier: 8, clientX: 10, clientY: 10}]});
            const movedTimer = timeouts.at(-1);
            listeners.touchmove({touches: [{identifier: 8, clientX: 40, clientY: 40}]});
            assert.equal(movedTimer.cleared, true);
            listeners.touchcancel();
        """)


if __name__ == "__main__":
    unittest.main()
