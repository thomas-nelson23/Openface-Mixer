"""True-peak levels for the meters. The interface reports sample peaks and RMS, so a true peak
(the level the waveform reaches between the samples, ITU-R BS.1770) has to be worked out from
the audio itself: openface-mixer-recorder --meter does that, for the inputs and the playback
channels. The outputs are mixed inside the interface and never reach the computer, so their
meters keep showing the sample peak."""
import time

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from . import recorder

FRESH_S = 0.5                   # levels older than this are no longer shown
RETRY_MS = (3000, 30000)        # wait before starting again: the first time, and at most


def ranges(numbers):
    """[(first, last), ...] of the runs in sorted numbers."""
    runs = []
    for n in numbers:
        if runs and n == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], n)
        else:
            runs.append((n, n))
    return runs


def arguments(nodes, channels):
    """(program arguments, [(kind, channel), ...] in the order of a "levels" line) for
    channels {"in": {driver's channel: channel, ...}, "play": {...}}. A kind whose PipeWire
    node isn't there is left out."""
    args, order = ["--stdin"], []
    for kind, node in (("in", "capture"), ("play", "playback")):
        if nodes.get(node) and channels[kind]:
            args += [f"--{node}-node", nodes[node]]
            for first, last in ranges(sorted(channels[kind])):
                args += ["--meter", f"{kind}:{first}-{last}"]
            order += [(kind, channels[kind][n]) for n in sorted(channels[kind])]
    return args, order


class TruePeak(QObject):
    """Runs the meter program while someone wants its levels (follow) and keeps the highest
    level of each channel until it is read. problem(text) is emitted when there is nothing to
    measure, once each time true peak is chosen."""
    problem = Signal(str)

    def __init__(self, dev, parent=None):
        super().__init__(parent)
        self.dev = dev
        self.channels = None            # what is wanted, as for arguments(), or None
        self.process = None
        self._told = False
        self._reset()
        self._wait = RETRY_MS[0]
        self._retry = QTimer(self, singleShot=True, timeout=self._start)

    def _reset(self):
        self._order, self._levels, self._missing = [], {}, set()
        self._at = 0.0
        self._buffer = b""

    def follow(self, channels):
        """Measure these channels from now on; None: stop. Cheap to call when nothing changed."""
        if channels == self.channels:
            return
        self.stop()
        self.channels = channels
        self._wait = RETRY_MS[0]
        if channels is not None:
            self._start()

    def forget_problem(self):
        """True peak was chosen (again): the next problem is worth a message."""
        self._told = False

    def stop(self, wait=False):
        """wait: until the program has left (the window is going away)."""
        self._retry.stop()
        self.channels = None
        process, self.process = self.process, None
        self._reset()
        if process is None:
            return
        process.closeWriteChannel()     # end of file on its input: it leaves
        if wait and not process.waitForFinished(2000):
            process.kill()
            process.waitForFinished(1000)

    def read(self):
        """{(kind, channel): highest true peak since the last read, linear} of the channels
        being measured; empty while there are no levels."""
        if time.monotonic() - self._at > FRESH_S:
            return {}
        levels = self._levels
        self._levels = dict.fromkeys(levels, 0.0)
        return levels

    def _start(self):
        if self.channels is None or self.process is not None:
            return
        program = recorder.binary()
        args, order = arguments(recorder.node_names(self.dev), self.channels)
        if program is None or not order:
            self._failed(f"{recorder.BINARY} is not installed" if program is None else
                         "PipeWire does not show the interface")
            return
        self._reset()
        self._order = order
        process = self.process = QProcess(self)
        process.setProcessChannelMode(QProcess.ForwardedErrorChannel)
        process.readyReadStandardOutput.connect(lambda: self._read(process))
        process.finished.connect(lambda *_: self._ended(process))
        process.errorOccurred.connect(
            lambda error: error == QProcess.FailedToStart and self._ended(process))
        process.start(program, args)

    def _read(self, process):
        data = bytes(process.readAllStandardOutput())
        if process is not self.process:
            return                      # one that was told to leave
        *lines, self._buffer = (self._buffer + data).split(b"\n")
        for line in lines:
            self._line(line.decode("ascii", "replace"))

    def _line(self, line):
        if line.startswith("levels "):
            try:
                levels = [float(v) for v in line.split()[1:]]
            except ValueError:
                return
            if len(levels) != len(self._order):
                return
            old = self._levels
            self._levels = {ch: max(v, old.get(ch, 0.0)) for ch, v in zip(self._order, levels)
                            if ch not in self._missing}
            self._at = time.monotonic()
            return
        event = recorder.parse_line(line)
        if event is None:
            return
        if event[0] == "started":
            self._wait = RETRY_MS[0]
        elif event[0] == "missing" and self.channels is not None:
            self._missing = {(kind, self.channels[kind][n]) for kind, n in event[1]
                             if n in self.channels[kind]}
            if self._missing:
                self._tell("PipeWire has no port for some channels (it "
                           "has them all in the interface's Pro Audio profile)")

    def _ended(self, process):
        """The program left by itself: the interface went away, its sample rate or profile
        changed, or PipeWire restarted. Try again in a while."""
        process.deleteLater()
        if process is not self.process:
            return
        self.process = None
        self._reset()
        self._failed("the interface's audio can't be read from PipeWire")

    def _failed(self, why):
        if self._wait > RETRY_MS[0]:    # not the first time: it may just be starting
            self._tell(why)
        self._retry.start(self._wait)
        self._wait = min(self._wait * 2, RETRY_MS[1])

    def _tell(self, why):
        if not self._told:
            self._told = True
            self.problem.emit(f"True peak can't be measured everywhere: {why}. Those meters "
                              "show the sample peak.")
