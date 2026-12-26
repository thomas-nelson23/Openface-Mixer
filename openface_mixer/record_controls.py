"""The recorder in the window: the Record button, its running time and the recordings folder in
the top bar, and the recorder process of the take that is running (recorder.py has the logic,
engine/openface-mixer-recorder.c does the recording)."""
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QLabel, QMenu, QPushButton

from . import recorder
from .config import load_ui, save_ui
from .theme import px


class RecordControls(QObject):
    """Owns the three top bar widgets (folder, readout, button) and one take at a time.

    The window gives it what a take needs: plan(format) -> (tracks, names that can't be
    recorded),
    and notify(text, stay) for messages. changed is emitted when a take starts or ends."""
    changed = Signal()

    def __init__(self, window, dev, plan, notify):
        super().__init__(window)
        self.window = window
        self.dev = dev
        self.plan = plan
        self.notify = notify
        self.process = None
        self.take = []
        self.folder = None              # the running take's folder
        self.last_folder = None         # the last finished take's
        self.rate = 0
        self.frames = self.bytes = self.lost = 0
        self.reason = ""
        self._missing = False
        self._buffer = b""
        self._compact = False

        self.folder_btn = QPushButton()
        self.folder_btn.setObjectName("recfolder")
        self.folder_menu = QMenu(self.folder_btn)
        self.folder_menu.aboutToShow.connect(self._fill_folder_menu)
        self.folder_btn.setMenu(self.folder_menu)
        self.readout = QLabel()
        self.readout.setObjectName("lcd")
        self.button = QPushButton()
        self.button.setObjectName("record")
        self.button.setCheckable(True)
        self.button.clicked.connect(self.toggle)
        self.refresh()

    # ---- what is shown
    @property
    def recording(self):
        return self.process is not None

    def base_dir(self):
        return recorder.record_dir(load_ui())

    def format(self):
        """The format the next take is written in: "wav" or "flac"."""
        return recorder.record_format(load_ui(), recorder.formats())

    def set_compact(self, on):
        """A narrow window: the folder button without its path."""
        if self._compact != on:
            self._compact = on
            self.refresh()

    def refresh(self):
        base = self.base_dir()
        shown = recorder.short_path(base)
        name = recorder.format_name(self.format())
        where = "Folder" if self._compact else self.folder_btn.fontMetrics().elidedText(
            shown, Qt.ElideLeft, px(170))
        self.folder_btn.setText(f"{where} · {name}")
        self.folder_btn.setToolTip(f"Recordings go to {shown} as {name} files\nEvery take "
                                   "gets a dated folder of its own inside it. Click to choose "
                                   "another folder or file format.")
        self.folder_btn.setAccessibleName(f"Recordings folder: {shown}, {name} files")
        self.button.setChecked(self.recording)
        self.button.setText("■  Stop" if self.recording else "●  Record")
        if self.recording:
            seconds = self.frames / self.rate if self.rate else 0
            self.readout.setText(f"{recorder.fmt_time(seconds)} · {recorder.fmt_size(self.bytes)}")
            self.readout.setToolTip(f"Recording {len(self.take)} files to "
                                    f"{recorder.short_path(self.folder)}")
            self.button.setToolTip("Stop recording (Ctrl+R)")
        else:
            take, _unavailable = self.plan(self.format())
            self.readout.setText(f"{len(take)} armed")
            self.readout.setToolTip("Channels armed for recording: click R on a strip")
            self.button.setToolTip("Record every armed channel to its own "
                                   f"{recorder.format_name(self.format())} file (Ctrl+R)")

    def tray_text(self):
        """A line for the tray tooltip while a take runs, else ""."""
        if not self.recording:
            return ""
        seconds = self.frames / self.rate if self.rate else 0
        return f"Recording {len(self.take)} tracks · {recorder.fmt_time(seconds)}"

    # ---- the folder
    def _fill_folder_menu(self):
        menu = self.folder_menu
        menu.clear()
        head = menu.addAction(recorder.short_path(self.base_dir()))
        head.setEnabled(False)
        menu.addAction("Choose folder…", self.choose_folder)
        menu.addAction("Open folder", lambda: self.open_folder(self.base_dir()))
        last = menu.addAction("Open last recording", lambda: self.open_folder(self.last_folder))
        last.setEnabled(self.last_folder is not None and Path(self.last_folder).is_dir())
        if self.base_dir() != recorder.DEFAULT_DIR:
            menu.addAction(f"Back to {recorder.short_path(recorder.DEFAULT_DIR)}",
                           lambda: self.set_folder(None))
        menu.addSeparator()
        head = menu.addAction("File format")
        head.setEnabled(False)
        available, current = recorder.formats(), self.format()
        for key, name, note in recorder.FORMATS:
            can = key in available
            action = menu.addAction(f"{name}: {note}" if can else
                                    f"{name}: needs the FLAC library, see the README")
            action.setCheckable(True)
            action.setChecked(key == current)
            action.setEnabled(can and not self.recording)
            action.triggered.connect(lambda _on=False, key=key: self.set_format(key))

    def choose_folder(self):
        base = self.base_dir()
        start = base if base.is_dir() else base.parent if base.parent.is_dir() else Path.home()
        path = QFileDialog.getExistingDirectory(
            self.window, "Recordings folder: each take gets a dated folder inside it", str(start))
        if path:
            self.set_folder(path)

    def set_folder(self, path):
        save_ui(record_dir=str(path) if path else None)
        self.refresh()
        self.notify(f"Recordings go to {recorder.short_path(self.base_dir())}", False)

    def set_format(self, fmt):
        save_ui(record_format=fmt)
        self.refresh()
        self.notify(f"Recordings are {recorder.format_name(self.format())} files", False)

    def open_folder(self, path):
        if path is None:
            return
        try:
            Path(path).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.notify(f"Could not open {recorder.short_path(path)}: {e.strerror or e}", True)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    # ---- a take
    def toggle(self):
        if self.recording:
            self.stop()
        else:
            self.start()
        self.refresh()

    def start(self):
        if self.recording:
            return
        take, unavailable = self.plan(self.format())
        if not take:
            self.notify("Nothing is armed: click R on the strips you want to record" if not
                        unavailable else "The armed channels are not there at this sample "
                        f"rate: {recorder.names_text(unavailable)}", True)
            return
        program = recorder.binary()
        if program is None:
            self.notify(f"{recorder.BINARY} not found - run 'make install' or 'make' first", True)
            return
        nodes = recorder.node_names(self.dev)
        need = {"capture" if t.kind == "in" else "playback" for t in take}
        if not need <= set(nodes):
            self.notify("PipeWire does not show the interface, so there is nothing to record "
                        "from. Check that it is connected and that the engine is running "
                        "(Settings > Interface).", True)
            return
        folder = recorder.take_dir(self.base_dir(), datetime.now())
        try:
            folder.mkdir(parents=True)
        except OSError as e:
            self.notify(f"Could not create {recorder.short_path(folder)}: {e.strerror or e}", True)
            return
        self.take, self.folder = take, folder
        self.rate = self.frames = self.bytes = self.lost = 0
        self.reason, self._missing, self._buffer = "", False, b""
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.ForwardedErrorChannel)
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._error)
        self.process.start(program, recorder.arguments(nodes, folder, take))
        self.changed.emit()
        if unavailable:
            self.notify("Not recorded at this sample rate: "
                        f"{recorder.names_text(unavailable)}", True)

    def stop(self, wait=False):
        """Ends the take; the files are complete once the recorder has left (wait: up to five
        seconds for that, for when the window is going away)."""
        process = self.process
        if process is None:
            return
        process.write(b"stop\n")
        process.closeWriteChannel()
        if wait and not process.waitForFinished(5000):
            process.kill()
            process.waitForFinished(1000)

    def _error(self, error):
        if error == QProcess.FailedToStart and self.process is not None:
            self.process = None
            self._drop_empty_folder()
            self.notify(f"{recorder.BINARY} could not be started", True)
            self.changed.emit()
            self.refresh()

    def _read(self):
        if self.process is None:
            return
        self._buffer += bytes(self.process.readAllStandardOutput())
        *lines, self._buffer = self._buffer.split(b"\n")
        for line in lines:
            self._line(recorder.parse_line(line.decode("utf-8", "replace")))
        self.refresh()

    def _line(self, event):
        if event is None:
            return
        if event[0] == "started":
            self.rate = event[1]
            self.notify(f"Recording {len(self.take)} "
                        f"{'file' if len(self.take) == 1 else 'files'} to "
                        f"{recorder.short_path(self.folder)}", False)
        elif event[0] == "status":
            _, self.frames, self.bytes, self.lost = event
        elif event[0] == "stopped":
            _, self.reason, self.frames, self.lost = event
        elif event[0] == "missing":
            self._missing = True
            names = recorder.missing_names(self.take, event[1])
            self.notify("PipeWire has no port for "
                        f"{recorder.names_text(names) or 'the armed channels'}, so nothing was "
                        "recorded. Apps see every channel in the interface's Pro Audio "
                        "profile (Settings > Interface, or your sound settings).", True)

    def _drop_empty_folder(self):
        try:
            self.folder.rmdir()         # only if nothing was written into it
        except OSError:
            pass

    def _finished(self, _code=0, _status=None):
        if self.process is None:
            return
        self._read()
        self.process.deleteLater()
        self.process = None
        seconds = self.frames / self.rate if self.rate else 0
        if self.frames:
            self.last_folder = self.folder
            n = len(self.take)
            text = (f"Recorded {recorder.fmt_time(seconds)}: {n} "
                    f"{'file' if n == 1 else 'files'} in {recorder.short_path(self.folder)}")
            why = recorder.STOP_TEXT.get(self.reason)
            if why or self.reason != "user":
                text += f" · stopped because {why or 'the recorder ended early'}"
            if self.lost:
                text += (f" · {self.lost / self.rate * 1000:.0f} ms were left out: the disk "
                         "did not keep up")
            self.notify(text, True)
        else:
            self._drop_empty_folder()
            if not self._missing:
                why = recorder.STOP_TEXT.get(self.reason)
                if why or self.reason != "user":
                    self.notify("Nothing was recorded: "
                                f"{why or 'the recorder ended before it started'}", True)
        self.changed.emit()
        self.refresh()
