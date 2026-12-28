"""Client side of the shared-memory link to openface-mixer-engine (see engine/shm_layout.h)."""
import mmap
import os
import shutil
import struct
import subprocess
import time
from array import array
from pathlib import Path

from . import ucx2
from .config import CACHE_DIR, N_DEV_CMD
from .devices import DEFAULT
from .model import N_IN, N_OUT, N_PLAY, N_SRC

ENGINE_BINARY = "openface-mixer-engine"

# Must match struct ofm_shm in engine/shm_layout.h
SHM_MAGIC = 0x584D464F
SHM_VERSION = 19
HDR_SIZE = 64
HDR_MAGIC, HDR_VERSION, HDR_N_SRC, HDR_N_OUT, HDR_HEARTBEAT, HDR_RATE, HDR_PID = 0, 1, 2, 3, 4, 5, 6
HDR_HW_STATE, HDR_HW_NODES, HDR_HW_LEVELS, HDR_SINK_LINKED, HDR_DEV_STATUS = 7, 8, 9, 10, 11
HDR_DEV_STATUS2, HDR_GUI_HEARTBEAT = 12, 13
HDR_EXIT_WHEN_IDLE = 14
OFF_GAIN = HDR_SIZE
OFF_OUT_GAIN = OFF_GAIN + N_OUT * N_SRC * 4
OFF_PEAK_SRC = OFF_OUT_GAIN + N_OUT * 4
OFF_PEAK_OUT = OFF_PEAK_SRC + N_SRC * 4
OFF_DEV_CONFIG = OFF_PEAK_OUT + N_OUT * 4
OFF_DEV_CMD = OFF_DEV_CONFIG + 4
OFF_RMS_SRC = OFF_DEV_CMD + N_DEV_CMD * 4      # the meter extras of version 8
OFF_RMS_OUT = OFF_RMS_SRC + N_SRC * 4
OFF_OVER_SRC = OFF_RMS_OUT + N_OUT * 4
OFF_OVER_OUT = OFF_OVER_SRC + N_SRC * 4
# the PipeWire block of version 9: pw_reload (the GUI's), pw_connected, pw_nodes, pw_linked
OFF_PW = OFF_OVER_OUT + N_OUT * 4
OFF_CAPTURE_GAIN = OFF_PW + 4 * 4
DESKTOP_PLAY_WORDS = (N_PLAY + 63) // 64
DESKTOP_CAPTURE_WORDS = (N_IN * 2 + 31) // 32
OFF_DESKTOP_LINKS = OFF_CAPTURE_GAIN + N_IN * 2 * 4
OFF_PANEL = OFF_DESKTOP_LINKS + (DESKTOP_PLAY_WORDS + DESKTOP_CAPTURE_WORDS) * 4
PANEL = struct.Struct("<18I")       # three outputs, each master and five sends
OFF_PANEL_ACK = OFF_PANEL + PANEL.size
OFF_UNIT = OFF_PANEL_ACK + PANEL.size
UNIT = struct.Struct("<18I")        # ten output pairs' volumes, four inputs' Autoset and gain
OFF_UNIT_ACK = OFF_UNIT + UNIT.size
SHM_SIZE = OFF_UNIT_ACK + UNIT.size

# hw_state values (DFU_STATE_* in engine/digiface_usb.h)
HW_STATES = ("starting", "no-device", "no-access", "busy", "active", "no-nodes", "error",
             "wrong-driver", "no-reply")


class Engine:
    """The engine for one device: /dev/shm/<dev.shm_name>-<uid>, systemd unit dev.service."""

    def __init__(self, dev=DEFAULT):
        self.dev = dev
        self.path = f"/dev/shm/{dev.shm_name}-{os.getuid()}"
        self.m = None
        self._last_hb = None
        self._last_hb_time = 0.0
        self._started = False
        self._process = None

    def attach(self):
        if self.m is not None:
            return True
        try:
            fd = os.open(self.path, os.O_RDWR)
        except FileNotFoundError:
            return False
        try:
            if os.fstat(fd).st_size < SHM_SIZE:
                return False
            self.m = mmap.mmap(fd, SHM_SIZE)
        finally:
            os.close(fd)
        return True

    def outdated(self):
        """True if an engine with an older shared-memory layout is running (needs a restart)."""
        try:
            with open(self.path, "rb") as f:
                magic, version = struct.unpack("<2I", f.read(8))
        except (OSError, struct.error):
            return False
        return magic == SHM_MAGIC and version != SHM_VERSION

    def header(self):
        if self.attach():
            return struct.unpack_from("<16I", self.m, 0)
        try:        # an older engine's smaller segment: its header still says who runs it
            with open(self.path, "rb") as f:
                return struct.unpack("<16I", f.read(HDR_SIZE))
        except (OSError, struct.error):
            return None

    def pid(self):
        """The process id of the engine that runs on the segment, whatever its layout version,
        or 0 if none does."""
        h = self.header()
        if not h or h[HDR_MAGIC] != SHM_MAGIC or not h[HDR_PID]:
            return 0
        try:  # /proc/<pid>/comm is truncated to 15 characters
            comm = Path(f"/proc/{h[HDR_PID]}/comm").read_text().strip()
        except OSError:
            return 0
        return h[HDR_PID] if comm == ENGINE_BINARY[:15] else 0

    def pid_alive(self):
        return bool(self.pid()) and self.header()[HDR_VERSION] == SHM_VERSION

    def status(self):
        """dict with the hardware mixer state and sample rate, or None if the engine isn't
        running."""
        if not self.pid_alive():
            return None
        h = self.header()
        _reload, pw, made, linked = struct.unpack_from("<4I", self.m, OFF_PW)
        links = struct.unpack_from(
            f"<{DESKTOP_PLAY_WORDS + DESKTOP_CAPTURE_WORDS}I", self.m, OFF_DESKTOP_LINKS)
        now = time.monotonic()
        if h[HDR_HEARTBEAT] != self._last_hb:
            self._last_hb, self._last_hb_time = h[HDR_HEARTBEAT], now
        return {
            "processing": now - self._last_hb_time < 1.0,
            "rate": h[HDR_RATE],
            "sink_linked": bool(h[HDR_SINK_LINKED]),
            "pipewire": bool(pw), "pw_nodes": made, "pw_linked": linked,
            "desktop_play_links": links[:DESKTOP_PLAY_WORDS],
            "desktop_capture_links": links[DESKTOP_PLAY_WORDS:],
            "hw": HW_STATES[h[HDR_HW_STATE]] if h[HDR_HW_STATE] < len(HW_STATES) else "error",
            "hw_nodes": h[HDR_HW_NODES], "hw_levels": bool(h[HDR_HW_LEVELS]),
            "dev_status": h[HDR_DEV_STATUS], "dev_status2": h[HDR_DEV_STATUS2],
        }

    def panel_changes(self):
        """Unacknowledged native Babyface controls, keyed by their slot."""
        if self.m is None or self.header()[HDR_HW_STATE] != HW_STATES.index("active"):
            return {}
        words = PANEL.unpack_from(self.m, OFF_PANEL)
        ack = PANEL.unpack_from(self.m, OFF_PANEL_ACK)
        return {i: word for i, word in enumerate(words) if word and word != ack[i]}

    def ack_panel(self, changes):
        for i, word in changes.items():
            struct.pack_into("<I", self.m, OFF_PANEL_ACK + i * 4, word)

    def unit_changes(self):
        """What was changed on the unit (UCX II) and isn't in the mix yet, {slot: word}: the
        value is the word's low half. They are there without the unit or a running engine too,
        from before this window was opened."""
        if not self.attach():
            return {}
        words = UNIT.unpack_from(self.m, OFF_UNIT)
        ack = UNIT.unpack_from(self.m, OFF_UNIT_ACK)
        return {i: word for i, word in enumerate(words) if word != ack[i]}

    def ack_unit(self, changes):
        """The mix written last has these changes in it (or leaves them out on purpose): from
        now on the engine goes by the mix again. A control that was moved once more meanwhile
        has another word, so that change is still to come."""
        for i, word in changes.items():
            struct.pack_into("<I", self.m, OFF_UNIT_ACK + i * 4, word)

    def _overridden(self, i, gains, out_gains):
        """A newer software edit to this control supersedes a queued turn."""
        pair, control = divmod(i, 6)
        o = 2 * pair
        if not control:
            return out_gains[o] != struct.unpack_from("<f", self.m, OFF_OUT_GAIN + 4 * o)[0]
        left = o * N_SRC + control - 1
        right = left + N_SRC + (control == 5)
        return any(gains[j] != struct.unpack_from("<f", self.m, OFF_GAIN + 4 * j)[0]
                   for j in (left, right))

    def _edited_unit(self, out_gains=None, cmds=None):
        """The unit changes still waiting whose control the mix about to be written changes too:
        a newer edit in the app, which wins. The one that arrives after this look is newer yet
        and stays."""
        pending = self.unit_changes() if self.dev.key == "ucx2" else {}
        edited = {}
        for i, word in pending.items():
            if i < ucx2.N_OUT // 2:
                if out_gains is not None and out_gains[2 * i] != struct.unpack_from(
                        "<f", self.m, OFF_OUT_GAIN + 4 * 2 * i)[0]:
                    edited[i] = word
            elif cmds is not None:
                register = ucx2.unit_register(i)
                if any(c >> 16 & 0x7FFF == register and
                       c != struct.unpack_from("<I", self.m, OFF_DEV_CMD + 4 * k)[0]
                       for k, c in enumerate(cmds) if c):
                    edited[i] = word
        return edited

    def write_matrix(self, gains, out_gains, *, panel=None, follow=False):
        """gains: array('f') of N_OUT * N_SRC, out-major (model.compute_matrix);
        out_gains: array('f') of N_OUT (model.compute_out_gains). follow: this write takes in what
        was changed on the unit (UCX II), so it is no edit of the app's."""
        if self.attach():
            # For a wheel update acknowledge only the events we actually saw.
            # A second turn may already be waiting in the same slot.
            edits = panel or {}
            if panel is None and self.dev.key == "babyfacepro":
                edits = {i: word for i, word in self.panel_changes().items()
                         if self._overridden(i, gains, out_gains)}
            unit = {} if follow else self._edited_unit(out_gains=out_gains)
            self.m[OFF_GAIN:OFF_GAIN + len(gains) * 4] = gains.tobytes()
            self.m[OFF_OUT_GAIN:OFF_OUT_GAIN + len(out_gains) * 4] = out_gains.tobytes()
            self.ack_panel(edits)
            self.ack_unit(unit)

    def write_device(self, block, *, follow=False):
        """block: (configuration word, command slots) from config.device_block(), or None."""
        if block is not None and self.attach():
            config, cmds = block
            unit = {} if follow else self._edited_unit(cmds=cmds)
            self.m[OFF_DEV_CMD:OFF_DEV_CMD + N_DEV_CMD * 4] = struct.pack(f"<{N_DEV_CMD}I", *cmds)
            self.m[OFF_DEV_CONFIG:OFF_DEV_CONFIG + 4] = struct.pack("<I", config)
            self.ack_unit(unit)

    def write_capture_gain(self, slot, gain):
        if self.attach() and self.pid_alive():
            struct.pack_into("<f", self.m, OFF_CAPTURE_GAIN + slot * 4, gain)

    def reload_sinks(self):
        """Tell the engine to read sinks.conf again (config.save_sinks wrote it)."""
        if self.attach():
            n, = struct.unpack_from("<I", self.m, OFF_PW)
            struct.pack_into("<I", self.m, OFF_PW, (n + 1) & 0xFFFFFFFF)

    def exit_when_idle(self, enabled):
        """Ask the running engine to exit when no desktop ports or playback links remain."""
        if self.pid_alive():
            struct.pack_into("<I", self.m, 4 * HDR_EXIT_WHEN_IDLE, int(enabled))
        elif enabled and self._started:
            return self.stop()  # cancel an engine which has not published its segment yet
        return None

    def read_peaks(self):
        """Returns (source peaks, output peaks, source RMS, output RMS, source overs, output
        overs) as floats (levels linear, overs the consecutive full-scale samples counted) and
        resets the max-hold, or six Nones. Each call moves the GUI heartbeat: the engine reads
        the device's meters at the full rate only while someone keeps asking for them, so
        nothing else has to tell it."""
        if not self.attach():
            return (None,) * 6
        beat, = struct.unpack_from("<I", self.m, 4 * HDR_GUI_HEARTBEAT)
        struct.pack_into("<I", self.m, 4 * HDR_GUI_HEARTBEAT, (beat + 1) & 0xFFFFFFFF)
        got = tuple(array("f", self.m[off:off + n * 4]) for off, n in (
            (OFF_PEAK_SRC, N_SRC), (OFF_PEAK_OUT, N_OUT), (OFF_RMS_SRC, N_SRC),
            (OFF_RMS_OUT, N_OUT), (OFF_OVER_SRC, N_SRC), (OFF_OVER_OUT, N_OUT)))
        self.m[OFF_PEAK_SRC:OFF_PEAK_OUT + N_OUT * 4] = bytes((N_SRC + N_OUT) * 4)
        self.m[OFF_RMS_SRC:OFF_PW] = bytes(OFF_PW - OFF_RMS_SRC)
        return got

    # ---- process management
    @staticmethod
    def checkout_binary():
        """A checkout runs its own build, rather than a potentially older installed service."""
        root = Path(__file__).resolve().parent.parent
        return str(root / "engine" / ENGINE_BINARY) if (root / ".git").exists() else None

    @staticmethod
    def binary():
        return shutil.which(ENGINE_BINARY)

    def has_service(self):
        return subprocess.run(["systemctl", "--user", "cat", self.dev.service],
                              capture_output=True).returncode == 0

    def set_login_start(self, enabled):
        """Enable or disable login startup without starting or stopping the current engine."""
        try:
            if not self.has_service():
                return ("Desktop Audio will not start at login: install the engine user service"
                        if enabled else None)
            action = "enable" if enabled else "disable"
            p = subprocess.run(["systemctl", "--user", action, self.dev.service],
                               capture_output=True, text=True)
            if p.returncode:
                return (f"Could not configure engine login startup: "
                        f"{p.stderr.strip() or self.dev.service}")
            if enabled:
                p = subprocess.run(["systemctl", "--user", "is-enabled", self.dev.service],
                                   capture_output=True, text=True)
                if p.returncode or p.stdout.strip() != "enabled":
                    detail = p.stderr.strip() or p.stdout.strip() or "unknown service state"
                    return (f"Desktop Audio will not start at login ({detail}): "
                            "install or update the engine user service")
        except OSError as e:
            return f"Could not configure engine login startup: {e}"
        return None

    def start(self):
        b = self.checkout_binary()
        if b:
            if not Path(b).is_file() or not os.access(b, os.X_OK):
                return False, f"{b} not found or not executable - run 'make engine' first"
        elif self.has_service():
            try:
                p = subprocess.run(["systemctl", "--user", "start", self.dev.service],
                                   capture_output=True, text=True)
            except OSError as e:
                return False, f"Could not start engine: {e}"
            if p.returncode:
                return False, p.stderr.strip() or f"Could not start {self.dev.service}"
            self._started = True
            return True, "started via systemd"
        else:
            b = self.binary()
        if not b:
            return False, f"{ENGINE_BINARY} not found - run 'make install' or 'make' first"
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            with open(CACHE_DIR / f"engine-{self.dev.key}.log", "ab") as log:
                self._process = subprocess.Popen([b, "--device", self.dev.key],
                                                 stdout=log, stderr=log,
                                                 stdin=subprocess.DEVNULL, start_new_session=True)
        except OSError as e:
            return False, f"Could not start engine: {e}"
        self._started = True
        return True, f"started {b}"

    def stop(self):
        if self.has_service():
            try:
                p = subprocess.run(["systemctl", "--user", "stop", self.dev.service],
                                   capture_output=True, text=True)
            except OSError as e:
                return f"Could not stop engine service: {e}"
            if p.returncode:
                return p.stderr.strip() or f"Could not stop {self.dev.service}"
        pid = self.pid()    # may be a standalone engine, even when a service is installed
        if pid:
            try:
                os.kill(pid, 15)
            except ProcessLookupError:
                pass
            except OSError as e:
                return f"Could not stop engine: {e}"
        elif self._process is not None and self._process.poll() is None:
            try:
                self._process.terminate()
            except ProcessLookupError:
                pass
            except OSError as e:
                return f"Could not stop engine: {e}"
        return None
