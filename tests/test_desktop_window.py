"""The Clock section's PipeWire rate and buffer, on the real window offscreen.

The engine and system are stubbed; pw-metadata is stubbed so no command is run.
"""
import subprocess
import unittest
from unittest import mock

from tests.test_controls import WindowCase

HINT = "PipeWire's rate and buffer apply to every program and device."


def done(code=0, stderr=""):
    return subprocess.CompletedProcess([], code, "", stderr)


class PipeWireClockTest(WindowCase):
    SETTINGS = {"clock.force-rate": 0, "clock.force-quantum": 0, "clock.min-quantum": 32,
                "clock.max-quantum": 2048}

    def setUp(self):
        from openface_mixer import hardware, settings_panel
        self.hardware, self.sp, self.p = hardware, settings_panel, self.w.settings
        self.notices = []
        self.p.notice.connect(self.notices.append)
        self.addCleanup(self.p.notice.disconnect, self.notices.append)
        self.reading = mock.patch.object(self.p, "read_pw_clock")
        self.reads = self.reading.start()
        self.addCleanup(self.reading.stop)

    def items(self, combo):
        return [combo.itemText(i) for i in range(combo.count())]

    def choose(self, combo, data, answer=None):
        with mock.patch.object(self.hardware.subprocess, "run",
                               return_value=answer or done()) as run:
            i = combo.findData(data)
            combo.setCurrentIndex(i)
            combo.activated.emit(i)
        return [c.args[0] for c in run.call_args_list]

    def test_the_rows(self):
        p = self.p
        grid = p.clock_grid
        keys = [grid.itemAtPosition(r, 0).widget().text() for r in range(grid.rowCount())
                if grid.itemAtPosition(r, 0)]
        self.assertEqual(keys[-3:], ["PipeWire rate", "Buffer", HINT])
        self.assertIn("every program and every device, until PipeWire restarts",
                      p.pw_rate.toolTip())
        p._show_pw_clock(None)
        self.assertFalse(p.pw_rate.isEnabled() or p.pw_quantum.isEnabled())
        p._show_pw_clock(dict(self.SETTINGS))
        self.assertTrue(p.pw_rate.isEnabled() and p.pw_quantum.isEnabled())
        self.assertEqual(self.items(p.pw_rate), ["Auto", "44.1 kHz", "48 kHz", "88.2 kHz",
                                                 "96 kHz", "176.4 kHz", "192 kHz"])
        self.assertEqual(self.items(p.pw_quantum),
                         ["Auto", "32", "64", "128", "256", "512", "1024", "2048"])
        self.assertEqual((p.pw_rate.currentText(), p.pw_quantum.currentText()), ("Auto", "Auto"))
        p._show_pw_clock({**self.SETTINGS, "clock.min-quantum": 64,
                          "clock.max-quantum": 1024, "clock.force-quantum": 48})
        self.assertEqual(self.items(p.pw_quantum),
                         ["Auto", "48", "64", "128", "256", "512", "1024"])
        self.assertEqual(p.pw_quantum.currentText(), "48")

    def test_setting_and_auto(self):
        p = self.p
        p._show_pw_clock(dict(self.SETTINGS))
        self.assertEqual(self.choose(p.pw_rate, 0), [])
        self.reads.assert_not_called()
        self.assertEqual(self.choose(p.pw_rate, 96000),
                         [["pw-metadata", "-n", "settings", "0", "clock.force-rate", "96000"]])
        self.assertEqual(self.choose(p.pw_quantum, 128),
                         [["pw-metadata", "-n", "settings", "0", "clock.force-quantum", "128"]])
        self.assertEqual(self.reads.call_count, 2)
        p._show_pw_clock({**self.SETTINGS, "clock.force-rate": 96000})
        self.assertEqual(p.pw_rate.currentText(), "96 kHz")
        self.assertEqual(self.choose(p.pw_rate, 0),
                         [["pw-metadata", "-n", "settings", "0", "clock.force-rate", "0"]])
        self.assertEqual(self.notices, [])

    def test_a_failure_is_shown(self):
        p = self.p
        p._show_pw_clock(dict(self.SETTINGS))
        self.choose(p.pw_rate, 48000, done(255, "can't connect: Host is down"))
        self.assertEqual(self.notices, ["Not changed: PipeWire is not running"])

    def test_read(self):
        self.reading.stop()
        with mock.patch.object(self.sp, "pw_clock",
                               return_value={**self.SETTINGS, "clock.force-quantum": 512}):
            self.p.read_pw_clock()
        self.assertEqual(self.p.pw_quantum.currentText(), "512")


class RayDATClockTest(WindowCase):
    device = "raydat"

    def test_the_rows_follow_the_cards_own(self):
        p = self.w.settings
        grid = p.clock_grid
        keys = [grid.itemAtPosition(r, 0).widget().text() for r in range(grid.rowCount())
                if grid.itemAtPosition(r, 0)]
        self.assertEqual(keys, ["Clock mode", "Sample rate", "Prefer", "Internal rate",
                                "PipeWire rate", "Buffer", HINT])
        self.assertIn("Internal rate", p.pw_rate.toolTip())


class DesktopDeviceAudioTest(WindowCase):
    """The Desktop Audio tab: Outputs and Inputs, a card per device, edited in place."""

    def use(self, endpoints):
        from openface_mixer import sinks
        p = self.w.settings
        original = self.w.st["desktop_endpoints"]
        self.addCleanup(p._refresh_desktop_audio_button)
        self.addCleanup(self.w.st.__setitem__, "desktop_endpoints", original)
        self.w.st["desktop_endpoints"] = sinks.checked_endpoints(endpoints, self.w.dev)
        p._refresh_desktop_audio_button()
        return p

    def cards(self, side):
        from PySide6.QtWidgets import QFrame
        cards = self.w.settings.desktop_audio_lists[side]
        return [cards.itemAt(i).widget() for i in range(cards.count())
                if isinstance(cards.itemAt(i).widget(), QFrame)
                and cards.itemAt(i).widget().objectName() == "deviceCard"]

    def child(self, card, name, kind=None):
        from PySide6.QtWidgets import QWidget
        return [w for w in card.findChildren(kind or QWidget) if w.objectName() == name]

    def test_outputs_and_inputs_sit_side_by_side_on_the_tab(self):
        from openface_mixer.settings_panel import PLACE
        self.assertEqual(PLACE["OUTPUTS"], ("desktop", 0))
        self.assertEqual(PLACE["INPUTS"], ("desktop", 1))
        p = self.use([])
        self.assertEqual(self.cards("out"), [])
        self.assertEqual(self.cards("in"), [])
        self.assertTrue(p.desktop_audio_add["out"].isEnabled())
        self.assertTrue(p.desktop_audio_add["in"].isEnabled())

    def test_add_input_makes_an_input_only_microphone(self):
        from openface_mixer import config, sinks
        p = self.use([])
        with mock.patch.object(self.w.engine, "reload_sinks") as reload:
            p.desktop_audio_add["in"].click()
        endpoint, = self.w.st["desktop_endpoints"]
        self.assertEqual(endpoint["name"], "Mic")
        self.assertEqual(endpoint["layout"], sinks.NO_OUTPUT)
        self.assertEqual(endpoint["pairs"], [])
        self.assertEqual(endpoint["inputs"], [{"ch": 0, "stereo": False}])
        reload.assert_called()
        self.assertEqual(len(self.cards("in")), 1)
        self.assertEqual(self.cards("out"), [])
        text = config.sinks_file(self.w.dev).read_text()
        node = sinks.playback_node_name(endpoint, self.w.dev)
        self.assertIn(f"duplex-device {node} none 0 Mic", text)
        self.assertIn(f"source-device {node} ", text)
        self.assertNotIn("sink-device ", text)
        # pick interface input 16 for it, as a microphone on input 16
        box, = self.child(self.cards("in")[0], "deviceChannel")
        box.activated.emit(box.findData(15))
        self.assertEqual(self.w.st["desktop_endpoints"][0]["inputs"],
                         [{"ch": 15, "stereo": False}])
        self.assertEqual([s.capture_slot for s in self.w.control_capture_strips], [30])
        # a second one takes the next free input and a new name
        p.desktop_audio_add["in"].click()
        self.assertEqual([e["name"] for e in self.w.st["desktop_endpoints"]], ["Mic", "Mic 2"])
        self.assertEqual(self.w.st["desktop_endpoints"][1]["inputs"][0]["ch"], 0)

    def test_input_switches_between_mono_and_stereo_and_takes_more_channels(self):
        from openface_mixer import sinks
        mic = sinks.new_endpoint("Mic", sinks.NO_OUTPUT, [], inputs=[{"ch": 3, "stereo": False}])
        self.use([mic])
        fmt, = self.child(self.cards("in")[0], "deviceFormat")
        fmt.activated.emit(fmt.findData(True))
        self.assertEqual(self.w.st["desktop_endpoints"][0]["inputs"], [{"ch": 2, "stereo": True}])
        add, = self.child(self.cards("in")[0], "addChannel")
        add.click()
        self.assertEqual(self.w.st["desktop_endpoints"][0]["inputs"],
                         [{"ch": 0, "stereo": True}, {"ch": 2, "stereo": True}])
        fmt, = self.child(self.cards("in")[0], "deviceFormat")
        fmt.activated.emit(fmt.findData(False))
        self.assertTrue(all(not p["stereo"] for p in self.w.st["desktop_endpoints"][0]["inputs"]))

    def test_removing_the_last_input_of_an_input_only_device_removes_it(self):
        from openface_mixer import sinks
        mic = sinks.new_endpoint("Mic", sinks.NO_OUTPUT, [], inputs=[{"ch": 0, "stereo": False}])
        self.use([mic])
        remove, = self.child(self.cards("in")[0], "removeDevice")
        remove.click()
        self.assertEqual(self.w.st["desktop_endpoints"], [])
        self.assertEqual(self.cards("in"), [])

    def test_a_duplex_device_shows_on_both_sides_and_each_remove_takes_one_side(self):
        from openface_mixer import sinks
        both = sinks.new_endpoint("Studio", "stereo", [0], inputs=[{"ch": 0, "stereo": False}])
        self.use([both])
        self.assertEqual(len(self.cards("out")), 1)
        self.assertEqual(len(self.cards("in")), 1)
        remove, = self.child(self.cards("out")[0], "removeDevice")
        remove.click()
        endpoint, = self.w.st["desktop_endpoints"]
        self.assertEqual(endpoint["layout"], sinks.NO_OUTPUT)
        self.assertEqual(endpoint["inputs"], [{"ch": 0, "stereo": False}])
        self.assertEqual(self.cards("out"), [])
        remove, = self.child(self.cards("in")[0], "removeDevice")
        remove.click()
        self.assertEqual(self.w.st["desktop_endpoints"], [])

    def test_add_output_takes_the_next_free_pair_and_mono_takes_one_channel(self):
        from openface_mixer import config, sinks
        p = self.use([sinks.new_endpoint("Desktop", "stereo", [0])])
        p.desktop_audio_add["out"].click()
        second = self.w.st["desktop_endpoints"][1]
        self.assertEqual((second["name"], second["layout"], second["pairs"]),
                         ("Desktop 2", "stereo", [2]))
        fmt, = self.child(self.cards("out")[1], "deviceFormat")
        fmt.activated.emit(fmt.findData("mono"))
        second = self.w.st["desktop_endpoints"][1]
        self.assertEqual((second["layout"], second["pairs"]), ("mono", [2]))
        box, = self.child(self.cards("out")[1], "deviceChannel")
        self.assertNotIn(0, [box.itemData(i) for i in range(box.count())])   # Desktop's
        self.assertNotIn(1, [box.itemData(i) for i in range(box.count())])
        box.activated.emit(box.findData(3))
        self.assertEqual(self.w.st["desktop_endpoints"][1]["pairs"], [3])
        node = sinks.playback_node_name(second, self.w.dev)
        self.assertIn(f"sink-device {node} mono 3 -1",
                      config.sinks_file(self.w.dev).read_text())
        self.assertEqual(self.w.control_playback_strips[1].channels, [3])
        self.assertEqual(sinks.active_playback_pairs(self.w.st["desktop_endpoints"]), [0, 2])

    def test_surround_layout_picks_free_pairs_and_names_its_speakers(self):
        from PySide6.QtWidgets import QLabel
        from openface_mixer import sinks
        self.use([sinks.new_endpoint("Studio", "stereo", [0])])
        fmt, = self.child(self.cards("out")[0], "deviceFormat")
        fmt.activated.emit(fmt.findData("5.1"))
        endpoint, = self.w.st["desktop_endpoints"]
        self.assertEqual((endpoint["layout"], endpoint["pairs"]), ("5.1", [0, 2, 4]))
        keys = [w.text() for w in self.child(self.cards("out")[0], "key", QLabel)]
        self.assertEqual(keys, ["Front", "Center / LFE", "Side"])
        boxes = self.child(self.cards("out")[0], "deviceChannel")
        boxes[0].activated.emit(boxes[0].findData(4))      # swaps with Side
        self.assertEqual(self.w.st["desktop_endpoints"][0]["pairs"], [4, 2, 0])

    def test_rename_and_switch_off_in_place(self):
        from openface_mixer import config, sinks
        self.use([sinks.new_endpoint("Studio", "stereo", [0])])
        name, = self.child(self.cards("out")[0], "deviceName")
        name.setText("  Music  ")
        name.setModified(True)
        name.editingFinished.emit()
        self.assertEqual(self.w.st["desktop_endpoints"][0]["name"], "Music")
        name, = self.child(self.cards("out")[0], "deviceName")
        name.setText("")
        name.setModified(True)
        name.editingFinished.emit()
        self.assertEqual(self.w.st["desktop_endpoints"][0]["name"], "Music")
        from PySide6.QtWidgets import QCheckBox
        on, = self.cards("out")[0].findChildren(QCheckBox)
        on.setChecked(False)
        self.assertFalse(self.w.st["desktop_endpoints"][0]["enabled"])
        self.assertTrue(self.cards("out")[0].property("off"))
        self.assertNotIn("sink-device ", config.sinks_file(self.w.dev).read_text())

    def test_a_device_on_one_strip_shares_its_name_with_it(self):
        from openface_mixer import config, sinks
        w, names = self.w, dict(self.w.st["names"])
        self.addCleanup(lambda: (w.st.__setitem__("names", names), w.rebuild_all()))
        movies = sinks.new_endpoint("Movies", "quad", [4, 6])
        self.use([sinks.new_endpoint("Studio", "stereo", [2]), movies])
        name, = self.child(self.cards("out")[0], "deviceName")
        name.setText("Game")
        name.setModified(True)
        name.editingFinished.emit()
        self.assertEqual(w.strips["play:2"].name, "Game")

        def rename(key, text):
            with mock.patch("openface_mixer.app.QInputDialog.getText",
                            return_value=(text, True)):
                w.rename_strip(w.strips[key])
        rename("play:2", ' "Taiko" ')
        self.assertEqual(w.st["desktop_endpoints"][0]["name"], "Taiko")
        self.assertIn(" Taiko", config.sinks_file(w.dev).read_text())
        rename("play:2", "")                    # the strip's standard name; the device keeps its
        self.assertEqual(w.st["desktop_endpoints"][0]["name"], "Taiko")
        rename("play:4", "Front")               # one of the quad device's two strips
        self.assertEqual(w.st["desktop_endpoints"][1]["name"], "Movies")

    def test_switching_on_a_device_on_taken_channels_says_so_inline(self):
        from PySide6.QtWidgets import QCheckBox
        from openface_mixer import sinks
        p = self.use([sinks.new_endpoint("Active", "stereo", [0]),
                      sinks.new_endpoint("Inactive", "mono", [1], enabled=False)])
        with mock.patch("openface_mixer.settings_panel.QMessageBox") as box:
            on, = self.cards("out")[1].findChildren(QCheckBox)
            on.setChecked(True)
        box.assert_not_called()
        self.assertFalse(self.w.st["desktop_endpoints"][1]["enabled"])
        self.assertFalse(p.desktop_audio_notes["out"].isHidden())
        self.assertIn("Inactive", p.desktop_audio_notes["out"].text())

    def test_capture_gains_and_routes_are_owned_by_their_device(self):
        from openface_mixer import config, sinks
        first = self.w.st["desktop_endpoints"][0]
        first["inputs"] = [{"ch": 0, "stereo": False}]
        second = sinks.new_endpoint(
            "Studio B", "stereo", [2], inputs=[{"ch": 2, "stereo": False}])
        self.w.st["desktop_endpoints"] = sinks.checked_endpoints(
            [first, second], self.w.dev)
        self.w.desktop_audio_changed()
        self.assertEqual([strip.name for strip in self.w.control_capture_strips],
                         [f"Openface Mixer Playback · {self.w.label('in', 0, False)}",
                          f"Studio B · {self.w.label('in', 2, False)}"])
        first_strip, second_strip = self.w.control_capture_strips
        first_strip.fader.move_to(-6)
        second_strip.fader.move_to(-12)
        self.assertNotEqual(first_strip.capture_slot, second_strip.capture_slot)
        text = config.sinks_file(self.w.dev).read_text()
        devices = [line for line in text.splitlines() if line.startswith("source-device ")]
        self.assertEqual(len(devices), 2)
        self.assertIn(sinks.playback_node_name(first, self.w.dev), devices[0])
        self.assertIn(sinks.playback_node_name(second, self.w.dev), devices[1])

    def test_disabling_device_removes_capture_strip_and_restores_it(self):
        from openface_mixer import config, sinks
        from openface_mixer.settings_panel import desktop_audio_status
        endpoint = sinks.new_endpoint(
            "Studio", "stereo", [0], inputs=[{"ch": 0, "stereo": False}])
        original = self.w.st["desktop_endpoints"]
        self.addCleanup(self.w.desktop_audio_changed)
        self.addCleanup(self.w.st.__setitem__, "desktop_endpoints", original)
        self.w.st["desktop_endpoints"] = [endpoint]
        self.w.desktop_audio_changed()
        self.assertEqual(len(self.w.control_capture_strips), 1)
        endpoint = dict(endpoint, enabled=False)
        self.w.st["desktop_endpoints"] = [endpoint]
        self.w.desktop_audio_changed()
        self.assertEqual(len(self.w.control_capture_strips), 0)
        self.assertNotIn("source-device ", config.sinks_file(self.w.dev).read_text())
        self.assertIn("None selected", desktop_audio_status(self.w.dev, self.w.st, None)[0])
        self.assertEqual(endpoint["inputs"], [{"ch": 0, "stereo": False}])
        endpoint["enabled"] = True
        self.w.desktop_audio_changed()
        self.assertEqual(len(self.w.control_capture_strips), 1)
        self.assertIn("source-device ", config.sinks_file(self.w.dev).read_text())


if __name__ == "__main__":
    unittest.main()
