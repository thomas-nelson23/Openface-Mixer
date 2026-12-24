"""The meter's logic: RMS, the peak hold time and the full-scale samples that light the clip
light. Needs PySide6 and is skipped without it."""
import math
import os
import unittest
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
try:
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "needs PySide6")
class MeterTest(unittest.TestCase):
    def setUp(self):
        from openface_mixer import theme, widgets
        self.app = QApplication.instance() or QApplication([])
        theme.apply_theme(self.app, 1.0)
        for name in ("hold_s", "mode", "over_count"):     # the class holds the options
            self.addCleanup(setattr, widgets.Meter, name, getattr(widgets.Meter, name))
        self.Meter = widgets.Meter
        self.meter = widgets.Meter(2)
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(self.meter.deleteLater)
        self.now = 100.0
        clock = mock.patch.object(widgets.time, "monotonic", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def test_rms_follows_the_device_and_falls_like_the_peak(self):
        m = self.meter
        m.push([0.5, 0.0], 0.03)
        self.assertIsNone(m.rms)                    # a device without RMS: none to draw
        m.push([0.5, 0.5], 0.03, rms=[0.25, 0.0])
        self.assertEqual(m.rms, [0.25, 0.0])
        m.push([0.0, 0.0], 1.0, rms=[0.0, 0.0])     # a second later: 26 dB lower
        self.assertAlmostEqual(m.rms[0], 0.25 * 10 ** (-26 / 20))
        m.push([0.0, 0.0], 10.0, rms=[0.0, 0.0])    # below the scale
        self.assertEqual(m.rms, [0.0, 0.0])
        m.grab()                                    # paints with and without RMS
        for self.Meter.mode in ("peak", "rms", "true"):
            m.grab()

    def readouts(self):
        shown = []
        self.meter.peak_changed.connect(shown.append)
        return shown

    def test_each_mode_shows_its_own_level(self):
        m, shown = self.meter, self.readouts()
        levels = {"rms": [0.25, 0.0], "true": [0.7, 0.0]}
        for mode, level, reading in (("both", 0.5, "peak"), ("peak", 0.5, "peak"),
                                     ("rms", 0.25, "RMS level"), ("true", 0.7, "true peak")):
            self.Meter.mode = mode
            m.clear()
            m.push([0.5, 0.0], 0.03, **levels)
            self.assertEqual((m.levels[0], m.holds[0][0], m.reading), (level, level, reading))
            self.assertAlmostEqual(shown[-1], 20 * math.log10(level), delta=0.06)

    def test_a_level_the_channel_does_not_have_is_its_sample_peak(self):
        for self.Meter.mode in ("rms", "true"):
            self.meter.push([0.5, 0.0], 0.03)
            self.assertEqual((self.meter.levels[0], self.meter.reading), (0.5, "peak"))

    def test_true_peak_is_never_below_the_sample_peak_and_lights_the_clip_light(self):
        m, shown = self.meter, self.readouts()
        self.Meter.mode = "true"
        m.push([0.5, 0.9], 0.03, true=[0.0, 1.2])
        self.assertEqual(m.levels, [0.5, 1.2])
        self.assertEqual(m.clip, [False, True])     # over between the samples
        self.assertAlmostEqual(shown[-1], 1.6)
        m.grab()

    def test_clip_after_several_samples_holds_for_true_peak_too(self):
        m = self.meter
        self.Meter.mode, self.Meter.over_count = "true", 3
        m.push([0.9, 1.0], 0.03, overs=[0, 2], true=[1.1, 1.1])
        self.assertEqual(m.clip, [False, False])
        m.push([1.0, 0.9], 0.03, overs=[3, 0], true=[1.1, 1.1])
        self.assertEqual(m.clip, [True, False])

    def test_rms_still_shows_clipping(self):
        m, shown = self.meter, self.readouts()
        self.Meter.mode = "rms"
        m.push([0.5, 0.0], 0.03, rms=[0.3, 0.0])
        n = len(shown)
        m.push([1.0, 0.0], 0.03, rms=[0.3, 0.0])
        self.assertEqual(m.clip, [True, False])
        self.assertEqual(len(shown), n + 1)         # the readout is told, to turn red

    def test_peak_hold_time(self):
        m = self.meter
        self.Meter.hold_s = 3.0
        m.push([0.5, 0.0], 0.03)
        self.now += 2.9
        m.push([0.0, 0.0], 2.9)
        self.assertEqual(m.holds[0][0], 0.5)        # still held
        self.now += 0.2
        m.push([0.0, 0.0], 0.2)
        self.assertLess(m.holds[0][0], 0.5)         # let go after 3 s
        self.Meter.hold_s = 0.1
        m.push([0.4, 0.0], 0.03)
        self.now += 0.15
        m.push([0.0, 0.0], 0.15)
        self.assertLess(m.holds[0][0], 0.4)

    def test_one_full_scale_sample_clips_where_the_device_counts_none(self):
        self.Meter.over_count = 5
        self.meter.push([1.0, 0.5], 0.03)
        self.assertEqual(self.meter.clip, [True, False])

    def test_clip_after_the_chosen_number_of_full_scale_samples(self):
        m = self.meter
        self.Meter.over_count = 3
        m.push([1.0, 1.0], 0.03, overs=[2.0, 3.0])
        self.assertEqual(m.clip, [False, True])
        m.push([0.5, 0.0], 0.03, overs=[3.0, 0.0])  # a count with no full-scale peak
        self.assertEqual(m.clip, [False, True])
        m.reset_peak()
        self.Meter.over_count = 1                   # the default: one sample, as before
        m.push([1.0, 0.0], 0.03, overs=[0.0, 0.0])
        self.assertEqual(m.clip, [True, False])


if __name__ == "__main__":
    unittest.main()
