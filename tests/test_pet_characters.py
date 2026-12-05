import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication

import main_window
import pet_characters as pc
import pet_widget as pw
import web_server
from tests.qt_cleanup import dispose

STATES = list(pw.DEFAULT_MESSAGES)


class PetPainterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_unknown_character_falls_back_to_the_orb(self):
        self.assertEqual(pc.normalize("rover"), "rover")
        self.assertEqual(pc.normalize("Dust"), "dust")
        for bad in ("", None, "dragon", 7):
            self.assertEqual(pc.normalize(bad), "orb")
        pet = pw.PetWidget(character="dragon")
        self.assertEqual(pet.character, "orb")
        self.assertEqual(pet.set_character("nonsense"), "orb")
        dispose(pet)

    def test_every_character_paints_every_state_at_any_size(self):
        for key in pc.CHARACTER_KEYS:
            pet = pw.PetWidget(character=key)
            pet.show()
            for w, h in ((60, 60), (200, 210), (280, 280), (700, 420)):
                pet.resize(w, h)
                for state in STATES:
                    pet.set_state(state)
                    pet.set_progress(0.5 if state in ("focus", "break") else None)
                    for _ in range(3):
                        pet._advance_frame()
                    img = pet.grab().toImage()
                    self.assertFalse(img.isNull(), (key, state, w, h))
                    self.assertTrue(pet._body.width() > 0 and pet._body.height() > 0, (key, state))
            dispose(pet)

    def test_set_context_handles_zero_and_huge_values(self):
        for key in pc.CHARACTER_KEYS:
            pet = pw.PetWidget(character=key)
            pet.resize(280, 280)
            pet.show()
            for values in ({"sessions": 0, "tasks_done": 0, "open_tasks": 0, "focus_minutes": 0, "overloaded": False},
                           {"sessions": 10 ** 6, "tasks_done": 10 ** 6, "open_tasks": 10 ** 6,
                            "focus_minutes": 1e9, "overloaded": True},
                           {"sessions": -5, "tasks_done": -1, "open_tasks": -3, "focus_minutes": -2}):
                pet.set_context(**values, nudge=True, group_done=True)
                self.assertGreaterEqual(pet.context["sessions"], 0)
                for state in ("focus", "break", "sleepy", "idle"):
                    pet.set_state(state)
                    pet._advance_frame()
                    pet.grab()
            dispose(pet)

    def test_thumbnails_and_table_are_shareable(self):
        for key in pc.CHARACTER_KEYS:
            for dark in (False, True):
                self.assertFalse(pw.render_character(key, 24, dark=dark).isNull())
        json.dumps(pc.PET_SPECS)  # the web page gets this very table
        for key in pc.PAINTERS:
            self.assertEqual(len(pc.PET_SPECS[key]["accent"]), 3)

    def test_pets_keep_state_meaning_and_the_orb_keeps_its_colour(self):
        pet = pw.PetWidget(pet_id="Mint", character="frost")
        pet.happiness = 1.0  # a slow day greys every colour a little; compare the pure ones
        self.assertEqual([c.name() for c in pet._colors_for("idle")][1].upper(), pc.PET_SPECS["frost"]["accent"][1])
        self.assertEqual([c.name().upper() for c in pet._colors_for("focus")], list(pw.STATE_COLORS["focus"]))
        pet.set_character("orb")
        self.assertEqual([c.name().upper() for c in pet._colors_for("idle")], list(pw.PET_COLORS["Mint"]))
        dispose(pet)

    def test_rover_drives_a_step_per_finished_task_and_stays_inside(self):
        pet = pw.PetWidget(character="rover")
        pet.resize(280, 280)
        pet.show()
        xs = []
        for done in range(0, 30):
            pet.set_context(tasks_done=done)
            for _ in range(60):
                pet._advance_frame()
                pet._dt = 0.2  # fast-forward the drive
                pet.grab()
            xs.append(pet._mem.get("rover_x", 0.0))
            self.assertLessEqual(abs(pet._mem.get("rover_x", 0.0)), 140, done)
        self.assertGreater(xs[1], xs[0])  # one finished task: one step to the right
        dispose(pet)


class PetPersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        cfg = Path(self.tmp.name)
        for p in (patch.object(main_window, "CONFIG_DIR", cfg), patch.object(main_window, "DATA_FILE", cfg / "app_data.json"),
                  patch.object(main_window.ProductivityMainWindow, "load_calendar_range", lambda *a: None)):
            p.start()
            self.addCleanup(p.stop)
        self.cfg = cfg
        self.w = None

    def tearDown(self):
        if self.w is not None:
            self.w.pomo_timer.stop()
            self.w.wait_for_workers()
            dispose(self.w)
        self.tmp.cleanup()

    def open(self):
        if self.w is not None:
            self.w.pomo_timer.stop()
            self.w.wait_for_workers()
            dispose(self.w)
        self.w = main_window.ProductivityMainWindow(auto_plan=False)
        return self.w

    def test_old_data_without_the_key_loads_the_orb_and_a_choice_survives_restart(self):
        w = self.open()
        self.assertEqual(w.pet.character, "orb")
        self.assertNotIn("pet_character", json.loads((self.cfg / "app_data.json").read_text(encoding="utf-8")))
        w.set_pet_character("moth")
        self.assertEqual(w.data["pet_character"], "moth")
        with self.assertRaises(ValueError):
            w.set_pet_character("dragon")
        w = self.open()
        self.assertEqual(w.pet.character, "moth")
        w.data["pet_character"] = "dragon"  # hand-edited file: falls back to the orb
        w.save_data()
        w = self.open()
        self.assertEqual(w.pet.character, "orb")

    def test_web_action_snapshot_and_context(self):
        w = self.open()
        web_server.do_action(w, {"type": "pet_character", "character": "sky"})
        self.assertEqual((w.pet.character, w.data["pet_character"]), ("sky", "sky"))
        with self.assertRaises(ValueError):
            web_server.do_action(w, {"type": "pet_character", "character": "<script>"})
        self.assertEqual(w.pet.character, "sky")
        w.data["tasks"] += [main_window.new_task("One", 10), main_window.new_task("Two", 10)]
        w.render_tasks()
        st = web_server.snapshot(w)
        json.dumps(st)
        self.assertEqual(st["pet"]["character"], "sky")
        self.assertEqual(st["pet"]["specs"], pc.PET_SPECS)
        self.assertEqual(st["pet"]["context"]["open_tasks"], 2)
        self.assertIn(["sky", "Night sky"], st["pet"]["characters"])
        w.show_nudge("Back to it")
        self.assertLess(web_server.snapshot(w)["pet"]["context"]["nudge_age"], 2)
        self.assertEqual(w.pet.context["focus_minutes"], 0)
