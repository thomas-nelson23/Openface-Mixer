"""The recorder in the real window: the R buttons, the top bar's folder, readout and Record
button, and a take from start to stop with a stand-in for the recorder program. Offscreen, with
the engine and the system stubbed (test_controls.WindowCase); skipped without PySide6."""
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from openface_mixer import config, recorder
from tests.test_controls import WindowCase

TAKE = """#!/bin/sh
echo "$@" > "$(dirname "$0")/args"
echo started 48000
echo status 96000 576044 0
read line
echo stopped user 144000 0
"""
FLAC_TAKE = """#!/bin/sh
if [ "$1" = --formats ]; then echo wav flac; exit 0; fi
""" + TAKE.split("\n", 1)[1]
MISSING = """#!/bin/sh
echo missing in:0
echo stopped device-gone 0 0
exit 2
"""
NODES = {"capture": "alsa_input.test", "playback": "alsa_output.test"}


class RecordWindowTest(WindowCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.base = self.tmp / "takes"
        config.save_ui(record_dir=str(self.base))
        self.addCleanup(config.save_ui, record_dir=None)
        self.w.rec_btn.setChecked(True)                     # the recorder is shown
        self.addCleanup(self.w.rec_btn.setChecked, False)
        for kind in recorder.KINDS:
            self.w.arm_all(kind, False)
        self.w.toast.hide()
        self.record = self.w.record
        self.record.refresh()

    def program(self, text):
        path = self.tmp / "recorder"
        path.write_text(text)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        recorder._formats.clear()
        self.addCleanup(recorder._formats.clear)
        for patch in (mock.patch.object(recorder, "binary", lambda: str(path)),
                      mock.patch.object(recorder, "node_names", lambda dev: dict(NODES))):
            patch.start()
            self.addCleanup(patch.stop)

    def wait(self, done, what):
        deadline = time.monotonic() + 10
        while not done():
            self.assertLess(time.monotonic(), deadline, what)
            self.app.processEvents()
            time.sleep(0.01)

    def test_sources_have_an_r_button_and_outputs_do_not(self):
        self.assertEqual(len(self.w.strips), len(self.w.source_strips()) + len(
            [s for s in self.w.strips.values() if s.kind == "out"]))
        for key, strip in self.w.strips.items():
            self.assertEqual(not strip.rec.isHidden(), strip.kind in ("in", "play"), key)

    def test_arming_is_shown_counted_and_saved(self):
        self.assertEqual(self.record.readout.text(), "0 armed")
        self.w.strips["in:0"].rec.click()
        self.w.strips["play:0"].rec.click()
        self.assertEqual(self.w.st["record_arm"], ["in:0", "play:0"])
        self.assertEqual(self.record.readout.text(), "2 armed")
        self.w.rebuild_all()                                # a rebuilt strip shows it again
        self.assertTrue(self.w.strips["in:0"].rec.isChecked())
        self.assertFalse(self.w.strips["in:1"].rec.isChecked())
        arm_in, arm_play = self.w.arm_btns["in"], self.w.arm_btns["play"]
        arm_in.click()                                      # the inputs' Arm all
        inputs, playback = self.w.source_strips("in"), self.w.source_strips("play")
        self.assertTrue(all(s.rec.isChecked() for s in inputs))
        self.assertEqual([s.key for s in playback if s.rec.isChecked()], ["play:0"])
        self.assertEqual(self.record.readout.text(), f"{len(inputs) + 1} armed")
        self.assertTrue(arm_in.isChecked())
        self.assertFalse(arm_play.isChecked())
        self.w.strips["in:1"].rec.click()                   # one off: no longer all
        self.assertFalse(arm_in.isChecked())
        arm_in.click()
        self.assertTrue(arm_in.isChecked())
        arm_play.click()                                    # playback has its own
        self.assertTrue(all(s.rec.isChecked() for s in playback))
        self.assertTrue(arm_play.isChecked())
        arm_in.click()                                      # again: the inputs off, only them
        self.assertFalse(any(s.rec.isChecked() for s in inputs))
        self.assertTrue(all(s.rec.isChecked() for s in playback))
        arm_play.click()
        self.assertEqual(self.w.st["record_arm"], [])
        self.assertFalse(arm_in.isChecked() or arm_play.isChecked())

    def test_rec_in_the_top_bar_shows_and_hides_the_recorder(self):
        parts = (self.record.folder_btn, self.record.readout, self.record.button,
                 *self.w.arm_btns.values())
        self.w.strips["in:0"].rec.click()
        self.assertFalse(any(p.isHidden() for p in parts))
        narrow = self.w.strips["in:0"].solo.width()
        self.w.rec_btn.click()                              # off: a mixer without the recorder
        self.assertTrue(all(p.isHidden() for p in parts))
        self.assertTrue(all(s.rec.isHidden() for s in self.w.strips.values()))
        self.assertGreater(self.w.strips["in:0"].solo.width(), narrow)   # S, M, ST as before
        self.assertIs(config.load_ui()["record_shown"], False)
        self.assertEqual(self.w.st["record_arm"], ["in:0"])               # arming is kept
        self.w.rec_btn.click()
        self.assertFalse(any(p.isHidden() for p in parts))
        self.assertTrue(self.w.strips["in:0"].rec.isChecked())
        self.assertFalse(self.w.strips["in:1"].rec.isHidden())
        self.assertIs(config.load_ui()["record_shown"], True)

    def test_record_with_nothing_armed_says_what_to_do(self):
        self.record.button.click()
        self.assertFalse(self.record.recording)
        self.assertFalse(self.record.button.isChecked())
        self.assertIn("click R", self.w.toast.text())
        self.assertFalse(self.base.exists())

    def test_the_folder_is_shown_and_can_be_changed(self):
        self.assertIn("takes", self.record.folder_btn.toolTip())
        self.record.set_folder(str(self.tmp / "elsewhere"))
        self.assertEqual(config.load_ui()["record_dir"], str(self.tmp / "elsewhere"))
        self.assertEqual(self.record.base_dir(), self.tmp / "elsewhere")
        self.record.set_folder(None)
        self.assertEqual(self.record.base_dir(), recorder.DEFAULT_DIR)

    def test_a_take_from_record_to_stop(self):
        self.program(TAKE)
        self.w.st["names"]["in:0"] = "Kick"
        self.w.rebuild_all()
        self.w.strips["in:0"].rec.click()
        self.w.strips["play:0"].rec.click()
        self.record.button.click()
        self.assertTrue(self.record.recording)
        self.wait(lambda: self.record.frames == 96000, "no status from the recorder")
        folder = self.record.folder
        self.assertEqual(folder.parent, self.base)          # a dated folder of its own inside
        self.assertRegex(folder.name, r"^\d{4}-\d\d-\d\d \d\d-\d\d$")
        self.assertTrue(folder.is_dir())
        self.assertEqual(self.record.button.text(), "■  Stop")
        self.assertEqual(self.record.readout.text(), "0:00:02 · 1 MB")
        self.assertFalse(self.w.strips["in:0"].rec.isEnabled())   # what is armed stays put
        self.assertFalse(self.w.arm_btns["play"].isEnabled())
        self.w.rec_btn.click()                              # can't be hidden mid-take
        self.assertTrue(self.w.rec_btn.isChecked())
        self.assertFalse(self.record.button.isHidden())
        self.assertIn("Recording 2 tracks", self.w.tray_view()[2])
        args = (self.tmp / "args").read_text().split("--track")
        self.assertIn("--capture-node alsa_input.test", args[0])
        self.assertIn(f"--dir {folder}", args[0])
        self.assertEqual([a.strip() for a in args[1:]],
                         ["in:0:Kick.wav", f"play:0,1:{self.record.take[1].file}"])
        self.record.button.click()                          # Stop
        self.wait(lambda: not self.record.recording, "the take did not end")
        self.assertEqual(self.record.button.text(), "●  Record")
        self.assertTrue(self.w.strips["in:0"].rec.isEnabled())
        self.assertIn("Recorded 0:00:03: 2 files in", self.w.toast.text())
        self.assertEqual(self.record.last_folder, folder)
        self.assertEqual(self.record.readout.text(), "2 armed")
        self.assertNotIn("Recording", self.w.tray_view()[2])

    def format_actions(self):
        self.record._fill_folder_menu()
        return {a.text().split(":")[0]: a for a in self.record.folder_menu.actions()
                if a.isCheckable()}

    def test_flac_is_chosen_in_the_folder_menu_and_names_the_files(self):
        self.program(FLAC_TAKE)
        self.addCleanup(config.save_ui, record_format=None)
        actions = self.format_actions()
        self.assertEqual(list(actions), ["WAV", "FLAC"])
        self.assertTrue(actions["WAV"].isChecked())
        self.assertTrue(actions["FLAC"].isEnabled())
        actions["FLAC"].trigger()
        self.assertEqual(config.load_ui()["record_format"], "flac")
        self.assertIn("FLAC", self.w.toast.text())
        self.assertTrue(self.record.folder_btn.text().endswith(" · FLAC"))
        self.assertIn("FLAC", self.record.button.toolTip())
        self.assertTrue(self.format_actions()["FLAC"].isChecked())
        self.w.st["names"]["in:0"] = "Kick"
        self.w.rebuild_all()
        self.w.strips["in:0"].rec.click()
        self.record.button.click()
        self.wait(lambda: self.record.frames == 96000, "no status from the recorder")
        self.assertFalse(self.format_actions()["WAV"].isEnabled())    # not during a take
        self.assertIn("in:0:Kick.flac", (self.tmp / "args").read_text())
        self.record.button.click()
        self.wait(lambda: not self.record.recording, "the take did not end")
        self.format_actions()["WAV"].trigger()
        self.assertEqual(self.record.plan(self.record.format())[0][0].file, "Kick.wav")

    def test_a_recorder_built_without_flac_records_wav(self):
        self.program(TAKE)                                  # knows nothing of --formats
        config.save_ui(record_format="flac")
        self.addCleanup(config.save_ui, record_format=None)
        actions = self.format_actions()
        self.assertFalse(actions["FLAC"].isEnabled())
        self.assertIn("needs the FLAC library", actions["FLAC"].text())
        self.assertTrue(actions["WAV"].isChecked())
        self.record.refresh()
        self.assertTrue(self.record.folder_btn.text().endswith(" · WAV"))
        self.w.strips["in:0"].rec.click()
        self.assertTrue(self.record.plan(self.record.format())[0][0].file.endswith(".wav"))

    def test_a_missing_channel_is_explained_and_leaves_no_folder(self):
        self.program(MISSING)
        self.w.strips["in:0"].rec.click()
        self.record.button.click()
        self.wait(lambda: not self.record.recording, "the recorder did not end")
        self.assertIn("Pro Audio", self.w.toast.text())
        self.assertEqual(list(self.base.iterdir()), [])
        self.assertFalse(self.record.button.isChecked())

    def test_no_interface_in_pipewire_does_not_start(self):
        self.program(TAKE)
        self.w.strips["in:0"].rec.click()
        with mock.patch.object(recorder, "node_names", lambda dev: {"playback": "x"}):
            self.record.button.click()
        self.assertFalse(self.record.recording)
        self.assertIn("PipeWire does not show the interface", self.w.toast.text())
        self.assertFalse(self.base.exists())

    def test_closing_the_window_for_good_ends_the_take(self):
        self.program(TAKE)
        self.w.strips["in:0"].rec.click()
        self.record.button.click()
        self.wait(lambda: self.record.frames == 96000, "no status from the recorder")
        self.record.stop(wait=True)                         # what closeEvent does
        self.app.processEvents()
        self.assertFalse(self.record.recording)
        self.assertEqual(self.record.frames, 144000)


if __name__ == "__main__":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    unittest.main()
