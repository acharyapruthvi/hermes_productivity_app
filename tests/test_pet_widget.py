import unittest

from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from pet_widget import PetWidget


class PetWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_focus_and_break_change_pet_state_and_message(self):
        pet = PetWidget()

        pet.set_state("focus")
        self.assertEqual(pet.state, "focus")
        self.assertIn("focus", pet.message.lower())

        pet.set_state("break")
        self.assertEqual(pet.state, "break")
        self.assertIn("break", pet.message.lower())

    def test_visible_pet_animates_and_hidden_pet_stops(self):
        pet = PetWidget()
        pet.show()
        QTest.qWait(180)
        self.assertTrue(pet.animation_timer.isActive())
        first_phase = pet.phase
        QTest.qWait(180)
        self.assertNotEqual(pet.phase, first_phase)
        pet.hide()
        self.assertFalse(pet.animation_timer.isActive())

    def test_media_state_is_valid(self):
        pet = PetWidget()
        pet.set_state("media")
        self.assertEqual(pet.state, "media")
        self.assertIn("music", pet.message.lower())

    def test_progress_ring_and_colours_ease(self):
        pet = PetWidget(pet_id="Mint")
        self.assertEqual(pet.color_name, "Mint")
        pet.set_progress(1.7)
        self.assertEqual(pet.progress, 1.0)
        pet.set_progress(None)
        self.assertIsNone(pet.progress)
        pet.set_state("focus")
        before = pet._cols[1].name()
        pet.show()
        QTest.qWait(400)
        self.assertNotEqual(pet._cols[1].name(), before)  # drifting toward the focus colours
        pet.hide()

    def test_icon_renders(self):
        from pet_widget import render_icon_png
        png = render_icon_png(64)
        self.assertTrue(png.startswith(b"\x89PNG"))

    def test_set_pet_does_not_crash_with_bad_id(self):
        pet = PetWidget()
        pet.set_pet("nonexistent-pet-id")
        # Should gracefully fall back, not crash

    def test_dozing_keeps_the_resting_colour_dimmed(self):
        from pet_widget import PET_COLORS, STATE_COLORS
        pet = PetWidget(pet_id="Mint")
        pet.happiness = 1.0
        self.assertEqual([c.name() for c in pet._colors_for("idle")],
                         [c.lower() for c in PET_COLORS["Mint"]])
        sleepy = [c.name() for c in pet._colors_for("sleepy")]
        self.assertNotEqual(sleepy, [c.lower() for c in STATE_COLORS["sleepy"]])
        self.assertNotEqual(sleepy, [c.lower() for c in PET_COLORS["Mint"]])
        self.assertEqual([c.name() for c in pet._colors_for("focus")],
                         [c.lower() for c in STATE_COLORS["focus"]])

    def test_picking_a_colour_and_wake_end_the_automatic_doze(self):
        pet = PetWidget()
        pet.set_state("sleepy")
        pet._base_message = None            # the automatic doze
        pet.wake()
        self.assertEqual(pet.state, "idle")
        pet.set_state("sleepy", "Resting. Click to wake.")   # a manual rest stays...
        pet.wake()
        self.assertEqual(pet.state, "sleepy")
        pet.set_pet("Ocean")                                  # ...until a colour is picked
        self.assertEqual((pet.state, pet.color_name), ("idle", "Ocean"))


if __name__ == "__main__":
    unittest.main()
