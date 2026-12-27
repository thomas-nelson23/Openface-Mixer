"""What a test on a real Fireface UCX II showed (issue #90): the registers and gains it needs,
and new mixes that start with the outputs off."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import test_mix_window as mix
from openface_mixer import config, fx, model as m, ucx2
from openface_mixer.devices import DEVICES

DEV = DEVICES["ucx2"]


def state(dev=DEV):
    return config.ready_state(m.default_state(dev.phones_pair(1)), dev)


def regs(words):
    return {w >> 16 & 0x7FFF: w & 0xFFFF for w in words}


class RegisterTest(unittest.TestCase):
    def test_stereo_flags_follow_the_link_before_the_settings(self):
        st = state()
        st["stereo"]["in"][1] = True            # AN 3/4 linked in the mixer
        words = ucx2.usb_commands(st["hw"], st)
        self.assertEqual([w & 0x7FFFFFFF for w in words[:ucx2.N_IN]],
                         [(c << 6 | 2) << 16 | (c in (2, 3)) for c in range(ucx2.N_IN)])
        # the outputs are always pairs: their own flags, on, come next
        self.assertEqual([w & 0x7FFFFFFF for w in words[ucx2.N_IN:ucx2.N_IN + ucx2.N_OUT]],
                         [(c << 6 | 4) << 16 | 1 for c in range(20, 40)])
        self.assertNotIn(0, words)
        self.assertLessEqual(len(words), config.N_DEV_CMD)

    def test_a_linked_pair_sends_its_left_settings_to_both_channels(self):
        # with the flag on, the last write sets both channels (issue #90), so the right channel
        # must not send other values than the left
        st = state()
        i = st["hw"]["in"]
        i["gain"][:4] = [30.0, 10.0, 12.0, 3.0]
        i["p48"] = [True, False]
        i["hiz"] = [True, False]
        i["level"][:2] = [1, 0]
        i["autoset"][:4] = [True, False, False, True]
        for pair in (0, 1):
            st["stereo"]["in"][pair] = True
        r = regs(ucx2.usb_commands(st["hw"], st))
        for c in (0, 1):
            self.assertEqual(r[c << 6 | ucx2.IN_GAIN], 300)
            self.assertEqual(r[c << 6 | ucx2.IN_48V_LEVEL], 1)
            self.assertEqual(r[c << 6 | ucx2.IN_AUTOSET], 1)
        for c in (2, 3):
            self.assertEqual(r[c << 6 | ucx2.IN_GAIN], 120)
            self.assertEqual(r[c << 6 | ucx2.IN_HIZ], 1)
            self.assertEqual(r[c << 6 | ucx2.IN_48V_LEVEL], 1)
            self.assertEqual(r[c << 6 | ucx2.IN_AUTOSET], 0)
        st["stereo"]["in"][0] = False           # unlinked: each channel its own again
        r = regs(ucx2.usb_commands(st["hw"], st))
        self.assertEqual(r[1 << 6 | ucx2.IN_GAIN], 100)
        self.assertEqual(r[1 << 6 | ucx2.IN_48V_LEVEL], 0)
        self.assertEqual(r[1 << 6 | ucx2.IN_STEREO], 0)

    def test_room_eq_delay_is_in_hundredths(self):
        model = fx.MODELS["ucx2"]
        room = fx.default_room(model)
        for ms, raw in ((0.0, 0), (0.1, 10), (42.5, 4250)):
            words = fx._room_words(model, 0, dict(room, delay=ms))
            self.assertEqual(regs(words)[0x3400], raw)

    def test_expander_threshold_stops_where_the_unit_does(self):
        st = state()
        st["hw"]["fx"]["in"][0]["dyn_ethr"] = -99.9          # saved by an earlier version
        self.assertEqual(regs(ucx2.usb_commands(st["hw"], st))[0x1B + 6], -990 & 0xFFFF)
        DEV.upgrade_settings(st)
        self.assertEqual(st["hw"]["fx"]["in"][0]["dyn_ethr"], -99.0)

    def test_fx_send_gain_never_reaches_the_sign_bit(self):
        for hundredths in range(-700, -500):
            word = fx.mixer_gain(hundredths / 100, True)
            self.assertFalse(word & 0xC000 == 0x4000, hundredths)


class PhaseTest(unittest.TestCase):
    def gains(self, st):
        data = config.matrix_file_bytes(st, DEV)
        gains = memoryview(data)[4:4 + 4 * m.N_OUT * m.N_SRC].cast("B").cast("f")
        return lambda o, k: gains[o * m.N_SRC + k]

    def test_phase_is_inverted_in_the_mixer(self):
        st = state()
        st["sends"]["in"][2][0] = [0.0, -1.0]                # AN 3 to output 1
        st["sends"]["in"][2][1] = [0.0, -1.0]                # and to output 3
        st["hw"]["in"]["phase"][2] = True
        st["hw"]["out"]["phase"][2] = True
        gain = self.gains(st)
        self.assertEqual(gain(0, 2), -1.0)
        self.assertEqual(gain(0, m.N_IN), 1.0)               # playback isn't touched
        self.assertEqual(gain(2, 2), 1.0)                    # inverted twice
        self.assertEqual(gain(2, m.N_IN + 2), -1.0)          # everything into output 3
        r = regs(ucx2.usb_commands(st["hw"], st))
        self.assertEqual((r[2 << 6 | 7], r[22 << 6 | 8]), (0, 0))   # not once more in the unit


class FreshMixTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patch = mock.patch.object(config, "CONFIG_DIR", Path(tmp.name))
        patch.start()
        self.addCleanup(patch.stop)

    def test_an_update_rewrites_the_engine_files_from_the_saved_mix(self):
        # an engine started before the window after an update must not run on the old
        # version's matrix.bin (issue #90)
        st = state()
        st["stereo"]["in"][0] = True
        config.save_state(st, DEV)
        config.matrix_file(DEV).write_bytes(b"from the old version")
        config.sinks_file(DEV).unlink(missing_ok=True)
        self.assertEqual(config.refresh_engine_files([DEV, DEVICES["digiface"]]), [DEV])
        self.assertEqual(config.matrix_file(DEV).read_bytes(),
                         config.matrix_file_bytes(config.load_state(DEV)[0], DEV))
        self.assertTrue(config.sinks_file(DEV).exists())
        self.assertFalse(config.state_file(DEVICES["digiface"]).exists())   # none saved: none made

    def test_outputs_start_off_except_on_the_digiface(self):
        for key, dev in DEVICES.items():
            with self.subTest(device=key):
                st, problem = config.load_state(dev)
                quiet = key != "digiface"
                self.assertEqual(problem, "new" if quiet else None)
                self.assertEqual(set(m.compute_out_gains(st)), {0.0 if quiet else 1.0})
                config.save_state(st, dev)
                self.assertEqual(config.load_state(dev)[1], None)    # said once

    def test_a_damaged_mix_is_quiet_too(self):
        path = config.state_file(DEV)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{")
        st, problem = config.load_state(DEV)
        self.assertEqual(problem, "reset")
        self.assertEqual(set(m.compute_out_gains(st)), {0.0})


@unittest.skipUnless(mix.QApplication, "PySide6 is not installed")
class WindowTest(unittest.TestCase):
    """In the window: what a new mix says, Reset mix, and a typed gain."""
    dev = DEV
    setUpClass = classmethod(mix.MixWindowTest.setUpClass.__func__)
    setUp = mix.MixWindowTest.setUp
    window, close = mix.MixWindowTest.window, mix.MixWindowTest.close

    def test_a_new_mix_says_that_the_outputs_are_off(self):
        self.assertIn("starts off", self.window()._load_notice)

    def test_reset_keeps_the_outputs(self):
        w = self.window()
        w.st["out"][3] = {"gain": -15.0, "mute": False}
        w.st["out"][0] = {"gain": -3.0, "mute": True}
        before = [dict(o) for o in w.st["out"]]
        w.st["sends"]["play"][0][0] = [-20.0, 0.0]
        w.reset_mix()
        self.assertEqual(w.st["out"], before)
        self.assertEqual(w.st["sends"]["play"][0][0], [0.0, 0.0])

    def test_a_typed_gain_keeps_its_decimals(self):
        from PySide6.QtCore import Qt
        try:
            from PySide6.QtTest import QTest
        except ImportError:     # some distributions package Qt Test on its own
            self.skipTest("needs PySide6.QtTest")
        from PySide6.QtWidgets import QDoubleSpinBox
        from openface_mixer.channel_settings import ChannelSettings
        for finish in ("enter", "close"):
            with self.subTest(finish):
                st = state()
                popup = ChannelSettings(DEV, st["hw"], "in", [0], "AN 1")
                self.addCleanup(popup.deleteLater)
                popup.show()
                gain = popup.findChild(QDoubleSpinBox)
                gain.setFocus()
                gain.selectAll()
                QTest.keyClicks(gain, gain.locale().toString(15.5, "f", 1))
                if finish == "enter":
                    QTest.keyClick(gain, Qt.Key_Return)
                else:
                    popup.close()
                self.assertEqual(st["hw"]["in"]["gain"][0], 15.5)


if __name__ == "__main__":
    unittest.main()
