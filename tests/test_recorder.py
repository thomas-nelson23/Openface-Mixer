"""The recorder's logic (recorder.py): what a take records, its files and folder, and the
recorder program's command line and status lines. No Qt, no audio."""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from openface_mixer import config, model as m, recorder
from openface_mixer.devices import DEVICES

DIGIFACE = DEVICES["digiface"]


def label(kind, c, pair=False):
    return DIGIFACE.pair_label(kind, c, 1) if pair else DIGIFACE.chan_label(kind, c, 1)


class TracksTest(unittest.TestCase):
    def setUp(self):
        self.st = m.default_state()
        self.st["stereo"]["in"] = [False] * len(self.st["stereo"]["in"])

    def plan(self, mode=1, **kw):
        return recorder.tracks(self.st, DIGIFACE, mode, label, **kw)

    def test_nothing_armed_records_nothing(self):
        self.assertEqual(self.plan(), ([], []))

    def test_a_mono_strip_is_one_mono_file_and_a_linked_pair_one_stereo_file(self):
        self.st["stereo"]["in"][1] = True                   # inputs 3/4
        for key in ("in:0", "in:2", "play:0"):
            recorder.set_armed(self.st, key, True)
        take, unavailable = self.plan()
        self.assertEqual(unavailable, [])
        self.assertEqual([(t.key, t.kind, t.pcm) for t in take],
                         [("in:0", "in", (0,)), ("in:2", "in", (2, 3)), ("play:0", "play", (0, 1))])
        self.assertEqual([t.file for t in take], [t.name.replace("/", "-") + ".wav" for t in take])

    def test_the_right_half_of_a_linked_pair_follows_its_pair(self):
        recorder.set_armed(self.st, "in:3", True)
        self.assertEqual([t.pcm for t in self.plan()[0]], [(3,)])
        self.st["stereo"]["in"][1] = True                   # 3/4 linked: "in:3" has no strip now
        self.assertEqual(self.plan(), ([], []))

    def test_a_hidden_strip_is_not_recorded(self):
        recorder.set_armed(self.st, "in:0", True)
        recorder.set_armed(self.st, "in:1", True)
        take, _ = self.plan(shown=lambda kind, c: c != 0)
        self.assertEqual([t.key for t in take], ["in:1"])

    def test_channels_the_sample_rate_does_not_have_are_left_out(self):
        last = DIGIFACE.channels("in", 1)[-1]
        self.assertNotIn(last, DIGIFACE.channels("in", 4))
        recorder.set_armed(self.st, f"in:{last}", True)
        recorder.set_armed(self.st, "in:0", True)
        take, unavailable = self.plan(mode=4)
        self.assertEqual([t.key for t in take], ["in:0"])
        self.assertEqual(unavailable, [])               # it has no strip at that rate either

    def test_custom_names_name_the_files(self):
        recorder.set_armed(self.st, "in:0", True)
        recorder.set_armed(self.st, "in:1", True)
        take, _ = recorder.tracks(self.st, DIGIFACE, 1, lambda kind, c, pair: "Kick")
        self.assertEqual([t.file for t in take], ["Kick.wav", "Kick 2.wav"])

    def test_arming_is_kept_with_the_state_and_checked_when_read(self):
        recorder.set_armed(self.st, "in:4", True)
        recorder.set_armed(self.st, "in:4", True)
        recorder.set_armed(self.st, "play:2", True)
        self.assertEqual(recorder.armed(self.st), ["in:4", "play:2"])
        recorder.set_armed(self.st, "in:4", False)
        self.assertEqual(recorder.armed(self.st), ["play:2"])
        self.st["record_arm"] = ["in:1", "out:0", "in:9999", 7, "play:x", "play:3"]
        self.assertEqual(m.upgrade_state(self.st)["record_arm"], ["in:1", "play:3"])
        self.st["record_arm"] = "in:1"
        self.assertEqual(m.upgrade_state(self.st)["record_arm"], [])
        old = m.default_state()
        del old["record_arm"]                            # a state from before the recorder
        self.assertEqual(m.upgrade_state(old)["record_arm"], [])
        self.assertNotIn("record_arm", m.MIX_KEYS)       # a preset never changes what is armed


class FilesTest(unittest.TestCase):
    def test_file_names_are_safe_and_distinct(self):
        self.assertEqual(recorder.file_names(["AN 1/2", "a/b\\c:d", "..hidden", "", " x ", "X"]),
                         ["AN 1-2.wav", "a-b-c-d.wav", "hidden.wav", "Track.wav", "x.wav",
                          "X 2.wav"])
        self.assertEqual(len(recorder.file_name("n" * 300)), 80)

    def test_the_format_names_the_files_and_falls_back_to_wav(self):
        self.assertEqual(recorder.file_names(["a", "A"], "flac"), ["a.flac", "A 2.flac"])
        self.assertEqual(recorder.record_format({}), "wav")
        self.assertEqual(recorder.record_format({"record_format": "flac"}), "flac")
        self.assertEqual(recorder.record_format({"record_format": "flac"}, ("wav",)), "wav")
        for bad in ("mp3", 3, None, ["flac"]):
            self.assertEqual(recorder.record_format({"record_format": bad}), "wav")
        self.assertEqual(recorder.format_name("flac"), "FLAC")
        self.assertEqual(recorder.formats("/nonexistent/recorder"), ("wav",))
        self.assertEqual(recorder.formats("/bin/true"), ("wav",))      # prints nothing

    def test_every_take_gets_a_dated_folder_of_its_own(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = datetime(2026, 12, 21, 14, 5, 59)
            first = recorder.take_dir(tmp, now)
            self.assertEqual(first, Path(tmp) / "2026-12-21 14-05")
            first.mkdir()
            second = recorder.take_dir(tmp, now)
            self.assertEqual(second.name, "2026-12-21 14-05 (2)")
            second.mkdir()
            self.assertEqual(recorder.take_dir(tmp, now).name, "2026-12-21 14-05 (3)")

    def test_the_recordings_folder(self):
        self.assertEqual(recorder.record_dir({}), recorder.DEFAULT_DIR)
        self.assertEqual(recorder.record_dir({"record_dir": None}), recorder.DEFAULT_DIR)
        self.assertEqual(recorder.record_dir({"record_dir": 3}), recorder.DEFAULT_DIR)
        self.assertEqual(recorder.record_dir({"record_dir": "/mnt/takes"}), Path("/mnt/takes"))
        self.assertEqual(recorder.short_path(Path.home() / "Music" / "Openface"),
                         "~/Music/Openface")
        self.assertEqual(recorder.short_path("/mnt/takes"), "/mnt/takes")


class ProgramTest(unittest.TestCase):
    def test_the_engine_s_node_names(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(config, "CONFIG_DIR", Path(tmp)):
            self.assertEqual(recorder.node_names(DIGIFACE), {})
            recorder.nodes_file(DIGIFACE).write_text(
                "capture alsa_input.usb-RME.pro-input-0\nplayback alsa_output.usb-RME.pro-output-0\n"
                "other x\ncapture\n")
            self.assertEqual(recorder.node_names(DIGIFACE),
                             {"capture": "alsa_input.usb-RME.pro-input-0",
                              "playback": "alsa_output.usb-RME.pro-output-0"})

    def test_arguments(self):
        take = [recorder.Track("in:0", "in", (0,), "Kick", "Kick.wav"),
                recorder.Track("play:2", "play", (2, 3), "DAW", "DAW.wav")]
        self.assertEqual(
            recorder.arguments({"capture": "in.node", "playback": "out.node"}, "/takes/a b", take),
            ["--stdin", "--dir", "/takes/a b", "--capture-node", "in.node",
             "--playback-node", "out.node", "--track", "in:0:Kick.wav",
             "--track", "play:2,3:DAW.wav"])

    def test_status_lines(self):
        self.assertEqual(recorder.parse_line("started 48000"), ("started", 48000))
        self.assertEqual(recorder.parse_line("status 4800 28844 0"), ("status", 4800, 28844, 0))
        self.assertEqual(recorder.parse_line("stopped disk-full 96000 12"),
                         ("stopped", "disk-full", 96000, 12))
        self.assertEqual(recorder.parse_line("missing in:3 play:0"),
                         ("missing", [("in", 3), ("play", 0)]))
        for junk in ("", "status 1 2", "started x", "hello", "missing in:x"):
            self.assertIsNone(recorder.parse_line(junk), junk)

    def test_missing_channels_are_named_by_their_strips(self):
        take = [recorder.Track("in:2", "in", (2, 3), "OH", "OH.wav"),
                recorder.Track("in:5", "in", (5,), "Vox", "Vox.wav")]
        self.assertEqual(recorder.missing_names(take, [("in", 3), ("play", 5)]), ["OH"])

    def test_words(self):
        self.assertEqual(recorder.fmt_time(0), "0:00:00")
        self.assertEqual(recorder.fmt_time(3725.9), "1:02:05")
        self.assertEqual(recorder.fmt_size(45_400_000), "45 MB")
        self.assertEqual(recorder.fmt_size(2_340_000_000), "2.34 GB")
        self.assertEqual(recorder.names_text(["a", "b"]), "a, b")
        self.assertEqual(recorder.names_text(list("abcdef")), "a, b, c and 3 more")


if __name__ == "__main__":
    unittest.main()
