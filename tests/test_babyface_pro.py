import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openface_mixer import babyface_pro, config, control_room, hardware, model
from tests.test_controls import WindowCase
from openface_mixer.devices import DEVICES


class BabyfaceProTest(unittest.TestCase):
    def test_detection(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(hardware, "ASOUND_CARDS", Path(tmp) / "cards"):
            card = Path(tmp) / "card2"
            card.mkdir()
            (card / "usbid").write_text("0424:3fb7\n")
            self.assertFalse(DEVICES["babyfacepro"].present())
            (card / "usbid").write_text("2a39:3fb0\n")
            self.assertTrue(DEVICES["babyfacepro"].present())
            (card / "usbid").unlink()
            (Path(tmp) / "cards").write_text(" 2 [BabyfacePro    ]: BabyfacePro - Babyface Pro\n")
            self.assertTrue(DEVICES["babyfacepro"].present())

    def test_channels(self):
        dev = DEVICES["babyfacepro"]
        for mode in (1, 2, 4):
            self.assertEqual(dev.phones_pair(mode), 1)
            for kind in ("in", "play", "out"):
                self.assertEqual(dev.pcm_channels(kind, mode), list(range(4 + 8 // mode)))
                self.assertEqual(dev.pair_label(kind, 2, mode), "AN 3/4" if kind == "in" else "PH 3/4")
                self.assertEqual(dev.pair_label(kind, 4, mode), "ADAT 1/2")

    def test_pro_defaults(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(config, "CONFIG_DIR", Path(tmp)):
            self.assertEqual(DEVICES["babyfacepro"].meter_rms, ("in", "play", "out"))
            state, _ = config.load_state(DEVICES["babyfacepro"])
            self.assertEqual([o["gain"] for o in state["out"][:3]], [None, None, None])
            self.assertEqual(state["stereo"]["in"][:6], [False, False] + [True] * 4)

    def test_output_wheel(self):
        st = model.default_state(1)
        cr = control_room.control_room(st)
        turn = babyface_pro.follow_panel
        self.assertTrue(turn(st, [(0, 0, 143), (1, 0, 177), (2, 0, 1)]))
        self.assertEqual([o["gain"] for o in st["out"][:3]], [-19, -2, -90])
        st["out"][1]["mute"] = True
        self.assertFalse(turn(st, [(1, 0, 181)]))
        self.assertEqual(st["out"][1], {"gain": -2, "mute": True})
        cr.update(main_b=2, speaker_b=True, dim=True, dim_db=-20)
        self.assertTrue(turn(st, [(2, 0, 101), (0, 0, 193)]))
        self.assertEqual(st["out"][0]["gain"], -20)
        self.assertEqual(st["out"][2]["gain"], -90)
        self.assertTrue(turn(st, [(2, 0, 0)]))
        self.assertIsNone(st["out"][0]["gain"])

    def test_mix_wheel(self):
        st = config.fresh_state(model.default_state(1), DEVICES["babyfacepro"])
        st["selected"] = 0
        self.assertTrue(babyface_pro.follow_panel(st, [(1, 1, 5793), (2, 5, 4096)]))
        self.assertEqual(st["selected"], 0)
        self.assertEqual(st["sends"]["in"][0][1], [0, 0])
        self.assertIsNone(st["sends"]["in"][0][0][0])
        for c in (4, 5):
            self.assertEqual(st["sends"]["in"][c][2], [-6.02, 0])
        self.assertTrue(babyface_pro.follow_panel(st, [(1, 1, 0)]))
        self.assertIsNone(st["sends"]["in"][0][1][0])


class BabyfaceWindowTest(WindowCase):
    device = "babyfacepro"

    def test_panel_updates_mixer_and_control_room(self):
        w = self.w
        changes = {0: 0x1008d, 6: 0x200b1, 1: 0x30000 + 5793}
        with patch.object(w.engine, "panel_changes", return_value=changes), \
                patch.object(w.engine, "write_matrix") as write:
            w.follow_panel()
            self.assertEqual(write.call_args.kwargs["panel"], changes)
        self.assertAlmostEqual(w.strips["out:0"].fader.db(), -20)
        self.assertAlmostEqual(w.strips["out:1"].fader.db(), -2)
        self.assertEqual(w.st["selected"], 1)
        self.assertEqual(w.strips["in:0"].fader.db(), float("-inf"))
        w.select_out(0, by_pair=True)
        self.assertAlmostEqual(w.strips["in:0"].fader.db(), 0)
        phones = next(s for s in w.control_strips if s.output_pair == 1)
        self.assertAlmostEqual(phones.fader.db(), -2)
        self.assertTrue(w._save_timer.isActive())
