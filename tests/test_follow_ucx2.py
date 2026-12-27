"""Changes made on a Fireface UCX II itself, taken into the mix (issue #90, point 7)."""
import struct
import tempfile
import unittest
from unittest.mock import patch

from openface_mixer import config, control_room, engine, model, ucx2
from openface_mixer.channel_settings import ChannelSettings
from openface_mixer.devices import DEVICES
from tests.test_controls import WindowCase

DEV = DEVICES["ucx2"]


class RealEngine(engine.Engine):
    """With its own shared-memory methods, which WindowCase replaces in the class."""
    attach = engine.Engine.attach
    write_matrix = engine.Engine.write_matrix


def raw(db):
    return round(db * 10) & 0xFFFF


class TakeChangesTest(unittest.TestCase):
    def setUp(self):
        self.st = config.ready_state(model.default_state(DEV.phones_pair(1)), DEV)
        for out in self.st["out"]:
            out.update(gain=0.0, mute=False)
        control_room.control_room(self.st).update(main=0, main_b=2)

    def take(self, **slots):
        return ucx2.take_unit_changes(self.st, {int(k[1:]): v for k, v in slots.items()})

    def test_volume(self):
        self.assertTrue(self.take(_1=raw(-12.3)))
        self.assertEqual(self.st["out"][1]["gain"], -12.3)
        self.assertFalse(self.take(_1=raw(-12.3)))
        self.assertTrue(self.take(_1=raw(-65)))             # all the way down
        self.assertIsNone(self.st["out"][1]["gain"])
        self.assertTrue(self.take(_1=raw(6)))
        self.assertEqual(self.st["out"][1]["gain"], 6)

    def test_a_muted_output_keeps_its_level(self):
        self.st["out"][1]["mute"] = True
        self.assertFalse(self.take(_1=raw(-3)))
        self.assertEqual(self.st["out"][1], dict(self.st["out"][1], gain=0.0, mute=True))

    def check_plays(self, pair, db):
        """What the engine is given for the pair is what the unit has: nothing to send back."""
        gains, outs = control_room.apply(self.st, model.compute_matrix(self.st),
                                         model.compute_out_gains(self.st))
        self.assertAlmostEqual(model.lin2db(outs[2 * pair]), db, places=4)

    def test_dim_is_not_part_of_the_level(self):
        cr = control_room.control_room(self.st)
        cr.update(dim=True, dim_db=-20.0)
        self.assertTrue(self.take(_0=raw(-25)))
        self.assertEqual(self.st["out"][0]["gain"], -5)
        self.check_plays(0, -25)
        self.assertTrue(self.take(_1=raw(-25)))             # only the main output is dimmed
        self.assertEqual(self.st["out"][1]["gain"], -25)

    def test_speaker_b(self):
        cr = control_room.control_room(self.st)
        cr["speaker_b"] = True
        self.assertTrue(control_room.has_speaker_b(self.st))
        self.assertTrue(self.take(_2=raw(-7)))              # plays the Main Out's mix and level
        self.assertEqual((self.st["out"][0]["gain"], self.st["out"][2]["gain"]), (-7, 0))
        self.check_plays(2, -7)
        self.assertFalse(self.take(_0=raw(-9)))             # silent now
        cr["speaker_b"] = False
        self.assertFalse(self.take(_2=raw(-9)))
        self.assertTrue(self.take(_0=raw(-9)))
        self.assertEqual((self.st["out"][0]["gain"], self.st["out"][2]["gain"]), (-9, 0))

    def test_autoset(self):
        auto = self.st["hw"]["in"]["autoset"]
        self.assertTrue(self.take(_11=1))
        self.assertEqual(auto, [False, True, False, False])
        self.st["stereo"]["in"][1] = True                   # a linked pair has one Autoset
        self.assertTrue(self.take(_12=1))
        self.assertEqual(auto, [False, True, True, True])
        self.assertTrue(self.take(_13=0))
        self.assertEqual(auto, [False, True, False, False])


class WindowTest(WindowCase):
    device = "ucx2"

    def segment(self):
        """A shared-memory segment for the window's engine link."""
        f = tempfile.NamedTemporaryFile()
        self.addCleanup(f.close)
        f.write(struct.pack("<2I", engine.SHM_MAGIC, engine.SHM_VERSION)
                .ljust(engine.SHM_SIZE, b"\0"))
        f.flush()
        e = RealEngine(DEV)
        e.path = f.name
        self.assertTrue(e.attach())
        self.addCleanup(lambda: e.m and e.m.close())
        return e

    def test_the_window_follows(self):
        w, e = self.w, self.segment()
        pair = 1
        w.st["out"][pair].update(gain=0.0, mute=False)
        w.sync_strips()
        popup = ChannelSettings(DEV, w.st["hw"], "in", [0], "AN 1", w)
        self.addCleanup(popup.close)
        struct.pack_into("<I", e.m, engine.OFF_UNIT + 4 * pair, 0x10000 | raw(-12.3))
        struct.pack_into("<I", e.m, engine.OFF_UNIT + 4 * 10, 0x10001)

        def before_the_ack(*_a, **_kw):
            self.assertEqual(len(e.unit_changes()), 2)      # the mix goes out first

        with patch.object(w, "engine", e), \
                patch.object(e, "write_device", side_effect=before_the_ack) as device:
            w.follow_ucx2()
            device.assert_called_once()
            self.assertEqual(e.unit_changes(), {})
            w.follow_ucx2()                                 # nothing new: nothing written
            device.assert_called_once()
        self.assertAlmostEqual(w.strips[f"out:{pair}"].fader.db(), -12.3, places=1)
        out, = struct.unpack_from("<f", e.m, engine.OFF_OUT_GAIN + 4 * 2 * pair)
        self.assertAlmostEqual(model.lin2db(out), -12.3, places=4)
        self.assertTrue(w.st["hw"]["in"]["autoset"][0])
        self.assertTrue(popup.autoset[0].isChecked())
        self.assertTrue(w._save_timer.isActive())
        self.assertTrue(w._panel_timer.isActive())


if __name__ == "__main__":
    unittest.main()
