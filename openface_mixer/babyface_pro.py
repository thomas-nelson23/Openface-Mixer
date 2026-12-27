"""Translate native Babyface Pro panel controls into Openface faders."""
import math

from . import control_room
from .model import FADER_MAX_DB, lin2db, submix_of


def follow_panel(st, changes, cue=None):
    """Apply (output pair, control, raw value) changes. OUT controls a master,
    MIX controls an input send into the hardware-selected output. Keep the
    visible submix selection, mutes and inactive speaker levels intact."""
    cr = control_room.control_room(st)
    main = cr["main"]
    changed = False
    for pair, control, raw in changes:
        if control_room.has_speaker_b(st):
            if pair == (main if cr["speaker_b"] else cr["main_b"]):
                continue
            if pair == cr["main_b"]:
                pair = main
        if control == 0:
            out = st["out"][pair]
            if out["mute"] or raw > 193:
                continue
            # Master step zero is off. The panel reaches -90 dB, below
            # the mouse taper. Preserve it exactly so the next click works.
            dim = cr["dim_db"] if pair == main and cr["dim"] else 0
            db = min(FADER_MAX_DB, (raw - 181) / 2 - dim) if raw else None
            if out["gain"] != db:
                out["gain"] = db
                changed = True
            continue

        # Do not save a temporary control-room override as a send.
        if pair == main:
            if cr["ext_in"] or cr["mono"]:
                continue
            if cue is not None:
                pair = cue
        if cr["talkback"] and pair in cr["phones"] + cr["talkback_dests"]:
            continue
        pair = submix_of(st, pair)
        src = control - 1
        optical = src == 4
        if st["stereo"]["in"][src // 2] != optical:
            # One mono crosspoint cannot describe a linked stereo strip.
            continue
        # The MIX wheel sets both sides equally. Undo the mono centre pan
        # attenuation, or use the direct stereo gain for AS 1/2.
        gain = raw / 8192 * (1 if optical else math.sqrt(2))
        db = min(FADER_MAX_DB, round(lin2db(gain), 2)) if raw else None
        for c in ([4, 5] if optical else [src]):
            send = st["sends"]["in"][c][pair]
            if send != [db, 0.0]:
                send[:] = [db, 0.0]
                changed = True
    return changed
