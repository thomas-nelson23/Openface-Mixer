"""Settings > Status: Start engine at login and Desktop outputs and inputs, in the real window,
offscreen. The engine is stubbed (tests/test_controls.py), so no unit is enabled, disabled or
stopped for real; these stand-ins record what the window asks for."""
import unittest
from unittest import mock

from openface_mixer import config, sinks
from tests.test_controls import QApplication, WindowCase

if QApplication:
    from PySide6.QtGui import QCloseEvent


@unittest.skipUnless(QApplication, "needs PySide6")
class EngineSwitchesTest(WindowCase):
    def setUp(self):
        self.calls = []
        e = self.w.engine
        for name in ("enable", "disable", "stop", "reload_sinks"):
            patch = mock.patch.object(e, name, lambda n=name: self.calls.append(n))
            patch.start()
            self.addCleanup(patch.stop)
        boxes = self.w.settings.engine_prefs
        for box in boxes.values():
            box.blockSignals(True)
            box.setChecked(True)
            box.blockSignals(False)
        self.at_login, self.desktop = boxes["engine_at_login"], boxes["desktop_audio"]
        self.w._hw_active = False

    def test_both_are_on_and_shown(self):
        for box in (self.at_login, self.desktop):
            self.assertTrue(box.isChecked())
            self.assertFalse(box.isHidden())

    def test_start_at_login(self):
        self.at_login.click()
        self.assertFalse(config.load_engine_prefs(self.w.dev)["engine_at_login"])
        self.assertEqual(self.calls, ["disable"])
        # the interface appears: not enabled again (an enable made meanwhile is undone)
        self.w._hw_active = False
        self.calls.clear()
        self.see_interface()
        self.assertEqual(self.calls, ["disable"])
        # on again, with the interface seen: enabled at once
        self.calls.clear()
        self.at_login.click()
        self.assertTrue(config.load_engine_prefs(self.w.dev)["engine_at_login"])
        self.assertEqual(self.calls, ["enable"])
        self.calls.clear()
        self.w._hw_active = False
        self.see_interface()
        self.assertEqual(self.calls, ["enable"])

    def test_on_again_does_not_enable_an_interface_never_seen(self):
        self.at_login.click()
        self.calls.clear()
        self.at_login.click()
        self.assertEqual(self.calls, [])

    def test_closing_stops_the_engine_only_when_it_does_not_start_at_login(self):
        self.w.closeEvent(QCloseEvent())
        self.assertNotIn("stop", self.calls)
        self.at_login.click()
        self.calls.clear()
        with mock.patch.object(self.w, "hides_on_close", lambda: False):
            self.w.closeEvent(QCloseEvent())
        self.assertEqual(self.calls, ["stop"])
        self.calls.clear()
        with mock.patch.object(self.w, "hides_on_close", lambda: True):
            self.w.closeEvent(QCloseEvent())      # to the tray: the app still runs
        self.assertEqual(self.calls, [])

    def test_desktop_outputs_and_inputs(self):
        dev, path = self.w.dev, config.sinks_file(self.w.dev)
        self.w.sync_sinks()
        listed = sinks.file_text(self.w.st["sinks"], dev)
        self.assertEqual(path.read_text(), listed)
        self.calls.clear()
        self.desktop.click()
        self.assertFalse(config.load_engine_prefs(dev)["desktop_audio"])
        self.assertEqual(path.read_text(), sinks.file_text([], dev))
        self.assertEqual(self.calls, ["reload_sinks"])
        self.assertTrue(self.w.st["sinks"])              # kept for switching it on again
        self.w.settings.update_hw_mixer(self.status())
        self.assertIn("Off", self.w.settings.sink_label.text())
        self.w.save()                                    # a save keeps it off
        self.assertEqual(path.read_text(), sinks.file_text([], dev))
        self.calls.clear()
        self.desktop.click()
        self.assertEqual(path.read_text(), listed)
        self.assertEqual(self.calls, ["reload_sinks"])
        self.w.settings.update_hw_mixer(self.status())
        self.assertNotIn("Off", self.w.settings.sink_label.text())

    def see_interface(self):
        with mock.patch.object(type(self.w.engine), "status", lambda e: self.status()):
            self.w.poll_engine()

    @staticmethod
    def status():
        return {"hw": "active", "hw_nodes": 3, "hw_levels": True, "processing": True,
                "rate": 48000, "pipewire": True, "pw_nodes": 1, "pw_linked": 1,
                "sink_linked": True, "dev_status": 0, "talkback": 0}


if __name__ == "__main__":
    unittest.main()
