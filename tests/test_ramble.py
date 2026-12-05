import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import focus_groups as fg
import ramble
import sync_store
from tests.qt_cleanup import dispose

PLAN = {
    "title": "MARCI cap paper",
    "description": "Write up the seasonal cap retreat. Make the figures first.",
    "groups": [
        {"title": "Figures", "tasks": [{"title": "Plot cap edge vs Ls", "minutes": 30, "priority": "high"},
                                       {"title": "Make mosaic panel", "minutes": 45}]},
        {"title": "Writing", "tasks": [{"title": "Draft introduction", "minutes": 50, "priority": "normal"}]},
    ],
    "questions": ["Which Mars years should the figures cover?"],
}


class PromptTests(unittest.TestCase):
    def test_prompt_asks_for_json_only_and_no_invented_facts(self):
        p = ramble.ramble_prompt("I need to write up the cap paper, figures first", ["LPSC abstract", "Thesis"])
        self.assertIn("I need to write up the cap paper, figures first", p)
        self.assertIn('"LPSC abstract"', p)
        self.assertIn("Do not invent", p)
        self.assertIn('"questions"', p)
        self.assertIn("2-5 groups", p)
        self.assertIn("at most 6 tasks", p)
        self.assertIn("15-60 minutes", p)
        from hermes_client import JSON_RULE
        self.assertTrue(p.endswith(JSON_RULE))

    def test_prompt_without_projects(self):
        self.assertIn("(none)", ramble.ramble_prompt("hello", []))

    def test_update_prompt_contains_transcript_current_plan_answer_and_edits(self):
        current = ramble.ticked_plan(ramble.clean_plan(PLAN), [(0, 0), (1, 0)])
        current["title"] = "Cap paper — edited"
        p = ramble.update_plan_prompt(
            "Original ramble about the cap paper", current,
            ["MY 32 and 33"], "Shorten the introduction task",
        )
        self.assertIn("Original ramble about the cap paper", p)
        self.assertIn("Cap paper — edited", p)
        self.assertIn("Plot cap edge vs Ls", p)
        self.assertNotIn("Make mosaic panel", p)
        self.assertIn("Which Mars years should the figures cover?", p)
        self.assertIn("1. Q: Which Mars years should the figures cover?", p)
        self.assertIn("A: MY 32 and 33", p)
        self.assertIn("Shorten the introduction task", p)
        self.assertIn('"groups": [{"title": "...", "tasks"', p)
        self.assertIn('"questions": ["..."]', p)
        self.assertTrue(p.endswith(ramble.JSON_RULE))

    def test_update_prompt_accepts_numbered_answer_mapping(self):
        plan = dict(PLAN, questions=["First question?", "Second question?", "Third question?"])
        p = ramble.update_plan_prompt("Transcript", plan, {1: "First answer", "2": "Second answer"}, "")
        self.assertIn("1. Q: First question?\n   A: First answer", p)
        self.assertIn("2. Q: Second question?\n   A: Second answer", p)
        self.assertIn("3. Q: Third question?\n   A: (unanswered)", p)

    def test_update_prompt_makes_unticked_and_edited_plan_authoritative(self):
        current = ramble.ticked_plan(ramble.clean_plan(PLAN), [(0, 0), (1, 0)])
        current["groups"][0]["tasks"][0].update(
            title="User renamed task", minutes=40, priority="low",
        )
        p = ramble.update_plan_prompt("Transcript", current, [], "")
        self.assertIn("User renamed task", p)
        self.assertIn("tasks absent from the current plan were unticked and must stay removed", p)
        self.assertIn("Do not re-add unticked tasks", p)
        self.assertIn("Preserve user edits to titles, minutes, priorities and groups", p)


class UpdateRoundTests(unittest.TestCase):
    """The pure parts of "Update tasks" (no Qt)."""

    def plan(self):
        return ramble.clean_plan(dict(PLAN, questions=["Which Mars years?", "Who reviews it?"]))

    def test_prompt_has_answers_skips_note_and_hand_edits(self):
        plan = self.plan()
        rows = ramble.preview_rows(plan)
        rows[0]["title"] = "Plot cap edge against Ls"
        rows[1]["ticked"] = False
        rows[2]["minutes"] = 30
        edited, edits = ramble.edits_from_rows(plan, rows)
        p = ramble.update_plan_prompt("Transcript", edited, {"Which Mars years?": "MY 32"},
                                      dict(edits, note="Deadline is Friday"))
        self.assertIn("1. Q: Which Mars years?\n   A: MY 32", p)
        self.assertIn("2. Q: Who reviews it?\n   A: (unanswered)", p)
        self.assertIn("Deadline is Friday", p)
        self.assertIn("never re-add): Make mosaic panel", p)
        self.assertIn('"Plot cap edge vs Ls" -> "Plot cap edge against Ls"', p)
        self.assertIn('Changed by the user: "Draft introduction", minutes 30', p)
        self.assertIn("leave them out of \"questions\"", p)
        self.assertIn("Do not invent", p)
        self.assertNotIn("Make mosaic panel\"", json.dumps(edited))
        self.assertTrue(p.endswith(ramble.JSON_RULE))

    def test_respect_edits_drops_unticked_keeps_renames_and_answered_questions_go(self):
        answer = ramble.clean_plan(dict(PLAN, questions=["Which Mars years?", "New gap?"]))
        out = ramble.respect_edits(answer, {"unticked": ["make MOSAIC panel"],
                                            "renamed": [["Plot cap edge vs Ls", "My title"]]},
                                   answered=["which mars years?"])
        titles = [t["title"] for g in out["groups"] for t in g["tasks"]]
        self.assertEqual(titles, ["My title", "Draft introduction"])
        self.assertEqual(out["questions"], ["New gap?"])

    def test_change_summary(self):
        old = self.plan()
        new = json.loads(json.dumps(old))
        new["groups"][0]["tasks"][0]["minutes"] = 60          # changed
        new["groups"][0]["tasks"][1]["priority"] = "high"      # changed
        new["groups"][0]["tasks"] += [{"title": "Draft methods", "minutes": 30, "priority": "normal"},
                                      {"title": "Draft results", "minutes": 30, "priority": "normal"},
                                      {"title": "Draft discussion", "minutes": 30, "priority": "normal"}]
        del new["groups"][1]                                    # "Draft introduction" removed
        diff = ramble.diff_plans(old, new)
        self.assertEqual(ramble.summarize_diff(diff), "3 added, 2 changed, 1 removed")
        rows = ramble.preview_rows(new, diff)
        self.assertEqual([r["mark"] for r in rows],
                         ["changed", "changed", "added", "added", "added", "removed"])
        self.assertEqual(rows[-1]["title"], "Draft introduction")
        self.assertFalse(rows[-1]["ticked"])
        self.assertEqual(ramble.summarize_diff(ramble.diff_plans(old, old)), "No changes to the tasks")

    def test_draft_keeps_the_preview_and_old_drafts_still_load(self):
        d = {}
        st = dict(ramble.empty_state(), plan=self.plan(), answers={"Which Mars years?": "MY 32"},
                  refine_note="note", qa=[["Q0", "A0"]], unticked=["X"], versions=[{"plan": self.plan()}])
        ramble.save_draft(d, "text", "", st)
        back = ramble.load_draft(json.loads(json.dumps(d)))
        for k in ("plan", "answers", "refine_note", "qa", "unticked", "versions"):
            self.assertEqual(back[k], st[k])
        self.assertEqual(ramble.load_draft({"ramble_draft": {"text": "old", "project_id": ""}}),
                         {"text": "old", "project_id": ""})
        self.assertEqual(ramble.load_draft({"ramble_draft": {"text": "t", "plan": self.plan(),
                                                             "answers": ["old list"]}})["answers"], {})

    def test_apply_plan_takes_question_keyed_answers_from_earlier_rounds(self):
        d = {"projects": [], "tasks": []}
        res = ramble.apply_plan(d, self.plan(), "Transcript",
                                answers={"Which Mars years?": "MY 32", "An earlier question?": "Yes"})
        notes = res["project"]["notes"]
        self.assertIn("Q: Which Mars years?\nA: MY 32", notes)
        self.assertIn("Q: An earlier question?\nA: Yes", notes)
        self.assertEqual(res["project"]["open_questions"], ["Who reviews it?"])


class CleanPlanTests(unittest.TestCase):
    def test_good_plan_is_kept(self):
        plan = ramble.clean_plan(PLAN)
        self.assertEqual(plan["title"], "MARCI cap paper")
        self.assertEqual([g["title"] for g in plan["groups"]], ["Figures", "Writing"])
        self.assertEqual(plan["groups"][0]["tasks"][1], {"title": "Make mosaic panel", "minutes": 45, "priority": "normal"})
        self.assertEqual(plan["questions"], PLAN["questions"])

    def test_bad_input_gives_an_empty_plan(self):
        for bad in (None, 42, "no json here", [], {"groups": "x"}, {"groups": [None, 3, {"tasks": []}]}):
            with self.subTest(bad=bad):
                plan = ramble.clean_plan(bad)
                self.assertEqual(plan["groups"], [])
                self.assertEqual(set(plan), {"title", "description", "groups", "questions"})

    def test_fenced_json_with_chatter(self):
        text = "Sure! Here is the plan:\n```json\n" + json.dumps(PLAN) + "\n```\nGood luck."
        self.assertEqual(ramble.clean_plan(text), ramble.clean_plan(PLAN))

    def test_partial_and_messy_answers_are_fixed(self):
        plan = ramble.clean_plan({
            "title": "  Cap   paper ",
            "groups": [
                {"title": "Figures", "tasks": ["Plot edge", {"title": "  "}, {"title": "Tiny", "minutes": 2},
                                               {"title": "Huge", "minutes": 300, "priority": "URGENT"},
                                               {"title": "plot edge", "minutes": 20}]},
                {"title": "", "tasks": [{"title": "No group name", "minutes": "40"}]},
                {"title": "figures", "tasks": [{"title": "Caption", "minutes": "abc", "priority": "LOW"}]},
                {"title": "Empty", "tasks": []},
            ],
            "questions": ["Which years?", "which years?", "", None],
        })
        self.assertEqual(plan["title"], "Cap paper")
        self.assertEqual(plan["description"], "")
        figs = plan["groups"][0]
        self.assertEqual([t["title"] for t in figs["tasks"]], ["Plot edge", "Tiny", "Huge", "Caption"])
        self.assertEqual([t["minutes"] for t in figs["tasks"]], [25, 15, 60, 25])
        self.assertEqual([t["priority"] for t in figs["tasks"]], ["normal", "normal", "normal", "low"])
        self.assertEqual(plan["groups"][1], {"title": "Tasks", "tasks": [{"title": "No group name", "minutes": 40,
                                                                          "priority": "normal"}]})
        self.assertEqual(len(plan["groups"]), 2)
        self.assertEqual(plan["questions"], ["Which years?"])

    def test_limits(self):
        many = {"groups": [{"title": f"G{i}", "tasks": [{"title": f"T{i}-{j}"} for j in range(9)]} for i in range(8)]}
        plan = ramble.clean_plan(many)
        self.assertEqual(len(plan["groups"]), ramble.MAX_GROUPS)
        self.assertTrue(all(len(g["tasks"]) == ramble.MAX_TASKS for g in plan["groups"]))

    def test_flat_task_list_becomes_one_group(self):
        plan = ramble.clean_plan({"tasks": [{"title": "A"}, {"title": "B"}]})
        self.assertEqual([g["title"] for g in plan["groups"]], ["Tasks"])


class PlanDiffTests(unittest.TestCase):
    def test_diff_reports_added_changed_and_removed_entries_with_plan_markers(self):
        old = ramble.clean_plan(PLAN)
        new = json.loads(json.dumps(old))
        del new["groups"][0]["tasks"][1]
        new["groups"][1]["tasks"][0]["minutes"] = 35
        new["groups"][1]["tasks"].append({"title": "Draft abstract", "minutes": 20, "priority": "low"})

        diff = ramble.diff_plans(old, new)

        self.assertEqual({key: len(value) for key, value in diff.items()},
                         {"added": 1, "changed": 1, "removed": 1})
        self.assertIsNone(diff["added"][0]["old"])
        self.assertEqual(diff["added"][0]["new"]["task"]["title"], "Draft abstract")
        self.assertEqual(diff["added"][0]["new"]["group"], "Writing")
        self.assertEqual(diff["added"][0]["new"]["group_index"], 1)
        self.assertEqual(diff["added"][0]["new"]["task_index"], 1)
        self.assertEqual(diff["removed"][0]["old"]["task"]["title"], "Make mosaic panel")
        self.assertIsNone(diff["removed"][0]["new"])
        self.assertEqual(diff["changed"][0]["old"]["task"]["minutes"], 50)
        self.assertEqual(diff["changed"][0]["new"]["task"]["minutes"], 35)
        self.assertEqual(diff["changed"][0]["fields"], ["minutes"])

    def test_diff_changed_includes_title_minutes_priority_and_group(self):
        old = {"groups": [{"title": "Figures", "tasks": [
            {"title": "Plot edge", "minutes": 30, "priority": "high"},
        ]}]}
        new = {"groups": [{"title": "Visuals", "tasks": [
            {"title": "Plot seasonal edge", "minutes": 45, "priority": "low"},
        ]}]}

        diff = ramble.diff_plans(old, new)

        self.assertEqual(diff["added"], [])
        self.assertEqual(diff["removed"], [])
        self.assertEqual(len(diff["changed"]), 1)
        self.assertEqual(diff["changed"][0]["fields"], ["title", "minutes", "priority", "group"])
        self.assertEqual(diff["changed"][0]["old"]["task"]["title"], "Plot edge")
        self.assertEqual(diff["changed"][0]["new"]["task"]["title"], "Plot seasonal edge")


class ApplyPlanTests(unittest.TestCase):
    def data(self):
        return fg.migrate({"tasks": [], "projects": []})

    def test_new_project(self):
        d = self.data()
        res = ramble.apply_plan(d, PLAN, "So the cap paper… figures first.", today=date(2026, 12, 4))
        p = res["project"]
        self.assertTrue(res["new_project"])
        self.assertEqual((res["added"], res["skipped"]), (3, 0))
        self.assertEqual(p["title"], "MARCI cap paper")
        self.assertEqual(p["description"], PLAN["description"])
        self.assertEqual([g["title"] for g in p["groups"]], ["Figures", "Writing"])
        self.assertEqual(p["notes"], "So the cap paper… figures first.")
        self.assertEqual(p["open_questions"], PLAN["questions"])
        t = d["tasks"][0]
        self.assertEqual((t["title"], t["minutes"], t["priority"]), ("Plot cap edge vs Ls", 30, "high"))
        self.assertEqual(t["project_id"], p["id"])
        self.assertEqual(t["group_id"], p["groups"][0]["id"])

    def test_answers_are_added_to_notes_and_only_unanswered_questions_stay_open(self):
        d = self.data()
        plan = dict(PLAN, questions=["Which Mars years should the figures cover?", "Who is the co-author?"])
        res = ramble.apply_plan(
            d, plan, "Original transcript", today=date(2026, 12, 4),
            answers=["MY 32 and 33", ""],
        )
        p = res["project"]
        self.assertEqual(
            p["notes"],
            "Original transcript\n\nQ: Which Mars years should the figures cover?\nA: MY 32 and 33",
        )
        self.assertNotIn("Q: Who is the co-author?", p["notes"])
        self.assertEqual(p["open_questions"], ["Who is the co-author?"])

    def test_apply_plan_accepts_numbered_answer_mapping(self):
        d = self.data()
        plan = dict(PLAN, questions=["First question?", "Second question?"])
        res = ramble.apply_plan(d, plan, "Transcript", answers={2: "Second answer"})
        p = res["project"]
        self.assertEqual(p["notes"], "Transcript\n\nQ: Second question?\nA: Second answer")
        self.assertEqual(p["open_questions"], ["First question?"])

    def test_tasks_have_the_new_task_shape(self):
        import main_window
        d = self.data()
        ramble.apply_plan(d, PLAN, "")
        extra = {"priority", "group_id"}
        self.assertEqual(set(d["tasks"][0]) - extra, set(main_window.new_task("x", 25)))

    def test_existing_project_reuses_groups_skips_duplicates_and_appends_notes(self):
        d = self.data()
        p = {"id": "p1", "title": "Cap paper", "description": "Old goal", "groups": [], "notes": "Earlier notes"}
        d["projects"].append(p)
        figs = fg.add_group(p, "figures")
        d["tasks"].append({"id": "t0", "title": "plot cap edge vs ls", "done": False, "project_id": "p1",
                           "group_id": figs["id"]})
        res = ramble.apply_plan(d, PLAN, "More thoughts.", target_project_id="p1", today=date(2026, 12, 4))
        self.assertFalse(res["new_project"])
        self.assertIs(res["project"], p)
        self.assertEqual((res["added"], res["skipped"]), (2, 1))
        self.assertEqual([g["title"] for g in p["groups"]], ["figures", "Writing"])  # reused by title
        self.assertEqual(p["title"], "Cap paper")  # the plan's title doesn't rename it
        self.assertEqual(p["description"], "Old goal")
        self.assertEqual(p["notes"], "Earlier notes\n\n— Ramble, 2026-12-04 —\nMore thoughts.")
        mosaic = next(t for t in d["tasks"] if t["title"] == "Make mosaic panel")
        self.assertEqual(mosaic["group_id"], figs["id"])
        # a second ramble adds questions without repeating them
        ramble.apply_plan(d, dict(PLAN, questions=PLAN["questions"] + ["Who is the co-author?"]), "", "p1")
        self.assertEqual(p["open_questions"], PLAN["questions"] + ["Who is the co-author?"])
        self.assertEqual(len(d["projects"]), 1)

    def test_missing_target_project(self):
        with self.assertRaises(KeyError):
            ramble.apply_plan(self.data(), PLAN, "", target_project_id="gone")

    def test_only_ticked_tasks(self):
        d = self.data()
        ramble.apply_plan(d, ramble.ticked_plan(ramble.clean_plan(PLAN), [(0, 1), (1, 0)]), "")
        self.assertEqual([t["title"] for t in d["tasks"]], ["Make mosaic panel", "Draft introduction"])

    def test_sync_keeps_notes_and_open_questions(self):
        d = self.data()
        ramble.apply_plan(d, PLAN, "Transcript")
        with tempfile.TemporaryDirectory() as folder:
            sync_store.stamp_changes(d, {})
            sync_store.sync(d, folder)
            other = fg.migrate({"tasks": [], "projects": []})
            sync_store.sync(other, folder)
        p = other["projects"][0]
        self.assertEqual(p["notes"], "Transcript")
        self.assertEqual(p["open_questions"], PLAN["questions"])


class DraftTests(unittest.TestCase):
    def test_old_data_has_no_draft(self):
        self.assertEqual(ramble.load_draft({}), {"text": "", "project_id": ""})
        self.assertEqual(ramble.load_draft({"ramble_draft": "junk"}), {"text": "", "project_id": ""})

    def test_save_load_clear(self):
        d = {}
        ramble.save_draft(d, "half a thought", "p1")
        self.assertEqual(ramble.load_draft(json.loads(json.dumps(d))), {"text": "half a thought", "project_id": "p1"})
        ramble.clear_draft(d)
        self.assertNotIn("ramble_draft", d)


class TranscribeTests(unittest.TestCase):
    def test_no_faster_whisper_gives_a_clear_message(self):
        with patch.object(ramble, "whisper_available", lambda: False):
            with self.assertRaises(RuntimeError) as cm:
                ramble.transcribe(b"\0\0" * 16000)
        self.assertIn("pip install faster-whisper", str(cm.exception))

    def test_decode_file_gives_16k_mono(self):
        if not ramble.whisper_available():
            self.skipTest("faster-whisper not installed")
        import io, math, struct, wave
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:  # 1 s stereo 44.1 kHz tone, like a browser or a file might send
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(44100)
            wf.writeframes(b"".join(struct.pack("<hh", v, v) for v in
                                    (int(8000 * math.sin(i / 10)) for i in range(44100))))
        buf.seek(0)
        a = ramble.decode_file(buf)
        self.assertAlmostEqual(len(a), 16000, delta=400)
        self.assertEqual(str(a.dtype), "float32")
        self.assertLess(abs(float(a.max()) - 8000 / 32768), 0.05)

    def test_silence_is_empty_text(self):
        if not ramble.whisper_available():
            self.skipTest("faster-whisper not installed")
        with patch.object(ramble, "get_model", side_effect=AssertionError("no model needed")):
            self.assertEqual(ramble.transcribe(b"\0\0" * 100), "")  # too short to bother the model


class RambleWindowTests(unittest.TestCase):
    """Draft persistence and the Hermes job, through the main window and the dialog."""

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import main_window as mw
        self.mw = mw
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.patches = [patch.object(mw, "CONFIG_DIR", d), patch.object(mw, "DATA_FILE", d / "app_data.json"),
                        patch.object(mw.ProductivityMainWindow, "load_calendar_range", lambda *a: None)]
        for p in self.patches:
            p.start()
        self.windows = []
        self.w = self.window()

    def window(self):
        w = self.mw.ProductivityMainWindow(auto_plan=False)
        w.jobs = []
        w.enqueue = lambda kind, prompt, ctx=None, w=w: w.jobs.append((kind, prompt, ctx))
        w.notify = lambda *a, **k: None
        self.windows.append(w)
        return w

    def tearDown(self):
        for w in self.windows:
            if w._ramble_dlg is not None:
                w._ramble_dlg.hide()
            w.wait_for_workers()
            dispose(w)
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def saved(self):
        return json.loads(self.mw.DATA_FILE.read_text(encoding="utf-8"))

    def test_draft_is_saved_while_typing_and_restored_after_restart(self):
        dlg = self.w.open_ramble()
        dlg.text.setPlainText("The cap paper, figures first")
        dlg._save_timer.timeout.emit()  # what the debounce timer does
        self.assertEqual(self.saved()["ramble_draft"]["text"], "The cap paper, figures first")
        w2 = self.window()
        self.assertEqual(w2.ramble_state["transcript"], "The cap paper, figures first")
        self.assertEqual(w2.open_ramble().text.toPlainText(), "The cap paper, figures first")

    def test_transcription_is_appended_and_saved(self):
        dlg = self.w.open_ramble()
        dlg.text.setPlainText("Typed part.")
        dlg._save_draft()
        self.w.ramble_append("Spoken part.")
        self.assertEqual(dlg.text.toPlainText(), "Typed part.\nSpoken part.")
        self.assertEqual(self.saved()["ramble_draft"]["text"], "Typed part.\nSpoken part.")

    def test_make_it_a_project_runs_through_the_queue(self):
        self.w.create_project("Thesis")
        dlg = self.w.open_ramble()
        dlg.text.setPlainText("Ramble about the cap paper")
        dlg.make_project()
        kind, prompt, ctx = self.w.jobs[-1]
        self.assertEqual(kind, "ramble")
        self.assertIn("Ramble about the cap paper", prompt)
        self.assertIn('"Thesis"', prompt)
        self.assertEqual(self.w.ramble_state["status"], "thinking")
        self.assertTrue(dlg.spinner.isVisibleTo(dlg))
        self.assertFalse(dlg.make_btn.isEnabled())

    def _preview(self, text="Original ramble"):
        dlg = self.w.open_ramble()
        dlg.text.setPlainText(text)
        dlg.make_project()
        self.w.on_job_done("ramble", PLAN, self.w.jobs[-1][2])
        return dlg

    def test_preview_exposes_follow_up_answers_update_and_undo(self):
        dlg = self._preview()
        self.assertEqual(len(dlg.answer_edits), 1)
        self.assertEqual(dlg.update_btn.text(), "Update tasks")
        self.assertFalse(dlg.update_btn.isEnabled())       # nothing answered yet
        dlg.answer_edits[0].setText("MY 32 and 33")
        self.assertTrue(dlg.update_btn.isEnabled())
        dlg.edits_edit.setText("Shorten the introduction")
        dlg.update_plan()
        kind, prompt, ctx = self.w.jobs[-1]
        self.assertEqual(kind, "ramble_update")
        self.assertIn("A: MY 32 and 33", prompt)
        self.assertIn("Shorten the introduction", prompt)
        self.assertEqual(ctx["answers"], {"Which Mars years should the figures cover?": "MY 32 and 33"})
        # thinking state: the preview stays, with what was typed, read-only
        self.assertEqual(self.w.ramble_state["status"], "updating")
        self.assertEqual(dlg.stack.currentIndex(), 1)
        self.assertEqual(dlg.answer_edits[0].text(), "MY 32 and 33")
        self.assertTrue(dlg.answer_edits[0].isReadOnly())
        self.assertIn("updating", dlg.preview_status.text())

        updated = json.loads(json.dumps(PLAN))
        updated["groups"][1]["tasks"][0]["minutes"] = 30
        self.w.on_job_done("ramble_update", json.dumps(updated), ctx)
        self.assertTrue(dlg.undo_update_btn.isEnabled())
        self.assertEqual(dlg.edits_edit.text(), "")
        self.assertEqual(dlg.preview_status.text(), "1 changed")
        marks = [it.text(3) for it in dlg._task_items()]
        self.assertIn("changed: minutes", marks)
        dlg.undo_update()
        self.assertEqual(self.w.ramble_state["plan"]["groups"][1]["tasks"][0]["minutes"], 50)
        self.assertEqual(dlg.answer_edits[0].text(), "MY 32 and 33")

    def test_unticked_and_renamed_tasks_survive_an_update(self):
        from PyQt6.QtCore import Qt
        dlg = self._preview()
        items = list(dlg._task_items())
        items[1].setCheckState(0, Qt.CheckState.Unchecked)       # drop "Make mosaic panel"
        items[0].setText(0, "Plot cap edge against Ls")           # rename
        dlg.edits_edit.setText("Add a caption task")
        dlg.update_plan()
        kind, prompt, ctx = self.w.jobs[-1]
        self.assertIn("never re-add): Make mosaic panel", prompt)
        self.assertIn('"Plot cap edge vs Ls" -> "Plot cap edge against Ls"', prompt)
        answer = json.loads(json.dumps(PLAN))                     # Hermes ignores both edits...
        answer["groups"][0]["tasks"].append({"title": "Write captions", "minutes": 30})
        self.w.on_job_done(kind, answer, ctx)
        titles = [t["title"] for g in self.w.ramble_state["plan"]["groups"] for t in g["tasks"]]
        self.assertNotIn("Make mosaic panel", titles)            # ...but unticked stays removed
        self.assertIn("Plot cap edge against Ls", titles)        # ...and the rename survives
        self.assertNotIn("Plot cap edge vs Ls", titles)
        self.assertIn("Write captions", titles)
        rows = {r["title"]: r["mark"] for r in self.w.ramble_state["rows"]}
        self.assertEqual(rows["Write captions"], "added")
        self.assertEqual(self.w.ramble_state["change_summary"], "1 added")
        # a second round still remembers the untick
        dlg.edits_edit.setText("Anything else?")
        dlg.update_plan()
        kind, prompt, ctx = self.w.jobs[-1]
        self.assertIn("never re-add): Make mosaic panel", prompt)
        self.w.on_job_done(kind, answer, ctx)
        titles = [t["title"] for g in self.w.ramble_state["plan"]["groups"] for t in g["tasks"]]
        self.assertNotIn("Make mosaic panel", titles)
        self.assertEqual(len(self.w.ramble_state["versions"]), 2)
        self.w.ramble_undo_update()
        self.w.ramble_undo_update()                               # any number of rounds back
        self.assertEqual(self.w.ramble_state["plan"], ramble.clean_plan(PLAN))
        self.assertFalse(self.w.ramble_undo_update())

    def test_removed_tasks_are_greyed_and_can_be_ticked_back(self):
        from PyQt6.QtCore import Qt
        dlg = self._preview()
        dlg.answer_edits[0].setText("Only MY 32")
        dlg.update_plan()
        kind, prompt, ctx = self.w.jobs[-1]
        answer = json.loads(json.dumps(PLAN))
        answer["groups"][0]["tasks"].pop(1)                      # Hermes removes the mosaic
        self.w.on_job_done(kind, answer, ctx)
        self.assertEqual(self.w.ramble_state["change_summary"], "1 removed")
        removed = [it for it in dlg._task_items() if it.text(3).startswith("removed")]
        self.assertEqual([it.text(0) for it in removed], ["Make mosaic panel"])
        self.assertEqual(removed[0].checkState(0), Qt.CheckState.Unchecked)
        removed[0].setCheckState(0, Qt.CheckState.Checked)
        titles = [t["title"] for g in dlg.edited_plan()["groups"] for t in g["tasks"]]
        self.assertIn("Make mosaic panel", titles)

    def test_answered_questions_disappear_and_go_into_the_notes(self):
        dlg = self._preview("Cap paper ramble")
        dlg.answer_edits[0].setText("MY 32 and 33")
        dlg.update_plan()
        kind, prompt, ctx = self.w.jobs[-1]
        answer = json.loads(json.dumps(PLAN))                     # Hermes asks it again + a new one
        answer["questions"] = ["Which Mars years should the figures cover?", "Who is the co-author?"]
        self.w.on_job_done(kind, answer, ctx)
        self.assertEqual(self.w.ramble_state["plan"]["questions"], ["Who is the co-author?"])
        self.assertEqual(len(dlg.answer_edits), 1)
        dlg.create()
        p = fg.find_project_by_title(self.w.data, PLAN["title"])
        self.assertIn("Cap paper ramble", p["notes"])
        self.assertIn("Q: Which Mars years should the figures cover?\nA: MY 32 and 33", p["notes"])
        self.assertEqual(p["open_questions"], ["Who is the co-author?"])

    def test_answers_survive_a_failed_update_and_a_restart(self):
        dlg = self._preview()
        dlg.answer_edits[0].setText("MY 32 and 33")
        dlg.edits_edit.setText("Merge the figure tasks")
        dlg.update_plan()
        self.w.on_job_failed("ramble_update", "Hermes timed out", self.w.jobs[-1][2])
        st = self.w.ramble_state
        self.assertEqual(st["status"], "ready")
        self.assertEqual(st["plan"], ramble.clean_plan(PLAN))
        self.assertEqual(st["answers"], {"Which Mars years should the figures cover?": "MY 32 and 33"})
        self.assertIn("timed out", dlg.preview_status.text())
        self.assertEqual(dlg.answer_edits[0].text(), "MY 32 and 33")
        self.assertEqual(dlg.edits_edit.text(), "Merge the figure tasks")
        w2 = self.window()                                         # restart
        self.assertEqual(w2.ramble_state["status"], "ready")
        self.assertEqual(w2.ramble_state["answers"], st["answers"])
        self.assertEqual(w2.ramble_state["refine_note"], "Merge the figure tasks")
        d2 = w2.open_ramble()
        self.assertEqual(d2.stack.currentIndex(), 1)
        self.assertEqual(d2.answer_edits[0].text(), "MY 32 and 33")

    def test_typed_answers_are_saved_before_update_and_kept_on_close(self):
        dlg = self._preview()
        dlg.answer_edits[0].setText("MY 34")
        dlg.close()
        self.assertEqual(self.saved()["ramble_draft"]["answers"],
                         {"Which Mars years should the figures cover?": "MY 34"})
        self.assertEqual(self.window().ramble_state["answers"],
                         {"Which Mars years should the figures cover?": "MY 34"})

    def test_failure_keeps_the_draft(self):
        dlg = self.w.open_ramble()
        dlg.text.setPlainText("Keep me")
        dlg.make_project()
        ramble.clear_draft(self.w.data)
        self.w.on_job_failed("ramble", "Hermes took too long to answer", self.w.jobs[-1][2])
        self.assertEqual(self.w.ramble_state["status"], "failed")
        self.assertEqual(self.saved()["ramble_draft"]["text"], "Keep me")
        self.assertIn("too long", dlg.note.text())

    def test_preview_create_saves_ticked_tasks_and_clears_draft(self):
        from PyQt6.QtCore import Qt
        dlg = self.w.open_ramble()
        dlg.text.setPlainText("Ramble text")
        dlg.make_project()
        self.w.on_job_done("ramble", PLAN, self.w.jobs[-1][2])
        self.assertEqual(dlg.stack.currentIndex(), 1)
        self.assertEqual(dlg.title_edit.text(), "MARCI cap paper")
        from PyQt6.QtWidgets import QLabel
        self.assertTrue(any("Which Mars years" in label.text()
                            for label in dlg.qframe.findChildren(QLabel)))
        self.assertEqual(len(dlg.answer_edits), 1)
        items = list(dlg._task_items())
        items[1].setCheckState(0, Qt.CheckState.Unchecked)  # drop "Make mosaic panel"
        items[0].setText(0, "Plot cap edge against Ls")
        dlg.tree.itemWidget(items[2], 1).setValue(40)
        dlg.title_edit.setText("Cap paper")
        dlg.create()
        p = fg.find_project_by_title(self.w.data, "Cap paper")
        self.assertIsNotNone(p)
        titles = {t["title"]: t for t in self.w.data["tasks"] if t["project_id"] == p["id"]}
        self.assertEqual(set(titles), {"Plot cap edge against Ls", "Draft introduction"})
        self.assertEqual(titles["Draft introduction"]["minutes"], 40)
        self.assertEqual(p["notes"], "Ramble text")
        self.assertNotIn("ramble_draft", self.saved())
        self.assertEqual(self.w.ramble_state["status"], "idle")
        self.assertEqual(dlg.text.toPlainText(), "")
        self.assertFalse(dlg.isVisible())

    def test_back_returns_to_the_text(self):
        dlg = self.w.open_ramble()
        dlg.text.setPlainText("x")
        dlg.make_project()
        self.w.on_job_done("ramble", PLAN, self.w.jobs[-1][2])
        dlg.back()
        self.assertEqual(dlg.stack.currentIndex(), 0)
        self.assertEqual(dlg.text.toPlainText(), "x")

    def test_result_reopens_a_closed_dialog_on_the_preview(self):
        dlg = self.w.open_ramble()
        dlg.text.setPlainText("Ramble")
        dlg.make_project()
        dlg.close()
        self.assertFalse(dlg.isVisible())
        self.w.on_job_done("ramble", PLAN, self.w.jobs[-1][2])
        self.assertTrue(self.w._ramble_dlg.isVisible())
        self.assertEqual(self.w._ramble_dlg.stack.currentIndex(), 1)

    def test_empty_answer_is_a_failure(self):
        self.w.ramble_plan("Something", "")
        self.w.on_job_done("ramble", {"groups": []}, self.w.jobs[-1][2])
        self.assertEqual(self.w.ramble_state["status"], "failed")

    def test_add_to_existing_project(self):
        p = self.w.create_project("Cap paper")
        dlg = self.w.open_ramble()
        dlg.set_target(p["id"])
        dlg.text.setPlainText("More on the cap paper")
        dlg.make_project()
        self.w.on_job_done("ramble", PLAN, self.w.jobs[-1][2])
        self.assertFalse(dlg.title_edit.isEnabled())
        dlg.create()
        self.assertEqual(len(self.w.data["projects"]), 1)
        self.assertEqual(len([t for t in self.w.data["tasks"] if t["project_id"] == p["id"]]), 3)

    def test_iterative_update_uses_answers_and_edits_then_supports_undo(self):
        from copy import deepcopy
        dlg = self._preview()
        edits = deepcopy(PLAN)
        edits["title"] = "Edited cap paper"
        edits["groups"][0]["tasks"][0]["minutes"] = 45

        self.w.ramble_update(["MY 32 and 33"], "Also check the captions", edits)   # list + plan dict still work
        kind, prompt, ctx = self.w.jobs[-1]
        self.assertEqual(kind, "ramble_update")
        self.assertIn("MY 32 and 33", prompt)
        self.assertIn("Also check the captions", prompt)
        self.assertIn("Edited cap paper", prompt)
        self.assertEqual(self.w.ramble_state["status"], "updating")
        self.assertEqual(self.saved()["ramble_draft"]["answers"],
                         {"Which Mars years should the figures cover?": "MY 32 and 33"})

        answer = deepcopy(edits)
        answer["groups"][0]["tasks"][0]["minutes"] = 50
        answer["questions"] = ["Who reviews the captions?"]
        self.w.on_job_done(kind, answer, ctx)
        self.assertEqual(self.w.ramble_state["status"], "ready")
        self.assertEqual(self.w.ramble_state["plan"]["title"], "Edited cap paper")
        self.assertEqual(self.w.ramble_state["change_summary"], "1 changed")
        self.assertEqual(len(self.w.ramble_state["versions"]), 1)
        self.assertIn("Also check the captions", self.w.ramble_state["transcript"])
        self.assertEqual(dlg.stack.currentIndex(), 1)

        self.w.ramble_undo_update()
        self.assertEqual(self.w.ramble_state["plan"]["title"], PLAN["title"])
        self.assertEqual(self.w.ramble_state["plan"]["groups"][0]["tasks"][0]["minutes"], 30)
        self.assertEqual(self.w.ramble_state["rows"][0]["minutes"], 45)   # the edit made before Update
        self.assertEqual(self.w.ramble_state["versions"], [])
        self.assertEqual(self.w.ramble_state["change_summary"], "")
        self.assertNotIn("Also check the captions", self.w.ramble_state["transcript"])

    def test_failed_update_leaves_current_plan_and_answers_untouched(self):
        dlg = self._preview()
        self.w.ramble_update(["An answer"], "", PLAN)
        ctx = self.w.jobs[-1][2]
        self.w.on_job_failed("ramble_update", "Hermes timed out", ctx)
        self.assertEqual(self.w.ramble_state["status"], "ready")
        self.assertEqual(self.w.ramble_state["plan"], ramble.clean_plan(PLAN))
        self.assertEqual(self.w.ramble_state["answers"],
                         {"Which Mars years should the figures cover?": "An answer"})
        self.assertEqual(self.w.ramble_state["versions"], [])
        self.assertIn("timed out", self.w.ramble_state["update_error"])
        self.assertIn("timed out", dlg.preview_status.text())

    def test_update_needs_an_answer_or_a_note(self):
        self._preview()
        with self.assertRaises(ValueError):
            self.w.ramble_update({}, "  ", self.w.ramble_state["rows"])

    def test_without_faster_whisper_typing_still_works(self):
        with patch.object(ramble, "whisper_available", lambda: False):
            from ramble_dialog import RambleDialog
            dlg = RambleDialog(self.w)
            self.assertFalse(dlg.rec_btn.isEnabled())
            self.assertIn("pip install faster-whisper", dlg.note.text())
            dlg.text.setPlainText("typed")
            dlg.make_project()
            dlg.close()
        self.assertEqual(self.w.jobs[-1][0], "ramble")

    def test_entry_points(self):
        self.assertEqual(self.w.projects_page.ramble_button.text(), "Ramble…")
        from PyQt6.QtGui import QShortcut
        self.assertIn("Ctrl+R", [s.key().toString() for s in self.w.findChildren(QShortcut)])
        if getattr(self.w, "tray", None) is not None:  # the tray is set up when the app runs, not in tests
            self.assertIn("Ramble → project…", [a.text() for a in self.w._tray_menu.actions()])


if __name__ == "__main__":
    unittest.main()
