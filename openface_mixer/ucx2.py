"""RME Fireface UCX II over USB, in Class Compliant mode: channel layout and DSP registers.
Pure Python, no Qt.

Linux runs the UCX II only in Class Compliant (CC) mode, where its TotalMix FX DSP takes SysEx
register writes on its second USB MIDI port, the same transport as the Fireface 802 over USB
(engine/fireface_usb.c). Registers from oscmix (github.com/michaelforney/oscmix), whose main
device is the UCX II (wiki page "Protocol"); see docs/HARDWARE.md.

Registers: (channel << 6) | setting, channels 0-19 the inputs and 20-39 the outputs; the
mixer (0x4000 + 0x40 * output + source, playback from source 0x20) and output volumes are the
engine's. Clock and options sit at 0x3064-0x307b.

Channel layout (the same numbering for meters and the mixer):
  inputs   0-1 AN 1/2 (mic/line, 48V), 2-3 AN 3/4 (instrument/line), 4-7 AN 5-8, 8-9 S/PDIF,
           10-11 AES, 12-19 ADAT
  outputs  0-5 AN 1-6, 6-7 PH 7/8, 8-9 S/PDIF, 10-11 AES, 12-19 ADAT
  playback 0-19, named like the outputs
"""
from . import control_room
from . import fireface802 as ff802
from . import fx as fxmod
from .model import FADER_MAX_DB

N_IN = N_OUT = 20
N_ANALOG_IN = 8
N_LINE_OUT = 6                  # AN 1-6; 6/7 are the phones
SPDIF, AES, ADAT = 8, 10, 12
PHONES_PAIRS = (3,)             # PH 7/8
MIC_INPUTS = (0, 1)             # 48V, gain 0-75 dB
LEVEL_INPUTS = (2, 3, 4, 5, 6, 7)   # reference level, gain 0-24 dB
HIZ_INPUTS = (2, 3)
VOL_OFF = -650                  # an output volume register: 0.1 dB, and off at its lowest
AUTOSET_INPUTS = (0, 1, 2, 3)   # AN 1-4: Autoset lowers the gain before the input clips
MIC_GAIN_MAX_DB, LINE_GAIN_MAX_DB = 75.0, 24.0
OUT_CH = 20                     # register channel of output 0
USB_CARD_NAME = "Fireface UCX II"

IN_LEVELS = ("+13 dBu", "+19 dBu")
OUT_LEVELS = ("+4 dBu", "+13 dBu", "+19 dBu")     # AN 1-6
PHONES_LEVELS = ("Low", "High")                   # PH 7/8

# channel settings (register = channel << 6 | setting)
IN_MUTE, IN_STEREO, IN_PHASE, IN_GAIN = 0x00, 0x02, 0x07, 0x08
IN_48V_LEVEL, IN_AUTOSET, IN_HIZ = 0x09, 0x0A, 0x0B
OUT_BALANCE, OUT_MUTE, OUT_STEREO, OUT_PHASE, OUT_LEVEL = 0x01, 0x02, 0x04, 0x08, 0x09
# effects (low cut, EQ, dynamics, auto level, FX send/return, reverb, echo, room EQ): fx.py
FX = fxmod.MODELS["ucx2"]
REG_CLOCK, REG_WORD_SINGLE = 0x3064, 0x3067
REG_OPT_OUT_SPDIF, REG_SPDIF_PRO = 0x3078, 0x3079
REG_CC_MIX = 0x307B             # 0 = TotalMix (the DSP mixer); see docs/HARDWARE.md
VOL_MIN = -650

CLOCK_SOURCES = (               # (key, label, register value)
    ("internal", "Internal", 0),
    ("word", "Word Clock", 1),
    ("spdif", "S/PDIF", 2),
    ("aes", "AES", 3),
    ("optical", "Optical", 4),
)
STATUS_INPUTS = ()              # CC mode reports the clock setting and rate, not lock states
OPTION_ROWS = (                 # settings panel: (label, key, ((text, value), ...))
    ("Optical out", "opt_out", (("ADAT", "adat"), ("S/PDIF", "spdif"))),
    ("S/PDIF out", "spdif_pro", (("Consumer", False), ("Professional", True))),
)


def channels(kind, mode):
    """Channels present at speed mode 1/2/4: Class Compliant mode streams every channel at
    single speed, ADAT 1-4 at double speed and none at quad speed."""
    fixed = list(range(ADAT))
    return fixed if mode >= 4 else fixed + list(range(ADAT, ADAT + 8 // mode))


def chan_label(kind, c):
    if c >= ADAT:
        return f"A {c - ADAT + 1}"
    if c >= AES:
        return "AES " + "LR"[c - AES]
    if c >= SPDIF:
        return "SPDIF " + "LR"[c - SPDIF]
    if kind != "in" and c >= N_LINE_OUT:
        return f"PH {c + 1}"
    return f"AN {c + 1}"


def pair_label(kind, c):
    a = chan_label(kind, c)
    if a.startswith(("SPDIF", "AES")):
        return a.split()[0]
    return f"{a}/{chan_label(kind, c + 1).split()[1]}"


# ------------------------------------------------------------------ settings

def default_settings():
    return {
        "clock": "internal",
        "opt_out": "adat",
        "spdif_pro": False,
        "word_single": False,
        "in": {
            "phase": [False] * N_IN,
            "gain": [0.0] * N_ANALOG_IN,      # dB
            "p48": [False] * len(MIC_INPUTS),
            "level": [0] * len(LEVEL_INPUTS),  # index into IN_LEVELS
            "hiz": [False] * len(HIZ_INPUTS),
            "autoset": [False] * len(AUTOSET_INPUTS),
        },
        "out": {
            "phase": [False] * N_OUT,
            "level": [0] * (N_LINE_OUT + 2),   # OUT_LEVELS index for AN 1-6, PHONES_LEVELS for PH
        },
        "fx": fxmod.default_settings(FX),     # TotalMix FX effects (fx.py)
    }


def upgrade_settings(s):
    return ff802.upgrade_settings(s, default_settings(), FX)


def reg(ch, setting, value):
    return ff802.reg_cmd(ch << 6 | setting, value)


def gain_max(c):
    return MIC_GAIN_MAX_DB if c in MIC_INPUTS else LINE_GAIN_MAX_DB


def unit_register(slot):
    """The register behind a slot of ofm_shm.unit[] past the volumes: Autoset, then the gain."""
    is_gain, c = divmod(slot - N_OUT // 2, len(AUTOSET_INPUTS))
    return c << 6 | (IN_GAIN if is_gain else IN_AUTOSET)


def take_unit_changes(st, changes):
    """Put changes made on the unit into the mix. changes: {slot: value} as in ofm_shm.unit[]
    (engine/shm_layout.h), first each output pair's volume register, then Autoset and then
    the gain of AN 1-4. Returns whether the mix changed.

    Autoset lowers the gain when the input clips. The lower gain is kept, or the next connect
    would bring back the one that clipped.

    The volume the unit has is not always the pair's own level: Dim is part of it, and with
    Speaker B on, the Speaker B pair plays at the Main Out level. A pair that is muted, or silent
    because the other speakers play, keeps its level, and the unit goes back to silent."""
    cr = control_room.control_room(st)
    changed = False
    for slot, raw in changes.items():
        if slot >= N_OUT // 2:
            is_gain, c = divmod(slot - N_OUT // 2, len(AUTOSET_INPUTS))
            values = st["hw"]["in"]["gain" if is_gain else "autoset"]
            value = min(gain_max(c), raw / 10) if is_gain else bool(raw)
            pair = c // 2 * 2
            for i in (pair, pair + 1) if st["stereo"]["in"][c // 2] else (c,):
                changed |= values[i] != value
                values[i] = value
            continue
        pair = slot
        if control_room.has_speaker_b(st):
            if pair == (cr["main"] if cr["speaker_b"] else cr["main_b"]):
                continue
            if pair == cr["main_b"]:
                pair = cr["main"]
        out = st["out"][pair]
        if out["mute"]:
            continue
        tenths = raw - 0x10000 if raw & 0x8000 else raw
        dim = cr["dim_db"] if cr["dim"] and pair == cr["main"] else 0
        db = None if tenths <= VOL_OFF else min(FADER_MAX_DB, round(tenths / 10 - dim, 2))
        changed |= out["gain"] != db
        out["gain"] = db
    return changed


def usb_commands(s, st=None):
    """All register writes for settings s: the channel settings, the effects (fx.commands), and
    TotalMix's own mute and balance cleared and CC mix set to TotalMix so the DSP mixer is what
    is heard.

    The unit's own stereo flag of each input pair follows the pair's link in the mix, as in
    TotalMix, and is written before anything else. With it on, the unit links the pair's
    dynamics and Auto Level (both channels follow the louder one), and a write to either channel
    sets both: so a linked pair sends its left channel's gain, 48V, level, Hi-Z and Autoset to
    both channels, and the right one can't undo the left one's. The outputs have a stereo flag of
    their own, always on: Openface's outputs are pairs, and with it off the dynamics of an
    output would turn down each side by itself. The phase registers have no
    effect while a program controls the unit, so they stay off and apply_phase() inverts in the
    mixer (issue #90)."""
    i, o = s["in"], s["out"]

    def linked(c):
        return bool(st) and bool(st["stereo"]["in"][c // 2])

    def own(c):
        return c - 1 if c % 2 and linked(c) else c

    def value(values, inputs, c):
        return values[inputs.index(own(c))] if own(c) in inputs else values[inputs.index(c)]

    cmds = [reg(c, IN_STEREO, int(linked(c))) for c in range(N_IN)]
    cmds += [reg(OUT_CH + c, OUT_STEREO, 1) for c in range(N_OUT)]
    for c in range(N_IN):
        cmds.append(reg(c, IN_PHASE, 0))
    for c in range(N_ANALOG_IN):
        gain = i["gain"][own(c)]
        cmds.append(reg(c, IN_GAIN, round(max(0.0, min(gain_max(c), gain)) * 10)))
    for c in MIC_INPUTS:
        cmds.append(reg(c, IN_48V_LEVEL, value(i["p48"], MIC_INPUTS, c)))
    for c in LEVEL_INPUTS:
        cmds.append(reg(c, IN_48V_LEVEL, value(i["level"], LEVEL_INPUTS, c)))
    for c in HIZ_INPUTS:
        cmds.append(reg(c, IN_HIZ, value(i["hiz"], HIZ_INPUTS, c)))
    for c in AUTOSET_INPUTS:
        cmds.append(reg(c, IN_AUTOSET, value(i["autoset"], AUTOSET_INPUTS, c)))
    for c in range(N_OUT):
        cmds.append(reg(OUT_CH + c, OUT_PHASE, 0))
    for c in range(N_LINE_OUT + 2):
        cmds.append(reg(OUT_CH + c, OUT_LEVEL, o["level"][c]))

    for c in range(N_IN):
        # input 1's mute is register 0 = 0, and a 0 word is an empty slot to the engine: every
        # word here carries the parity bit the engine puts on the wire anyway, so none is 0
        cmds.append(ff802.with_parity(reg(c, IN_MUTE, 0)))
    for c in range(N_OUT):
        cmds += [reg(OUT_CH + c, OUT_MUTE, 0), reg(OUT_CH + c, OUT_BALANCE, 0)]
    clock = dict((k, v) for k, _, v in CLOCK_SOURCES).get(s["clock"], 0)
    cmds += [
        ff802.reg_cmd(REG_CC_MIX, 0),
        ff802.reg_cmd(REG_CLOCK, clock),
        ff802.reg_cmd(REG_WORD_SINGLE, s["word_single"]),
        ff802.reg_cmd(REG_OPT_OUT_SPDIF, s["opt_out"] == "spdif"),
        ff802.reg_cmd(REG_SPDIF_PRO, s["spdif_pro"]),
    ]
    return cmds + fxmod.commands(s["fx"], FX, st, usb=True)


def apply_phase(s, gains, n_src):
    """Phase invert, in place in the gain matrix (out-major, n_src sources a row, the inputs
    first): a negative gain inverts a crosspoint. An inverted input is inverted in every mix, an
    inverted output takes everything the mixer sends it inverted."""
    for o in range(N_OUT):
        row = o * n_src
        if s["out"]["phase"][o]:
            for k in range(row, row + n_src):
                gains[k] = -gains[k]
        for c in range(N_IN):
            if s["in"]["phase"][c]:
                gains[row + c] = -gains[row + c]


def decode_usb_status(word):
    return ff802.decode_usb_status(word, CLOCK_SOURCES)


def channel_has_settings(kind, c):
    return kind in ("in", "out")      # phase invert on every channel


def channel_settings_active(s, kind, c):
    if kind == "in":
        i = s["in"]
        return bool(i["phase"][c] or (c < N_ANALOG_IN and i["gain"][c]) or
                    (c in MIC_INPUTS and i["p48"][MIC_INPUTS.index(c)]) or
                    (c in HIZ_INPUTS and i["hiz"][HIZ_INPUTS.index(c)]) or
                    (c in AUTOSET_INPUTS and i["autoset"][AUTOSET_INPUTS.index(c)]))
    return bool(s["out"]["phase"][c])
