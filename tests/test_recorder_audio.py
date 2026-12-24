"""openface-mixer-recorder on a private PipeWire server, without hardware: a stand-in interface
(tests/fake_interface.c) plays a known constant on every port, and the WAV files must hold
exactly those. Skipped where PipeWire or its development files are not installed."""
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NEEDED = ("pipewire", "pkg-config", os.environ.get("CC", "cc"))


def pipewire_flags():
    try:
        return subprocess.check_output(["pkg-config", "--cflags", "--libs", "libpipewire-0.3"],
                                       text=True, stderr=subprocess.DEVNULL).split()
    except (OSError, subprocess.CalledProcessError):
        return None


def samples(path):
    """(channels, sample rate, [frame, ...]) of a 24-bit WAV file, as integers."""
    with wave.open(str(path)) as w:
        assert w.getsampwidth() == 3
        data = w.readframes(w.getnframes())
        values = [int.from_bytes(data[i:i + 3], "little", signed=True)
                  for i in range(0, len(data), 3)]
        n = w.getnchannels()
        return n, w.getframerate(), [tuple(values[i:i + n]) for i in range(0, len(values), n)]


def level(port):
    """What fake_interface plays on port n, as a 24-bit sample."""
    return round((port + 1) / 64 * 8388607)


@unittest.skipUnless(all(shutil.which(tool) for tool in NEEDED) and pipewire_flags(),
                     "needs PipeWire, its development files and a C compiler")
class RecorderAudioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.tmp = Path(tmp.name)
        cc, flags = os.environ.get("CC", "cc"), pipewire_flags()
        cls.recorder, cls.fake = cls.tmp / "recorder", cls.tmp / "fake_interface"
        subprocess.run([cc, "-O2", "-pthread", "-o", str(cls.recorder),
                        str(ROOT / "engine" / "openface-mixer-recorder.c"), *flags, "-lm"],
                       check=True)
        subprocess.run([cc, "-O2", "-o", str(cls.fake), str(ROOT / "tests" / "fake_interface.c"),
                        *flags], check=True)
        runtime = cls.tmp / "runtime"
        runtime.mkdir(mode=0o700)
        cls.env = {**os.environ, "XDG_RUNTIME_DIR": str(runtime), "PIPEWIRE_REMOTE": "pipewire-0",
                   "XDG_CONFIG_HOME": str(cls.tmp / "config")}
        cls.env.pop("PIPEWIRE_CONFIG_DIR", None)
        log = open(cls.tmp / "pipewire.log", "w")
        cls.addClassCleanup(log.close)
        cls.server = cls.spawn(["pipewire"], stdout=log, stderr=log)
        deadline = time.monotonic() + 10
        while not (runtime / "pipewire-0").exists():
            if cls.server.poll() is not None or time.monotonic() > deadline:
                raise unittest.SkipTest("PipeWire does not start here")
            time.sleep(0.05)

    @classmethod
    def spawn(cls, args, **kw):
        process = subprocess.Popen(args, env=cls.env, **kw)
        cls.addClassCleanup(cls.end, process)
        return process

    @staticmethod
    def end(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        for pipe in (process.stdin, process.stdout):
            if pipe:
                pipe.close()

    def interface(self, node, prefix, count):
        process = self.spawn([str(self.fake), node, prefix, str(count)], stdout=subprocess.PIPE,
                             text=True)
        self.addCleanup(self.end, process)
        self.assertEqual(process.stdout.readline().strip(), "ready")
        return process

    def record(self, *tracks, capture="alsa_input.fake", playback="alsa_output.fake"):
        folder = Path(tempfile.mkdtemp(dir=self.tmp))
        process = self.spawn([str(self.recorder), "--stdin", "--capture-node", capture,
                              "--playback-node", playback, "--dir", str(folder),
                              *(arg for track in tracks for arg in ("--track", track))],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(self.end, process)
        return process, folder

    def lines_until(self, process, word, timeout=15):
        """The recorder's lines up to and including the first that starts with word."""
        lines, deadline = [], time.monotonic() + timeout
        while time.monotonic() < deadline:
            line = process.stdout.readline()
            if not line:
                break
            lines.append(line.split())
            if lines[-1][0] == word:
                return lines
        self.fail(f"no '{word}' line: {lines}")

    def test_each_track_holds_its_own_channels_sample_for_sample(self):
        self.interface("alsa_input.fake", "capture", 8)
        self.interface("alsa_output.fake", "monitor", 4)
        process, folder = self.record("in:2:Kick.wav", "in:4,5:OH.wav", "play:0,1:DAW.wav")
        self.assertEqual(self.lines_until(process, "started")[-1], ["started", "48000"])
        status = self.lines_until(process, "status")[-1]
        while int(status[1]) < 48000:                       # a second of audio
            status = self.lines_until(process, "status")[-1]
        self.assertEqual(status[3], "0")
        self.assertEqual({p.name for p in folder.iterdir()}, {"Kick.wav", "OH.wav", "DAW.wav"})
        # the headers are kept up to date while it records: the files open as they are
        channels, rate, frames = samples(folder / "OH.wav")
        self.assertEqual((channels, rate), (2, 48000))
        self.assertGreater(len(frames), 24000)
        process.stdin.write("stop\n")
        process.stdin.flush()
        stopped = self.lines_until(process, "stopped")[-1]
        self.assertEqual(stopped[:2] + stopped[3:], ["stopped", "user", "0"])
        self.assertEqual(process.wait(timeout=5), 0)
        total = int(stopped[2])
        for name, ports in (("Kick.wav", (2,)), ("OH.wav", (4, 5)), ("DAW.wav", (0, 1))):
            channels, rate, frames = samples(folder / name)
            self.assertEqual((channels, rate, len(frames)), (len(ports), 48000, total), name)
            self.assertEqual(set(frames), {tuple(level(p) for p in ports)}, name)
            self.assertEqual((folder / name).stat().st_size, 44 + total * len(ports) * 3)

    def test_a_channel_pipewire_does_not_have_records_nothing(self):
        self.interface("alsa_input.fake", "capture", 2)
        process, folder = self.record("in:0:a.wav", "in:9:b.wav", "play:1:c.wav")
        lines = self.lines_until(process, "stopped")
        self.assertIn(["missing", "in:9", "play:1"], lines)
        self.assertEqual(lines[-1], ["stopped", "device-gone", "0", "0"])
        self.assertEqual(process.wait(timeout=5), 2)
        self.assertEqual(list(folder.iterdir()), [])

    def test_the_take_ends_complete_when_the_interface_goes_away(self):
        interface = self.interface("alsa_input.fake", "capture", 2)
        process, folder = self.record("in:0,1:pair.wav")
        self.lines_until(process, "status")
        self.end(interface)
        stopped = self.lines_until(process, "stopped")[-1]
        self.assertEqual(stopped[:2], ["stopped", "device-gone"])
        self.assertEqual(process.wait(timeout=5), 0)
        channels, _rate, frames = samples(folder / "pair.wav")
        self.assertEqual((channels, len(frames)), (2, int(stopped[2])))
        self.assertGreater(len(frames), 0)

    def test_closing_its_input_or_a_signal_stops_it_and_files_are_never_overwritten(self):
        self.interface("alsa_input.fake", "capture", 1)
        process, folder = self.record("in:0:take.wav")
        self.lines_until(process, "status")
        process.stdin.close()                               # the window went away
        self.assertEqual(self.lines_until(process, "stopped")[-1][1], "user")
        size = (folder / "take.wav").stat().st_size
        again = self.spawn([str(self.recorder), "--capture-node", "alsa_input.fake", "--dir",
                            str(folder), "--track", "in:0:take.wav"], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(self.end, again)
        self.assertEqual(self.lines_until(again, "stopped")[-1][:2], ["stopped", "write-error"])
        self.assertEqual((folder / "take.wav").stat().st_size, size)
        other = Path(tempfile.mkdtemp(dir=self.tmp))
        third = self.spawn([str(self.recorder), "--capture-node", "alsa_input.fake", "--dir",
                            str(other), "--track", "in:0:take.wav"], stdout=subprocess.PIPE,
                           text=True)
        self.addCleanup(self.end, third)
        self.lines_until(third, "status")
        third.send_signal(signal.SIGTERM)
        self.assertEqual(self.lines_until(third, "stopped")[-1][1], "user")

    def meter(self, *args):
        process = self.spawn([str(self.recorder), "--stdin", "--capture-node", "alsa_input.fake",
                              "--playback-node", "alsa_output.fake", *args],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(self.end, process)
        return process

    def test_metering_gives_every_channels_level_and_leaves_with_the_window(self):
        self.interface("alsa_input.fake", "capture", 8)
        self.interface("alsa_output.fake", "monitor", 4)
        process = self.meter("--meter", "in:0-7", "--meter", "play:0-3")
        self.assertEqual(self.lines_until(process, "started")[-1], ["started", "48000"])
        for _ in range(5):                      # past the step the first samples are
            levels = self.lines_until(process, "levels")[-1][1:]
        self.assertEqual(len(levels), 12)
        for got, port in zip(levels, [*range(8), *range(4)]):
            self.assertAlmostEqual(float(got), (port + 1) / 64, places=3)
        process.stdin.close()
        self.assertEqual(self.lines_until(process, "stopped")[-1][1], "user")
        self.assertEqual(process.wait(timeout=5), 0)

    def test_metering_that_starts_in_the_middle_of_a_signal_reads_no_peak_above_it(self):
        self.interface("alsa_input.fake", "capture", 62)
        for _ in range(3):
            process = self.meter("--meter", "in:0-61")
            highest = [0.0] * 62
            for _ in range(20):                 # from the first line on
                levels = self.lines_until(process, "levels")[-1][1:]
                highest = [max(a, float(b)) for a, b in zip(highest, levels)]
            for got, port in zip(highest, range(62)):
                self.assertAlmostEqual(got, (port + 1) / 64, places=3)
            process.stdin.close()
            process.wait(timeout=5)

    def pw(self, *args):
        return subprocess.run(args, env=self.env, check=True, capture_output=True, text=True,
                              timeout=10).stdout

    def device(self, name, media_class, direction):
        """A PipeWire device with a volume, as a sound card's node has (the fake has none)."""
        self.pw("pw-cli", "create-node", "adapter",
                f"{{ factory.name=support.null-audio-sink node.name={name} "
                f"media.class={media_class} audio.channels=2 audio.position=[AUX0 AUX1] "
                f"object.linger=true node.param.PortConfig={{ direction={direction} mode=dsp "
                "monitor=true format={ mediaType=audio mediaSubtype=raw format=F32P rate=48000 "
                "channels=2 position=[AUX0 AUX1] } } }")
        self.addCleanup(self.pw, "pw-cli", "destroy", name)

    def wait_for_level(self, process, want):
        """The levels until the first is `want`; none on the way may be above old and new."""
        deadline, seen = time.monotonic() + 10, []
        while time.monotonic() < deadline:
            seen.append(float(self.lines_until(process, "levels")[-1][1]))
            if abs(seen[-1] - want) < 0.001:
                return seen
        self.fail(f"not {want}: {seen[-10:]}")

    @unittest.skipUnless(shutil.which("pw-cli") and shutil.which("pw-link"), "needs pw-cli")
    def test_playback_is_metered_after_the_devices_volume(self):
        self.interface("player", "out", 32)     # the last port plays 0.5
        self.device("alsa_output.fake", "Audio/Sink", "Input")
        deadline = time.monotonic() + 10
        while "alsa_output.fake:playback_AUX0" not in self.pw("pw-link", "-i"):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        self.pw("pw-link", "player:out_AUX31", "alsa_output.fake:playback_AUX0")
        process = self.meter("--meter", "play:0-1")
        self.wait_for_level(process, 0.5)
        for props, want in (("{ channelVolumes: [ 0.1, 1.0 ] }", 0.05),
                            ("{ mute: true }", 0.0),
                            ("{ mute: false, channelVolumes: [ 1.0, 1.0 ] }", 0.5)):
            self.pw("pw-cli", "set-param", "alsa_output.fake", "Props", props)
            self.assertLessEqual(max(self.wait_for_level(process, want)), 0.501)

    def test_metering_goes_on_without_the_channels_that_are_missing(self):
        self.interface("alsa_input.fake", "capture", 2)
        process = self.meter("--meter", "in:0-2", "--meter", "play:0-0")
        self.assertIn(["missing", "in:2", "play:0"], self.lines_until(process, "started"))
        for _ in range(5):
            levels = self.lines_until(process, "levels")[-1][1:]
        self.assertEqual([round(float(v) * 64, 1) for v in levels], [1, 2, 0, 0])

    def test_bad_arguments(self):
        for args in (["--dir", str(self.tmp)], ["--dir", str(self.tmp), "--track", "out:0:a.wav"],
                     ["--dir", str(self.tmp), "--track", "in:0:../a.wav"],
                     ["--dir", str(self.tmp), "--track", "in:0:a.wav", "--track", "in:1:a.wav"],
                     ["--meter", "in:3-1"], ["--meter", "out:0-1"], ["--meter", "in:0-192"],
                     ["--dir", str(self.tmp), "--track", "in:0:a.wav", "--meter", "in:0-1"],
                     ["--dir", str(self.tmp / "nowhere"), "--track", "in:0:a.wav"]):
            done = subprocess.run([str(self.recorder), *args], env=self.env,
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 64, args)


if __name__ == "__main__":
    unittest.main()
