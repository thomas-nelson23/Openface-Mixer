"""Original Babyface in proprietary USB mode."""
import errno
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openface_mixer import config, hardware, model
from openface_mixer.devices import DEVICES

os.environ["QT_QPA_PLATFORM"] = "offscreen"
try:
    from PySide6.QtWidgets import QApplication, QComboBox
except ImportError:
    QApplication = None

DEV = DEVICES["babyface"]


class BabyfaceTest(unittest.TestCase):
    def test_asymmetric_channels(self):
        for mode in (1, 2, 4):
            self.assertEqual(DEV.phones_pair(mode), 1)
            for kind, analog in (("in", 2), ("play", 4), ("out", 4)):
                self.assertEqual(DEV.pcm_channels(kind, mode), list(range(analog + 8 // mode)))
                self.assertEqual(DEV.pair_label(kind, 0, mode), "AN 1/2")
                self.assertEqual(DEV.pair_label(kind, analog, mode), "ADAT 1/2")
                if kind != "in":
                    self.assertEqual(DEV.pair_label(kind, 2, mode), "PH 3/4")
        self.assertEqual(DEV.chan_label("in", 9, 1), "ADAT 8")
        self.assertEqual(DEV.chan_label("out", 11, 1), "ADAT 8")
        self.assertEqual(DEV.meter_rms, ("in", "play", "out"))

    def test_new_mix_and_saved_preamps_are_separate_from_pro(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(config, "CONFIG_DIR", Path(tmp)):
            st, _ = config.load_state(DEV)
            self.assertEqual(st["stereo"]["in"][:5], [False] + [True] * 4)
            self.assertEqual(set(model.compute_out_gains(st)), {0.0})
            self.assertEqual(config.device_block(st, DEV)[0], 0)
            st["hw"].update(gain=[0, 60], p48=[True, False], hiz=True)
            config.save_state(st, DEV)
            saved, _ = config.load_state(DEV)
            self.assertEqual(saved["hw"], st["hw"])
            self.assertEqual(config.device_block(saved, DEV)[0], 0x23211301)
            self.assertFalse(config.state_file(DEVICES["babyfacepro"]).exists())

    def test_invalid_settings_do_not_touch_hardware(self):
        for hw in (None, [], {"gain": [True, 6], "hiz": 1, "p48": [1, "on"]},
                   {"gain": [9], "p48": [True, True, True], "hiz": {}}):
            st = {"hw": hw}
            DEV.upgrade_settings(st)
            self.assertEqual(config.device_block(st, DEV)[0], 0)
            self.assertFalse(DEV.channel_settings_active(st, "in", 0))


@unittest.skipUnless(QApplication, "needs PySide6")
class BabyfaceSettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_linked_inputs_leave_unselected_settings_untouched(self):
        from openface_mixer.channel_settings import ChannelSettings

        def select(combo, text):
            combo.setCurrentText(text)
            self.assertEqual(combo.currentText(), text)
            combo.activated.emit(combo.currentIndex())

        st = {}
        DEV.upgrade_settings(st)
        popup = ChannelSettings(DEV, st["hw"], "in", [0, 1], "AN 1/2")
        self.addCleanup(popup.deleteLater)
        gain1, p48_1, gain2, p48_2, hiz = popup.findChildren(QComboBox)
        self.assertEqual(config.device_block(st, DEV)[0], 0)
        select(gain2, "9 dB")
        self.assertEqual(config.device_block(st, DEV)[0], 0x200)
        self.assertTrue(DEV.channel_settings_active(st, "in", 1))
        self.assertFalse(DEV.channel_settings_active(st, "in", 0))
        self.assertFalse(DEV.channel_has_settings("in", 2))
        self.assertFalse(DEV.channel_has_settings("play", 0))
        select(p48_1, "On")
        self.assertEqual(config.device_block(st, DEV)[0], 0x01010200)
        select(p48_2, "Off")
        select(hiz, "On")
        select(gain1, "0 dB")
        self.assertEqual(config.device_block(st, DEV)[0], 0x23210201)
        for combo in popup.findChildren(QComboBox):
            select(combo, "Unchanged")
        self.assertEqual(config.device_block(st, DEV)[0], 0)

    def test_mixer_only_and_meter_status(self):
        from openface_mixer import settings_panel
        st = config.ready_state(model.default_state(1), DEV)
        with tempfile.TemporaryDirectory() as tmp, patch.object(config, "UI_FILE", Path(tmp) / "ui"):
            panel = settings_panel.SettingsPanel(hardware.Hardware(None), DEV, st)
        self.addCleanup(panel.deleteLater)
        status = dict(hw="active", processing=True, hw_nodes=12, hw_levels=True, dev_status=0)
        panel.update_hw_mixer(status)
        self.assertIn("Mixer only", panel.desktop_audio_label.text())
        self.assertIn("snd-fireface-uc", panel.status_note.text())
        panel.update_hw_mixer(dict(status, dev_status=1, hw_levels=False, dev_status2=errno.EBUSY))
        self.assertNotIn("Mixer only", panel.desktop_audio_label.text())
        self.assertIn("meter interface", panel.status_note.text())
        with patch.object(settings_panel.updater, "packaged", return_value=False):
            self.assertIn("70-rme-babyface-pro.rules", settings_panel.hw_words(DEV, "no-access")[1])
        self.assertIn("snd-fireface-uc", settings_panel.hw_words(DEV, "wrong-driver")[1])
