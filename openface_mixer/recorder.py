"""The multitrack recorder's logic: which strips are armed, the tracks and files a take gets,
the take's folder, and the command line and status lines of openface-mixer-recorder (the
program that does the recording, engine/openface-mixer-recorder.c). No Qt.

A take is one WAV or FLAC file per armed strip, mono or stereo as the strip is, 24 bit at the
interface's sample rate, in a new folder of its own inside the recordings folder. Inputs are
recorded as they arrive, before the mixer (faders, mutes and pans don't change the files);
playback channels as programs play them. The mix outputs can't be recorded: the interface
mixes them itself and doesn't send them back to the computer.
"""
import re
import shutil
import subprocess
from collections import namedtuple
from pathlib import Path

from . import config
from .model import strip_channels, strip_key

BINARY = "openface-mixer-recorder"
DEFAULT_DIR = Path.home() / "Music" / "Openface"
KINDS = ("in", "play")
# The file formats, in menu order: key (ui.json's record_format, and the file's extension),
# name, and what the menu says about it. WAV is the one every build of the recorder writes.
FORMATS = (("wav", "WAV", "plays everywhere, up to 4 GB a file"),
           ("flac", "FLAC", "same audio in smaller files, no 4 GB limit"))

# kind: "in" or "play"; pcm: the driver's PCM channels (one or two); name: the strip's name;
# file: the file's name inside the take's folder
Track = namedtuple("Track", "key kind pcm name file")

STOP_TEXT = {
    "disk-full": "the disk is full",
    "rate-changed": "the sample rate changed",
    "size-limit": "a file reached the 4 GB a WAV file can hold",
    "write-error": "the files could not be written",
    "device-gone": "the interface's channels went away",
    "pipewire-gone": "PipeWire stopped",
}


def armed(st):
    return list(st["record_arm"])


def is_armed(st, key):
    return key in st["record_arm"]


def set_armed(st, key, on):
    keys = [k for k in st["record_arm"] if k != key]
    st["record_arm"] = keys + [key] if on else keys


def file_name(name):
    """A strip's name as a file name (without its extension): nothing a file system refuses, never
    hidden, never empty."""
    name = re.sub(r'[\x00-\x1f/\\:*?"<>|]+', "-", name).strip(" .")
    return name[:80].rstrip(" .") or "Track"


def file_names(names, fmt="wav"):
    """A file name for each strip name, in order; strips with the same name get " 2", " 3".
    fmt ("wav" or "flac") is the extension."""
    used, files = set(), []
    for name in names:
        base = file_name(name)
        candidate, n = base, 1
        while candidate.lower() in used:
            n += 1
            candidate = f"{base} {n}"
        used.add(candidate.lower())
        files.append(f"{candidate}.{fmt}")
    return files


def tracks(st, dev, mode, label, shown=lambda kind, c: True, fmt="wav"):
    """(tracks, unavailable): the take's tracks, inputs first, in strip order, and the names of
    armed strips that can't be recorded at this sample rate (the driver doesn't stream them).

    mode is the speed mode (1/2/4); label(kind, c, pair) gives a strip's shown name. A strip
    armed on a channel that has since become the right half of a linked pair is left out: its
    pair's strip decides. So is a strip that is hidden (shown(kind, c) false): what is recorded
    is what shows its R lit. fmt is the files' format."""
    found, unavailable = [], []
    for kind in KINDS:
        present = dev.channels(kind, mode)
        pcm = list(dev.pcm_channels(kind, mode))
        for c in present:
            if not is_armed(st, strip_key(kind, c)) or not shown(kind, c):
                continue
            if c % 2 == 1 and c - 1 in present and st["stereo"][kind][c // 2]:
                continue
            chans = strip_channels(st, kind, c) if c % 2 == 0 and c + 1 in present else [c]
            name = label(kind, c, len(chans) == 2)
            if all(ch in pcm for ch in chans):
                found.append((strip_key(kind, c), kind, tuple(pcm.index(ch) for ch in chans),
                              name))
            else:
                unavailable.append(name)
    files = file_names([t[3] for t in found], fmt)
    return [Track(*t, f) for t, f in zip(found, files)], unavailable


def take_dir(base, now):
    """The folder of a take started at `now` (a datetime) inside the recordings folder base:
    "2026-12-21 14-05", with " (2)", " (3)" for another take in the same minute."""
    stamp = now.strftime("%Y-%m-%d %H-%M")
    path, n = Path(base) / stamp, 1
    while path.exists():
        n += 1
        path = Path(base) / f"{stamp} ({n})"
    return path


def record_dir(ui):
    """The recordings folder from ui.json's dict."""
    path = ui.get("record_dir")
    return Path(path) if isinstance(path, str) and path else DEFAULT_DIR


_formats = {}


def formats(program=None):
    """The formats this build of the recorder writes, e.g. ("wav", "flac"): what it prints for
    --formats, asked once. A recorder that can't be asked writes WAV."""
    program = program or binary()
    if program is None:
        return ("wav",)
    if program not in _formats:
        try:
            out = subprocess.run([program, "--formats"], stdin=subprocess.DEVNULL,
                                 capture_output=True, text=True, timeout=5).stdout.split()
        except (OSError, ValueError, subprocess.SubprocessError):
            out = []
        known = [key for key, _name, _note in FORMATS if key in out]
        _formats[program] = tuple(known) if "wav" in known else ("wav",)
    return _formats[program]


def record_format(ui, available=("wav", "flac")):
    """The format from ui.json's dict: the chosen one if this recorder writes it, else WAV."""
    fmt = ui.get("record_format")
    return fmt if isinstance(fmt, str) and fmt in available and fmt != "wav" else "wav"


def format_name(fmt):
    return next((name for key, name, _note in FORMATS if key == fmt), fmt.upper())


def short_path(path):
    """A path as shown: the home folder as ~."""
    try:
        return "~/" + str(Path(path).relative_to(Path.home()))
    except ValueError:
        return str(path)


def nodes_file(dev):
    return config.device_dir(dev) / "audio-nodes"


def node_names(dev):
    """{"capture": name, "playback": name}: the interface's PipeWire nodes as the engine found
    them (it writes the device's audio-nodes file); a node PipeWire doesn't have is left out."""
    try:
        lines = nodes_file(dev).read_text().splitlines()
    except (OSError, ValueError):
        return {}
    nodes = {}
    for line in lines:
        kind, _, name = line.partition(" ")
        if kind in ("capture", "playback") and name.strip():
            nodes[kind] = name.strip()
    return nodes


def checkout_binary():
    """A checkout runs its own build, as the engine does (engine.Engine.checkout_binary)."""
    root = Path(__file__).resolve().parent.parent
    path = root / "engine" / BINARY
    return str(path) if (root / ".git").exists() and path.exists() else None


def binary():
    return checkout_binary() or shutil.which(BINARY)


def arguments(nodes, directory, take):
    """The recorder's arguments for a take's tracks."""
    args = ["--stdin", "--dir", str(directory)]
    for kind in ("capture", "playback"):
        if nodes.get(kind):
            args += [f"--{kind}-node", nodes[kind]]
    for t in take:
        args += ["--track", f"{t.kind}:{','.join(str(ch) for ch in t.pcm)}:{t.file}"]
    return args


def parse_line(line):
    """A line the recorder prints, as a tuple: ("started", rate), ("status", frames, bytes,
    lost), ("stopped", reason, frames, lost), ("missing", [(kind, pcm channel), ...]), or None
    for anything else."""
    words = line.split()
    try:
        if words[:1] == ["started"] and len(words) == 2:
            return "started", int(words[1])
        if words[:1] == ["status"] and len(words) == 4:
            return ("status",) + tuple(int(w) for w in words[1:])
        if words[:1] == ["stopped"] and len(words) == 4:
            return "stopped", words[1], int(words[2]), int(words[3])
        if words[:1] == ["missing"]:
            missing = []
            for w in words[1:]:
                kind, _, ch = w.partition(":")
                if kind in KINDS:
                    missing.append((kind, int(ch)))
            return "missing", missing
    except ValueError:
        pass
    return None


def missing_names(take, missing):
    """The names of the take's tracks that have a channel in `missing` (from parse_line)."""
    gone = set(missing)
    return [t.name for t in take if any((t.kind, ch) in gone for ch in t.pcm)]


def fmt_time(seconds):
    seconds = int(seconds)
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


def fmt_size(size):
    if size < 1000 ** 3:
        return f"{size / 1000 ** 2:.0f} MB"
    return f"{size / 1000 ** 3:.2f} GB"


def names_text(names, limit=4):
    """"Kick, Snare and 3 more"."""
    if len(names) <= limit:
        return ", ".join(names)
    return f"{', '.join(names[:limit - 1])} and {len(names) - limit + 1} more"
