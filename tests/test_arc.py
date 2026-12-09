import os
import unittest
from unittest import mock

from openface_mixer import arc
from openface_mixer import control_room as cr
from openface_mixer import model as m

CARDS = """\
 0 [NVidia         ]: HDA-Intel - HDA NVidia
 3 [USB24255255    ]: USB-Audio - Digiface USB (24255255)
 5 [ARC            ]: USB-Audio - ARC USB
"""


class FindPortTest(unittest.TestCase):
    def test_finds_arc(self):
        self.assertEqual(arc.find_port(CARDS), "/dev/snd/midiC5D0")

    def test_absent(self):
        self.assertIsNone(arc.find_port(CARDS.splitlines()[0]))

    def test_does_not_match_inside_words(self):
        self.assertIsNone(arc.find_port(" 2 [Search]: USB-Audio - Research box"))


class MidiParserTest(unittest.TestCase):
    def test_notes_and_running_status(self):
        p = arc.MidiParser()
        self.assertEqual(p.feed([0x90, 60, 127, 61, 0]), [(0x90, 60, 127), (0x90, 61, 0)])

    def test_split_across_reads(self):
        p = arc.MidiParser()
        self.assertEqual(p.feed([0xB0, 16]), [])
        self.assertEqual(p.feed([65]), [(0xB0, 16, 65)])

    def test_sysex(self):
        p = arc.MidiParser()
        msg = [0xF0, 0x00, 0x20, 0x0D, 0x70, 0x50, 0x00, 0x10, 0x00, 0xF7]
        self.assertEqual(p.feed(msg[:4]), [])
        self.assertEqual(p.feed(msg[4:]), [tuple(msg)])

    def test_realtime_inside_message(self):
        p = arc.MidiParser()
        self.assertEqual(p.feed([0x90, 0xF8, 60, 0xFE, 1]), [(0xF8,), (0x90, 60, 1)])

    def test_program_change(self):
        self.assertEqual(arc.MidiParser().feed([0xC2, 5, 6]), [(0xC2, 5), (0xC2, 6)])

    def test_data_without_status_is_ignored(self):
        self.assertEqual(arc.MidiParser().feed([1, 2, 3]), [])


class DecodeTest(unittest.TestCase):
    def test_keys(self):
        self.assertEqual(arc.decode((0x90, 0x36, 0x7F)), ("key", 0, True))
        self.assertEqual(arc.decode((0x90, 0x44, 0x00)), ("key", 14, False))
        self.assertEqual(arc.decode((0x80, 0x40, 0x40)), ("key", 10, False))
        self.assertIsNone(arc.decode((0x90, 0x35, 0x7F)))
        self.assertIsNone(arc.decode((0x90, 0x45, 0x7F)))

    def test_encoder(self):
        self.assertEqual(arc.decode((0xB0, 16, 0x01)), ("encoder", 1))
        self.assertEqual(arc.decode((0xB0, 16, 0x41)), ("encoder", -1))
        self.assertEqual(arc.decode((0xB0, 16, 0x43)), ("encoder", -3))
        self.assertIsNone(arc.decode((0xB0, 16, 0x40)))
        self.assertIsNone(arc.decode((0xB0, 17, 0x01)))

    def test_default_layout(self):
        self.assertEqual(len(arc.DEFAULT_KEYS), arc.N_KEYS)
        self.assertEqual(arc.DEFAULT_KEYS[-3:], ["talkback", "speaker_b", "dim"])
        self.assertTrue(all(a in arc.ACTIONS for a in arc.DEFAULT_KEYS))

    def test_leds(self):
        st = m.default_state()
        self.assertEqual(arc.led_message(14, True), bytes((0x90, 0x44, 0x7F)))
        self.assertFalse(arc.key_lit(st, "dim", None))
        cr.toggle(st, "dim")
        self.assertTrue(arc.key_lit(st, "dim", None))
        self.assertTrue(arc.key_lit(st, "snapshot:3", 2))
        self.assertFalse(arc.key_lit(st, "snapshot:3", None))
        self.assertFalse(arc.key_lit(st, "phones", None))
        self.assertTrue(arc.key_lit(st, "main", None))
        c = cr.control_room(st)
        c["encoder"] = "phones2"                        # the second phones key was pressed
        self.assertEqual([arc.key_lit(st, a, None) for a in ("main", "phones", "phones2")],
                         [False, True, True])           # one Phones pair: both keys are its
        c["phones"] = [4, 5]
        self.assertEqual([arc.key_lit(st, a, None) for a in ("main", "phones", "phones2")],
                         [False, False, True])

    def test_assignment(self):
        self.assertEqual(arc.assignment(None), arc.DEFAULT_KEYS)
        keys = ["dim"] * arc.N_KEYS
        self.assertEqual(arc.assignment(keys), keys)
        self.assertEqual(len(arc.KEY_NAMES), arc.N_KEYS)
        self.assertEqual(set(arc.ACTION_NAMES), set(arc.ACTIONS))
        # a damaged or hand-edited ui.json: a key without a known action has its default
        for damaged in ("dim", 5, {"0": "dim"}, [], [None, 3, ["dim"], "Dim", "snapshot:9"]):
            with self.subTest(damaged=damaged):
                self.assertEqual(arc.assignment(damaged), arc.DEFAULT_KEYS)
        self.assertEqual(arc.assignment(["mono", 7]), ["mono"] + arc.DEFAULT_KEYS[1:])
        self.assertEqual(arc.assignment(["main"] * 20), ["main"] * arc.N_KEYS)

    def test_a_reassigned_key_lights_for_its_new_action(self):
        st = m.default_state()
        keys = arc.assignment(["dim", "main", "phones2"])
        cr.toggle(st, "dim")
        lit = [arc.key_lit(st, a, None) for a in keys]
        self.assertEqual(lit[:3], [True, True, False])      # Dim on, encoder on Main Out
        self.assertTrue(lit[14])                            # the printed Dim key too
        self.assertFalse(any(lit[3:8]))                     # presets: none recalled


    def test_every_action_has_a_name_once(self):
        self.assertEqual(len(arc.ACTIONS), len(set(arc.ACTIONS)))
        self.assertTrue(all(arc.ACTION_NAMES[a] for a in arc.ACTIONS))
        # what TotalMix's keys can do is still there, by the same names ui.json has kept
        for a in ("dim", "mono", "speaker_b", "talkback", "ext_in", "main", "phones",
                  "phones2", *(f"snapshot:{n}" for n in range(1, 9))):
            self.assertIn(a, arc.ACTIONS)
        self.assertEqual(sorted(k for row in arc.KEY_ROWS for k in row),
                         list(range(arc.N_KEYS)))
        self.assertEqual(arc.assignment(["none", "mute_group:4", "layout:8", "mix_next"])[:4],
                         ["none", "mute_group:4", "layout:8", "mix_next"])
        self.assertEqual(arc.assignment(["mute_group:5", "layout:0"])[:2],
                         arc.DEFAULT_KEYS[:2])

    def test_lights_of_the_further_actions(self):
        st = m.default_state()
        for a in ("none", "recall", "snapshot_next", "mix_next", "layout:1", "show",
                  "mute_main", "mute_group:1", "solo_group:1", "solo_off", "trim"):
            self.assertFalse(arc.key_lit(st, a, None), a)
        st["out"][cr.control_room(st)["main"]]["mute"] = True
        st["mute_groups"][1]["on"] = True
        st["solo"]["in"][0] = True
        st["trim"] = True
        self.assertTrue(arc.key_lit(st, "mute_main", None))
        self.assertEqual([arc.key_lit(st, f"mute_group:{n}", None) for n in (1, 2)],
                         [False, True])
        self.assertEqual([arc.key_lit(st, f"solo_group:{n}", None, {2}) for n in (1, 2)],
                         [False, True])
        self.assertTrue(arc.key_lit(st, "solo_off", None))
        self.assertTrue(arc.key_lit(st, "trim", None))

    def test_a_key_points_the_wheel_at_any_fader(self):
        st = m.default_state()
        c = cr.control_room(st)
        for action in ("wheel:in:3", "wheel:play:0", "wheel:out:2"):
            self.assertTrue(arc.is_action(action), action)
            self.assertEqual(arc.assignment([action])[0], action)
            self.assertFalse(arc.key_lit(st, action, None))
        for bad in ("wheel:", "wheel:in", "wheel:in:x", "wheel:in:-1", "wheel:bus:1",
                    f"wheel:out:{m.N_PAIRS}", f"wheel:in:{m.N_IN}", "wheel:main", "encoder_cycle"):
            self.assertFalse(arc.is_action(bad), bad)
        self.assertEqual(arc.action_name("wheel:in:3"), "Wheel: Input 4")
        self.assertEqual(arc.action_name("wheel:in:3", {"in:3": "Vocal"}), "Wheel: Vocal")
        self.assertTrue(arc.hint("wheel:in:3") and arc.hint("snapshot:2") and arc.hint("dim"))
        # an input's fader: its level in the submix that is selected, nothing else
        st["selected"] = 1
        c["encoder"] = "in:3"
        self.assertEqual(cr.encoder_key(st), "in:3")
        self.assertTrue(arc.key_lit(st, "wheel:in:3", None))
        self.assertFalse(arc.key_lit(st, "main", None))
        m.set_strip_db(st, "in:3", -10.0)
        outs = [dict(o) for o in st["out"]]
        self.assertEqual(cr.step_volume(st, 4), ("in:3", -8.0))
        self.assertEqual(st["sends"]["in"][3][1][0], -8.0)
        self.assertIsNone(st["sends"]["in"][3][0][0])           # another submix: untouched
        self.assertEqual([dict(o) for o in st["out"]], outs)
        self.assertEqual(st["selected"], 1)
        # the right channel of a stereo pair is the pair's fader
        m.set_stereo(st, "in", 2, True)
        self.assertEqual(cr.encoder_key(st), "in:2")
        self.assertTrue(arc.key_lit(st, "wheel:in:2", None))
        # an output's master, and a playback channel
        c["encoder"] = "out:2"
        self.assertEqual(cr.step_volume(st, -2)[0], "out:2")
        c["encoder"] = "play:0"
        self.assertEqual(cr.encoder_key(st), "play:0")
        self.assertEqual(cr.load(st, 4)["encoder"], "play:0")   # kept across a restart
        c["encoder"] = "in:999"
        self.assertEqual(cr.load(st, 4)["encoder"], "main")

    def test_step_slot(self):
        filled = [False, True, False, True, False]
        self.assertIsNone(arc.step_slot([False] * 8, None, 1))
        self.assertEqual(arc.step_slot(filled, None, 1), 1)
        self.assertEqual(arc.step_slot(filled, None, -1), 3)
        self.assertEqual(arc.step_slot(filled, 1, 1), 3)
        self.assertEqual(arc.step_slot(filled, 3, 1), 1)
        self.assertEqual(arc.step_slot(filled, 1, -1), 3)
        self.assertEqual(arc.step_slot(filled, 2, -1), 1)   # from a slot since emptied


class PortTest(unittest.TestCase):
    def port(self, fd):
        with mock.patch.object(arc.os, "open", return_value=fd):
            port = arc.ArcPort("/dev/snd/midiC5D0")
        self.addCleanup(port.close)
        return port

    def test_reads_what_is_there_and_writes(self):
        ours, its = os.pipe()
        self.addCleanup(os.close, ours)
        port = self.port(its)
        port.write(arc.led_message(0, True))
        self.assertEqual(os.read(ours, 16), bytes((0x90, 0x36, 0x7F)))

    def test_a_write_to_an_unplugged_arc_is_dropped(self):
        ours, its = os.pipe()
        os.close(ours)                              # nobody at the other end any more
        port = self.port(its)
        port.write(arc.led_message(0, True))        # EPIPE here, ENODEV from the real device
        with mock.patch.object(arc.os, "write", side_effect=OSError(19, "No such device")):
            port.write(arc.led_message(0, False))
        with mock.patch.object(arc.os, "write", side_effect=BlockingIOError):   # buffer full
            port.write(arc.led_message(0, False))


if __name__ == "__main__":
    unittest.main()
