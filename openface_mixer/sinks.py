"""Named full-duplex desktop audio devices. No Qt.

Endpoint mappings are written to sinks.conf for the engine to expose as PipeWire devices linked
to the selected physical interface playback and capture channels.
"""
import re
import uuid

from .model import FADER_MAX_DB, FADER_MIN_DB, N_IN, N_PLAY, db2lin, is_index, is_num

KINDS = ("sink", "source")
MAX = 32                # maximum stored legacy sink/source names
MAX_DESKTOP_PAIRS = 32  # limit for the legacy aggregate sink selection
MAX_DESKTOP_SOURCES = 32
MAX_CAPTURE_CHANNELS = 32
MAX_DESKTOP_ENDPOINTS = 16
NAME_MAX = 60
DESC_BYTES = 95         # what the engine takes (struct pw_node_cfg's desc, without the NUL)
PREFIX = "ofm:"
SINK_NAME = "openface_mixer_playback"      # SINK_NAME in the engine: the playback sink's node
LAYOUTS = {
    "Mono": ("mono", 1),
    "Stereo": ("stereo", 1),
    "Quad": ("quad", 2),
    "5.1": ("5.1", 3),
    "6.0 Front": ("6.0-front", 3),
    "7.1": ("7.1", 4),
    "Cube": ("cube", 4),
}
LAYOUT_NAMES = {layout: name for name, (layout, _pairs) in LAYOUTS.items()}
NODE_NAME = re.compile(r"[A-Za-z0-9_.-]{1,48}")  # what the engine takes as a node name
NO_OUTPUT = "none"      # an input-only device: a microphone for the desktop, no playback
LAYOUT_PAIR_LABELS = {
    "mono": ("Mono",),
    "stereo": ("Front L / Front R",),
    "quad": ("Front L / Front R", "Rear L / Rear R"),
    "5.1": ("Front L / Front R", "Center / LFE", "Side L / Side R"),
    "6.0-front": ("Front L / Front R", "Front-center L / Front-center R",
                  "Side L / Side R"),
    "7.1": ("Front L / Front R", "Center / LFE", "Rear L / Rear R",
            "Side L / Side R"),
    "cube": ("Front L / Front R", "Rear L / Rear R", "Top-front L / Top-front R",
             "Top-rear L / Top-rear R"),
}


def kind_of(entry):
    """The mixer kind a sink feeds ("play") or a source records ("in")."""
    return "play" if entry["kind"] == "sink" else "in"


def channels(entry):
    return [entry["ch"], entry["ch"] + 1] if entry["stereo"] else [entry["ch"]]


def description(name):
    """What desktop audio tools show: "ofm:Music" for "Music"."""
    return name if name.startswith(PREFIX) else f"{PREFIX}{name}"


def clean_name(text):
    """A name as typed, made fit for the engine: no quotes or backslashes, no control
    characters, one space between words, and short enough."""
    name = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", re.sub(r'["\\]', "", text)).split())
    name = name[:NAME_MAX]
    while len(description(name).encode()) > DESC_BYTES:
        name = name[:-1].rstrip()
    return name


def engine_name(dev):
    """The interface as the engine names it in the playback sink ("Fireface 802 USB")."""
    return (dev.name.replace("RME ", "").replace("HDSPe ", "")
            .replace(" (USB)", " USB").replace(" (FireWire)", " FireWire"))


def default_pair(dev):
    """The playback pair the driver's first two channels feed: the playback sink's."""
    return dev.pcm_channels("play", 1)[0]


def default_list(dev):
    name = "Openface Mixer Playback" + ("" if dev.key == "digiface" else
                                        f" ({engine_name(dev)})")
    return [{"kind": "sink", "ch": default_pair(dev), "stereo": True, "name": name,
             "primary": True}]


def playback_pairs(dev, mode=1):
    """The interface's stereo playback ports as mixer-channel starts, in PipeWire order."""
    pcm = dev.pcm_channels("play", mode)
    return [pcm[i] for i in range(0, len(pcm) - 1, 2)
            if pcm[i + 1] == pcm[i] + 1]


def checked_playback_ports(channels, dev):
    """Selected stereo playback ports in device order, capped to the sink node's channel limit."""
    if isinstance(channels, int) and not isinstance(channels, bool):
        channels = [channels]   # accept the former single-selection setting
    if not isinstance(channels, list):
        return []
    selected = {ch for ch in channels if isinstance(ch, int) and not isinstance(ch, bool)}
    return [ch for ch in playback_pairs(dev) if ch in selected][:MAX_DESKTOP_PAIRS]


def is_mono(endpoint):
    return endpoint.get("layout") == "mono"


def endpoint_channels(endpoint):
    """The interface playback channels a device's output uses: its single channel when mono,
    both channels of each pair otherwise, none for an input-only device."""
    if is_mono(endpoint):
        return tuple(endpoint["pairs"])
    return tuple(ch for pair in endpoint["pairs"] for ch in (pair, pair + 1))


def output_choices(dev, layout):
    """What one speaker of this layout can be set to: any playback channel when mono, a stereo
    pair (its first channel) otherwise."""
    if layout == "mono":
        return list(dev.pcm_channels("play", 1))
    return playback_pairs(dev)


def output_label(dev, layout, ch):
    return dev.chan_label("play", ch, 1) if layout == "mono" else dev.pair_label("play", ch, 1)


def input_label(dev, port):
    return (dev.pair_label("in", port["ch"], 1) if port["stereo"] else
            dev.chan_label("in", port["ch"], 1))


def new_endpoint(name, layout, pairs, enabled=True, inputs=None):
    """A desktop device with a stable identifier independent of its display name."""
    return {"id": uuid.uuid4().hex[:16], "name": clean_name(name), "layout": layout,
            "pairs": list(pairs), "enabled": enabled, "inputs": list(inputs or [])}


def checked_endpoints(endpoints, dev):
    """Valid per-interface duplex desktop devices, in saved order."""
    if not isinstance(endpoints, list):
        return []
    result, ids, assigned, capture_ids, nodes = [], set(), set(), set(), set()
    for endpoint in endpoints[:MAX_DESKTOP_ENDPOINTS]:
        if not isinstance(endpoint, dict):
            continue
        identity, name, layout = endpoint.get("id"), endpoint.get("name"), endpoint.get("layout")
        if (not isinstance(identity, str) or not re.fullmatch(r"[a-zA-Z0-9_]{1,32}", identity)
                or identity in ids or not isinstance(name, str) or not isinstance(layout, str)
                or (layout not in LAYOUT_NAMES and layout != NO_OUTPUT)
                or not isinstance(endpoint.get("enabled"), bool)):
            continue
        name = clean_name(name)
        if not name:
            continue
        code, count = (layout, 0) if layout == NO_OUTPUT else LAYOUTS[LAYOUT_NAMES[layout]]
        pairs = endpoint.get("pairs")
        if not isinstance(pairs, list) or len(pairs) != count:
            continue
        available = set(output_choices(dev, code))
        if (any(not isinstance(ch, int) or isinstance(ch, bool) or ch not in available
                for ch in pairs) or len(set(pairs)) != count):
            continue
        used = set(endpoint_channels({"layout": code, "pairs": pairs}))
        if endpoint["enabled"] and assigned.intersection(used):
            continue
        remaining_inputs = MAX_DESKTOP_SOURCES - len(capture_ids)
        inputs = checked_capture_ports(endpoint.get("inputs", []), dev, capture_ids)
        inputs = inputs[:remaining_inputs]
        if code == NO_OUTPUT and not inputs:
            continue        # an input-only device with no inputs left is nothing at all
        if endpoint["enabled"]:
            assigned.update(used)
        capture_ids.update(capture_identity(port) for port in inputs)
        ids.add(identity)
        checked_endpoint = {"id": identity, "name": name, "layout": code, "pairs": list(pairs),
                            "enabled": endpoint["enabled"], "inputs": inputs}
        node = endpoint.get("node")     # the node name of the sink this device once was
        if isinstance(node, str) and NODE_NAME.fullmatch(node) and node not in nodes:
            nodes.add(node)
            checked_endpoint["node"] = node
        result.append(checked_endpoint)
    return result


def strip_of(endpoint, stereo):
    """The key of the strip a device shares its name with: a Mono or Stereo output with no
    inputs, or an input-only device with one input, on exactly one strip (as st["stereo"]
    links them). None for any other device."""
    inputs = endpoint["inputs"]
    if endpoint["layout"] in ("mono", "stereo") and not inputs:
        kind, chans = "play", list(endpoint_channels(endpoint))
    elif endpoint["layout"] == NO_OUTPUT and len(inputs) == 1:
        kind, chans = "in", channels(inputs[0])
    else:
        return None
    first = chans[0]
    one = ([first, first + 1] if first % 2 == 0 else None) if stereo[kind][first // 2] else [first]
    return f"{kind}:{first}" if chans == one else None


def active_playback_pairs(endpoints):
    """The unique hardware pairs used by enabled desktop playback endpoints (for a mono
    device, the pair its channel is in)."""
    if not isinstance(endpoints, list):
        return []
    return sorted({ch - ch % 2 if is_mono(endpoint) else ch for endpoint in endpoints
                   if endpoint["enabled"] for ch in endpoint["pairs"]})


def active_capture_ports(endpoints):
    """Selected input channels from enabled devices, preserving endpoint order."""
    if not isinstance(endpoints, list):
        return []
    return [port for endpoint in endpoints if endpoint["enabled"]
            for port in endpoint.get("inputs", [])]


def playback_node_name(endpoint, dev):
    """The device's PipeWire node name. A device carried over from an older version keeps the
    name its sink had ("node"), so the desktop still has it as the chosen output."""
    return endpoint.get("node") or f"ofm_sink_{endpoint['id']}_{dev.key}"


def migrate_sinks(lst, dev):
    """The desktop devices for a mix saved before there were any: one stereo output for each
    sink of st["sinks"] and one input-only device for each source, with their names. For a
    mix that never had the list, that is the one playback sink every interface had."""
    endpoints = []
    stereo_pairs = set(playback_pairs(dev))
    for entry in checked(lst, dev):
        ch = entry["ch"]
        if entry["kind"] == "sink":
            if ch not in stereo_pairs:
                continue
            endpoint = new_endpoint(entry["name"], "stereo", [ch])
            endpoint["id"] = f"sink_{ch + 1}"
            endpoint["node"] = node_name(dev, entry)
        else:
            endpoint = new_endpoint(entry["name"], NO_OUTPUT, [],
                                    inputs=[{"ch": ch, "stereo": entry["stereo"]}])
            endpoint["id"] = f"source_{ch + 1}{'s' if entry['stereo'] else ''}"
        endpoints.append(endpoint)
    return endpoints


def migrate_playback(channels, dev):
    """Convert the former flat selection to endpoints without dropping selected pairs."""
    selected = checked_playback_ports(channels, dev)
    if not selected:
        return []
    endpoints = []
    legacy_layouts = {1: "stereo", 2: "quad", 3: "6.0-front", 4: "cube"}
    for offset in range(0, len(selected), 4):
        group = selected[offset:offset + 4]
        layout = legacy_layouts[len(group)]
        name = ("Openface Mixer Playback" if offset == 0 else
                f"Openface Mixer Playback {offset // 4 + 1}")
        endpoint = new_endpoint(name, layout, group)
        endpoint["id"] = f"legacy_{offset // 4}"
        endpoints.append(endpoint)
    return endpoints


def capture_choices(dev):
    """Available mono channels and stereo pairs, in the driver's PCM order."""
    pcm = dev.pcm_channels("in", 1)
    mono = [(ch, False) for ch in pcm]
    stereo = [(pcm[i], True) for i in range(0, len(pcm) - 1, 2)
              if pcm[i] % 2 == 0 and pcm[i + 1] == pcm[i] + 1]
    return mono, stereo


def checked_capture_ports(ports, dev, used_ids=None):
    """Selected capture devices in stable identity order; sources may be shared."""
    if not isinstance(ports, list):
        return []
    mono, stereo = capture_choices(dev)
    choices = set(mono + stereo)
    selected = {}
    occupied = used_ids if used_ids is not None else set()
    for port in ports:
        if not isinstance(port, dict):
            continue
        ch, paired = port.get("ch"), port.get("stereo")
        if not is_index(ch, N_IN) or not isinstance(paired, bool) or (ch, paired) not in choices:
            continue
        identity = port.get("id", capture_slot(ch, paired))
        if not is_index(identity, N_IN * 2) or bool(identity % 2) != paired:
            continue
        if (identity // 2, paired) not in choices or identity in selected:
            continue
        if identity in occupied:
            identity = next((candidate for candidate in order_capture_slots(choices, paired)
                             if candidate not in occupied and candidate not in selected), None)
            if identity is None:
                continue
        item = {"ch": ch, "stereo": paired}
        if identity != capture_slot(ch, paired):
            item["id"] = identity
        selected[identity] = item
    order = [capture_slot(ch, paired) for ch, paired in mono + stereo]
    return [selected[identity] for identity in order if identity in selected][:MAX_DESKTOP_SOURCES]


def order_capture_slots(choices, stereo):
    """Available gain identities for one capture width, in channel order."""
    return [capture_slot(ch, paired) for ch, paired in choices if paired == stereo]


def capture_slot(ch, stereo):
    return ch * 2 + int(stereo)


def capture_identity(port):
    return port.get("id", capture_slot(port["ch"], port["stereo"]))


def checked_capture_levels(levels):
    if not isinstance(levels, dict):
        return {}
    return {key: value for key, value in levels.items()
            if isinstance(key, str) and key.isascii() and key.isdigit()
            and len(key) <= len(str(N_IN * 2 - 1))
            and str(int(key)) == key and int(key) < N_IN * 2
            and (value is None or (is_num(value) and FADER_MIN_DB <= value <= FADER_MAX_DB))}


def capture_levels_text(dev, endpoints, levels):
    lines = ["# Desktop recording gains. Written by Openface Mixer."]
    ports = (active_capture_ports(endpoints) if endpoints and
             isinstance(endpoints[0], dict) and "inputs" in endpoints[0]
             else checked_capture_ports(endpoints, dev))
    for port in ports:
        slot = capture_identity(port)
        entry = {"kind": "source", **port}
        gain = db2lin(levels.get(str(slot), 0.0))
        lines.append(f"{node_name(dev, entry)} {slot} {gain:.9g}")
    return "\n".join(lines) + "\n"


def node_name(dev, entry):
    """The PipeWire node name, which the desktop remembers its choices by: it follows the
    device identity, not its current source or display name."""
    key = "" if dev.key == "digiface" else f"_{dev.key}"
    if entry["kind"] == "sink" and entry["ch"] == default_pair(dev):
        return SINK_NAME + key
    if entry["kind"] == "source":
        identity = capture_identity(entry)
        ch = identity // 2
        where = "_".join(str(c + 1) for c in channels({"ch": ch, "stereo": entry["stereo"]}))
        return f"ofm{key}_in_{where}"
    else:
        where = "_".join(str(c + 1) for c in channels(entry))
    return f"openface_mixer{key}_play_{where}"


def pcm_map(dev, entry):
    """The entry's PCM channels at 1x, 2x and 4x speed: [(left, right)], -1 for none (the
    right of a mono source, or both where the interface lacks one of its channels)."""
    out = []
    for mode in (1, 2, 4):
        pcm = dev.pcm_channels(kind_of(entry), mode)
        chans = channels(entry)
        if all(c in pcm for c in chans):
            idx = [pcm.index(c) for c in chans]
            out.append((idx[0], idx[1] if len(idx) > 1 else -1))
        else:
            out.append((-1, -1))
    return out


def find(lst, kind, chans):
    """The index of the entry of this kind on any of these channels, or None."""
    return next((i for i, e in enumerate(lst)
                 if e["kind"] == kind and set(channels(e)) & set(chans)), None)


def checked(lst, dev):
    """st["sinks"] as read from a file. Not a list: the default. An entry that is damaged, on
    channels the interface never has, or on a channel an earlier one has is left out."""
    if not isinstance(lst, list):
        return default_list(dev)
    out = []
    for e in lst:
        if not isinstance(e, dict) or len(out) == MAX:
            continue
        kind, ch, stereo = e.get("kind"), e.get("ch"), e.get("stereo")
        name = clean_name(e["name"]) if isinstance(e.get("name"), str) else ""
        n = N_PLAY if kind == "sink" else N_IN
        if (kind not in KINDS or not isinstance(stereo, bool) or not name
                or (kind == "sink" and not stereo) or not is_index(ch, n)
                or (stereo and (ch % 2 or ch + 1 >= n))):
            continue
        is_primary = kind == "sink" and ch == default_pair(dev)
        entry = {"kind": kind, "ch": ch, "stereo": stereo, "name": name}
        if is_primary:
            entry["primary"] = True
        if pcm_map(dev, entry) == [(-1, -1)] * 3 or find(out, kind, channels(entry)) is not None:
            continue
        out.append(entry)
    return out


def file_text(lst, dev, playback_ports=None, capture_ports=None, desktop_endpoints=None):
    """Port definitions for the desktop devices and their input/output routes."""
    if desktop_endpoints is None:
        playback_ports = checked_playback_ports(playback_ports, dev)
    else:
        desktop_endpoints = checked_endpoints(desktop_endpoints, dev)
    configured = {e["ch"]: e for e in checked(lst, dev) if e["kind"] == "sink"}
    lines = ["# The desktop sinks and sources of Openface Mixer's engine. Written by the app:"
             " change them there."]
    if desktop_endpoints is not None:
        for endpoint in desktop_endpoints:
            if not endpoint["enabled"]:
                continue
            values = []
            for ch in endpoint["pairs"]:
                if is_mono(endpoint):
                    e = {"kind": "sink", "ch": ch, "stereo": False, "name": endpoint["name"]}
                else:
                    e = configured.get(ch) or {"kind": "sink", "ch": ch, "stereo": True,
                                                "name": dev.pair_label("play", ch, 1)}
                values.extend(str(value) for pair in pcm_map(dev, e) for value in pair)
            node = playback_node_name(endpoint, dev)
            if endpoint["layout"] == NO_OUTPUT:     # the engine makes only its source
                lines.append(f"duplex-device {node} {NO_OUTPUT} 0 {endpoint['name']}")
            else:
                lines.append(f"sink-device {node} {endpoint['layout']} "
                             f"{' '.join(values)} {endpoint['name']}")
            for port in endpoint["inputs"]:
                # the label is the interface input itself; the identity (the node name and gain
                # slot) is another channel's when two devices record the same input
                entry = {"kind": "source", **port, "name": clean_name(
                    f"{endpoint['name']} Input {input_label(dev, port)}")}
                pcm = " ".join(f"{a} {b}" for a, b in pcm_map(dev, entry))
                lines.append(f"source-device {playback_node_name(endpoint, dev)} "
                             f"{node_name(dev, entry)} {pcm} {description(entry['name'])}")
    else:
        for ch in playback_ports:
            e = configured.get(ch)
            if e is None:
                label = dev.pair_label("play", ch, 1)
                e = {"kind": "sink", "ch": ch, "stereo": True,
                     "name": "Openface Mixer Playback" if ch == default_pair(dev) else label}
            pcm = " ".join(f"{a} {b}" for a, b in pcm_map(dev, e))
            lines.append(f"sink-unlinked {node_name(dev, e)} {pcm} {description(e['name'])}")
    for port in checked_capture_ports(capture_ports, dev):
        identity, stereo = capture_identity(port), port["stereo"]
        ch = identity // 2
        label = dev.pair_label("in", ch, 1) if stereo else dev.chan_label("in", ch, 1)
        e = {"kind": "source", **port, "name": clean_name(
            f"{engine_name(dev)} Input {label}")}
        pcm = " ".join(f"{a} {b}" for a, b in pcm_map(dev, e))
        lines.append(f"source {node_name(dev, e)} {pcm} {description(e['name'])}")
    return "\n".join(lines) + "\n"
