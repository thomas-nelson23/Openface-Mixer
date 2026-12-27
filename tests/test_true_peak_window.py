"""True peak in the real window: the meter program's life and its levels on the strips, with a
stand-in for the program. Offscreen, with the engine and the system stubbed
(test_controls.WindowCase); skipped without PySide6."""
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from openface_mixer import engine, recorder
from openface_mixer.model import CONTROL_ROOM_VIEW
from tests.test_controls import WindowCase

NODES = {"capture": "alsa_input.test", "playback": "alsa_output.test"}
# levels for the channels it is asked for: input 1 at 0.8, everything else silent
METER = """#!/bin/sh
[ "$1" = --formats ] && echo wav && exit      # the recorder's controls ask this
echo "$@" >> "$(dirname "$0")/args"
echo started 48000
levels=" 0.8"
i=1
while [ $i -lt COUNT ]; do levels="$levels 0"; i=$((i + 1)); done
(while :; do echo "levels$levels"; sleep 0.02; done) &
child=$!
read line
kill $child
"""


class TruePeakWindowTest(WindowCase):
    def setUp(self):
        from openface_mixer import true_peak
        from openface_mixer.widgets import Meter
        self.Meter = Meter
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.true = self.w.true_peak
        self.meter = self.w.strips["in:0"].meter
        count = sum(len(self.w.dev.pcm_channels(kind, 1)) for kind in ("in", "play"))
        path = self.tmp / "recorder"
        path.write_text(METER.replace("COUNT", str(count)))
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        silent = ([0.0] * engine.N_SRC, [0.0] * engine.N_OUT) * 3
        self.program = str(path)
        self.nodes = dict(NODES)
        for patch in (mock.patch.object(recorder, "binary", lambda: self.program),
                      mock.patch.object(recorder, "node_names", lambda dev: self.nodes),
                      mock.patch.object(true_peak, "RETRY_MS", (20, 40)),
                      mock.patch.object(self.w.engine, "read_peaks", lambda: silent),
                      mock.patch.object(self.w, "poll_engine", lambda: None),
                      mock.patch.object(self.w, "_engine_up", True)):
            patch.start()
            self.addCleanup(patch.stop)
        self.w._engine_timer.stop()
        self.addCleanup(self.w.pace_timers)
        self.addCleanup(self.choose, "both")

    def choose(self, mode):
        combo = self.w.settings.mode_combo
        combo.setCurrentIndex(combo.findData(mode))
        combo.activated.emit(combo.currentIndex())

    def wait(self, done, what):
        deadline = time.monotonic() + 10
        while not done():
            self.assertLess(time.monotonic(), deadline, what)
            self.app.processEvents()
            time.sleep(0.01)

    def test_the_program_runs_only_while_true_peak_is_shown(self):
        self.choose("rms")
        self.assertIsNone(self.true.process)
        self.choose("true")
        self.wait(lambda: self.meter.levels[0] == 0.8, "no level on the strip")
        self.assertEqual(self.meter.reading, "true peak")
        self.assertIn("true peak", self.w.strips["in:0"].peak.toolTip())
        self.assertEqual(self.w.strips["in:0"].peak.text(), "-1.9")
        self.assertEqual(self.w.strips["out:0"].meter.reading, "peak")      # never measured
        self.assertIn("--meter in:0-", (self.tmp / "args").read_text())
        process = self.true.process
        self.choose("peak")
        self.assertIsNone(self.true.process)
        self.assertEqual(self.meter.levels[0], 0.0)
        self.wait(lambda: process.state() == process.ProcessState.NotRunning, "it stays")

    def test_only_the_channels_that_have_a_strip_are_measured(self):
        self.choose("true")
        pcm = list(self.w.dev.pcm_channels("in", 1))
        self.assertEqual(self.true.channels["in"], dict(enumerate(pcm)))
        self.addCleanup(self.w.channels_shown)
        self.addCleanup(self.w.st["hidden_strips"].remove, "in:2")
        self.w.st["hidden_strips"].append("in:2")
        self.w.channels_shown()
        self.w.follow_true_peak()               # as the engine poll does
        gone = set(pcm) - set(self.true.channels["in"].values())
        self.assertEqual(gone, {2, 3} if self.w.st["stereo"]["in"][1] else {2})
        self.wait(lambda: len((self.tmp / "args").read_text().splitlines()) == 2, "not restarted")
        self.assertIn("--meter in:0-1 --meter in:", (self.tmp / "args").read_text())
        self.w.st["hidden"].append(CONTROL_ROOM_VIEW)
        self.addCleanup(self.w.st["hidden"].remove, CONTROL_ROOM_VIEW)
        self.w.follow_true_peak()
        self.assertNotIn(2, self.true.channels["in"].values())

    def test_arguments_name_the_runs_of_channels(self):
        from openface_mixer import true_peak
        channels = {"in": {0: 0, 1: 1, 4: 6}, "play": {3: 3}}
        self.assertEqual(true_peak.arguments(NODES, channels), (
            ["--stdin", "--capture-node", "alsa_input.test", "--meter", "in:0-1", "--meter",
             "in:4-4", "--playback-node", "alsa_output.test", "--meter", "play:3-3"],
            [("in", 0), ("in", 1), ("in", 6), ("play", 3)]))
        self.assertEqual(true_peak.arguments({"playback": "x"}, channels)[1], [("play", 3)])

    def test_it_stops_with_the_window_and_comes_back(self):
        self.choose("true")
        self.assertIsNotNone(self.true.process)
        self.w._shown = False
        self.w.follow_true_peak()
        self.assertIsNone(self.true.process)
        self.w._shown = True
        self.w.follow_true_peak()
        self.assertIsNotNone(self.true.process)

    def test_it_starts_again_after_it_ended(self):
        self.choose("true")
        first = self.true.process
        self.wait(lambda: self.true.read(), "no levels")
        first.kill()
        self.wait(lambda: self.true.process not in (None, first), "not started again")

    def test_without_the_interface_in_pipewire_it_says_so_once(self):
        self.nodes = {}
        said = []
        self.true.problem.connect(said.append)
        self.addCleanup(self.true.problem.disconnect, said.append)
        self.choose("true")
        self.wait(lambda: said, "no message")
        for _ in range(20):
            self.app.processEvents()
            time.sleep(0.01)
        self.assertEqual(len(said), 1)
        self.assertIn("sample peak", said[0])
        self.assertEqual(self.true.read(), {})


if __name__ == "__main__":
    unittest.main()
