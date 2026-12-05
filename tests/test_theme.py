import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest

import theme
from tests.qt_cleanup import dispose


class ThemeContrastTests(unittest.TestCase):
    def tearDown(self):
        theme.configure("classic", "system", "")

    def test_every_theme_is_readable_in_light_and_dark(self):
        for key in theme.THEMES:
            for dark in (False, True):
                with self.subTest(theme=key, dark=dark):
                    c = theme.palette(key, dark)
                    self.assertGreaterEqual(theme.contrast("#FFFFFF", c["accent"]), 3.0, "white text on accent")
                    self.assertGreaterEqual(theme.contrast(c["accent"], c["card"]), 3.0, "accent on card")
                    self.assertGreaterEqual(theme.contrast(c["text"], c["window"]), 7.0, "text on window")

    def test_custom_accents_end_up_readable(self):
        for accent in ("#FFFF00", "#00FFFF", "#FFFFFF", "#0000FF", "#000000"):
            for key in ("classic", "forest", "graphite"):
                for dark in (False, True):
                    with self.subTest(accent=accent, theme=key, dark=dark):
                        c = theme.palette(key, dark, accent)
                        self.assertGreaterEqual(theme.contrast("#FFFFFF", c["accent"]), 3.0)
                        self.assertGreaterEqual(theme.contrast(c["accent"], c["card"]), 3.0)

    def test_custom_accent_is_kept_when_already_readable(self):
        self.assertEqual(theme.palette("classic", False, "#2255aa")["accent"], "#2255AA")

    def test_invalid_custom_accent_is_ignored(self):
        self.assertEqual(theme.palette("classic", False, "blue")["accent"], theme.LIGHT["accent"])

    def test_unknown_theme_falls_back_to_classic(self):
        self.assertEqual(theme.palette("nope", False), theme.palette("classic", False))
        self.assertEqual(theme.palette("nope", True), theme.palette("classic", True))
        theme.configure("nope")
        self.assertEqual(theme.THEME, "classic")

    def test_classic_matches_the_original_palette(self):
        self.assertEqual(theme.palette("classic", False), theme.LIGHT)
        self.assertEqual(theme.palette("classic", True), theme.DARK)

    def test_each_theme_has_an_orb_colour(self):
        from pet_widget import PET_COLORS
        for key, spec in theme.THEMES.items():
            self.assertIn(spec["orb"], PET_COLORS, key)

    def test_web_vars_have_both_modes(self):
        theme.configure("forest", "dark", "")
        v = theme.web_vars()
        self.assertEqual((v["theme"], v["appearance"], v["accent"]), ("forest", "dark", ""))
        for mode in ("light", "dark"):
            for name in ("--window", "--card", "--text", "--accent", "--accentSoft", "--fill", "--sep", "--glass"):
                self.assertIn(name, v[mode], (mode, name))
        self.assertEqual(v["light"]["--accent"], theme.palette("forest", False)["accent"])
        self.assertEqual(v["dark"]["--accent"], theme.palette("forest", True)["accent"])
        self.assertEqual(set(v["light"]), set(v["dark"]))

    def test_fixed_mode_wins_over_the_system(self):
        theme.configure("classic", "dark")
        self.assertTrue(theme.wants_dark())
        theme.configure(appearance="light")
        self.assertFalse(theme.wants_dark())
        theme.configure(appearance="bogus")  # ignored
        self.assertEqual(theme.APPEARANCE, "light")


class ThemeWindowTests(unittest.TestCase):
    """The sidebar Theme menu: saved in app_data.json and applied at startup."""

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import main_window as mw
        self.mw = mw
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.patches = [patch.object(mw, "CONFIG_DIR", d), patch.object(mw, "DATA_FILE", d / "app_data.json"),
                        patch.object(mw.ProductivityMainWindow, "load_calendar_range", lambda *a: None)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for w in getattr(self, "windows", []):
            w.wait_for_workers()
            dispose(w)
        for p in self.patches:
            p.stop()
        theme.configure("classic", "system", "")
        theme.apply(self.app)
        self.tmp.cleanup()

    def window(self):
        w = self.mw.ProductivityMainWindow(auto_plan=False)
        self.windows = getattr(self, "windows", []) + [w]
        return w

    def test_old_data_files_get_default_appearance(self):
        w = self.window()
        self.assertEqual(w.appearance(), {"theme": "classic", "mode": "system", "accent": ""})

    def test_theme_mode_and_accent_are_saved_and_restored(self):
        import json
        w = self.window()
        w.set_theme("lavender")
        self.assertEqual(w.pet.color_name, "Lavender")
        self.assertEqual(theme.C["accent"], theme.palette("lavender", theme.IS_DARK)["accent"])
        w.set_appearance_mode("dark")
        self.assertTrue(theme.IS_DARK)
        w.appearance()["accent"] = "#FFFF00"
        w.apply_appearance()
        self.assertGreaterEqual(theme.contrast("#FFFFFF", theme.C["accent"]), 3.0)
        saved = json.loads(self.mw.DATA_FILE.read_text(encoding="utf-8"))["appearance"]
        self.assertEqual(saved, {"theme": "lavender", "mode": "dark", "accent": "#FFFF00"})
        self.assertIn("Lavender", w.look_btn.text())
        theme.configure("classic", "light", "")  # as if the app restarted
        w2 = self.window()
        self.assertEqual((theme.THEME, theme.APPEARANCE, theme.CUSTOM_ACCENT), ("lavender", "dark", "#FFFF00"))
        self.assertTrue(theme.IS_DARK)
        self.assertEqual(w2.pet.color_name, "Lavender")

    def test_state_colours_of_the_orb_do_not_change(self):
        import pet_widget
        before = dict(pet_widget.STATE_COLORS)
        self.window().set_theme("mars")
        self.assertEqual(pet_widget.STATE_COLORS, before)

    def test_menu_lists_themes_custom_accent_and_modes(self):
        w = self.window()
        w.build_look_menu()
        texts = [a.text() for a in w.look_menu.actions() if not a.isSeparator()]
        for spec in theme.THEMES.values():
            self.assertIn(spec["label"], texts)
        for t in ("Custom accent colour…", "Match system", "Always light", "Always dark"):
            self.assertIn(t, texts)
        self.assertNotIn("Remove custom accent", texts)
        w.appearance()["accent"] = "#336699"
        w.build_look_menu()
        self.assertIn("Remove custom accent", [a.text() for a in w.look_menu.actions()])


if __name__ == "__main__":
    unittest.main()
