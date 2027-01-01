# Architecture

Openface Mixer is two programs that share one block of memory. All mixing happens in the
interface's own DSP; the computer only tells it what to do. The Digiface USB, Babyface series, Fireface 802,
UCX II, UFX, UFX II, UFX III, UFX+, 800 and 400, and HDSPe RayDAT, AIO, AIO Pro and AES use the same
mix model and GUI; what differs is described by a device (`openface_mixer/devices.py`) in the
GUI and a backend (`engine/backend.h`) in the engine. Each device has its own engine process,
shared memory and config files, so several can run at once.

```
 Python GUI (openface_mixer/) ──amixer──▶ ALSA controls (clock, formats)
        │ gains, output faders      ▲ peak meters, status
        ▼                           │
 /dev/shm/openface-mixer-<uid>   (struct ofm_shm, engine/shm_layout.h)
        │                           ▲
        ▼                           │
 openface-mixer-engine (C) ──libusb, interface 1──▶ Digiface DSP mixer (2048 nodes, output faders)
        │                  ◀──level meters (EP 0x84)──
```

## Engine (`engine/openface-mixer-engine.c`)

`--device KEY` (`digiface`, the default; `babyface`, `babyfacepro`, `ff802`, `ufxfw`, `ff802usb`, `ucx2`, `ufx`, `ufx2`,
`ufx3`, `ufxplus`, `ff800`, `ff400`, `raydat`, `aio`, `aiopro` or `aes`) picks the backend:
`backend_digiface.c` on top of `digiface_usb.c` (libusb), `babyface.c` (direct USB
or `babyface_hwdep.c` with snd-fireface-uc), `babyface_pro.c` (ALSA controls), the 802 and UFX ("latter" protocol)
or the 800/400 ("former" protocol, one backend with a model table) in `fireface_fw.c` (FireWire
transactions through `/dev/fw*`), the 802, UCX II, UFX, UFX II, UFX III or UFX+ over USB in
`fireface_usb.c` (SysEx through the ALSA sequencer, `/dev/snd/seq`; one backend with a model
table), or `hdspe.c` for the HDSPe cards (snd-hdspm's or snd-hdspe's `Mixer` control and hwdep
meters in `/dev/snd`; one backend, the cards differ only in name and channel count). The rest
of the engine is the same for all of them.

- A 20 ms main-loop timer (`hw_tick`) opens the device and sends only the changed crosspoints,
  output faders and (Firefaces) device settings (protocols in [HARDWARE.md](HARDWARE.md)). It retries every second while the device is missing or not
  accessible, and reports why in `hw_state`.
- Every 500 ms it reads the device status: the sample rate goes to the GUI (which adapts the
  channel count to 1x/2x/4x speed), and if the driver has reset the mixer (replug, resume) the
  whole mix is restored.
- A meter thread reads the device's levels and raises the shared-memory peaks: every 10 ms
  on the Digiface and Babyface series (`meter_us`; 20 or 30 ms on the others) while a GUI reads them, which the engine
  sees by the `gui_heartbeat` word the GUI counts up with every meter read. Half a second after
  the last read it drops to `meter_idle_us`, once a second, only so that `hw_levels` stays
  true (the USB Firefaces ten times a second: their meter request also keeps the device's
  MIDI port awake). The first read of a GUI that comes back wakes the thread at the next tick.
- Each named Desktop Audio device has a playback layout (Mono, Stereo … Cube, or `none` for an
  input-only device) with its output channels, and capture inputs. The Desktop Audio tab edits
  them in place as cards, outputs and inputs in two lists. Each device exposes an `Audio/Sink`
  and an `Audio/Source` node for the directions it has. A separate internal filter connects
  both to the interface. The app writes `sink-device` (or, for an input-only device,
  `duplex-device NAME none 0`) and `source-device` records for each enabled endpoint in
  `sinks.conf`; a mono `sink-device` has one channel and `-1` for its right PCM channels.
  Disabled devices retain their assignments but create no input or output ports.
  Desktop Audio descriptions and ports are prefixed with the engine's device key (for example,
  `ufx3:`); only one physical unit per key is supported, so same-model instance suffixes are not
  used.
- Each sink's monitor ports route through the internal filter to the assigned RME PCM playback
  channels, and each source receives hardware capture (not DSP submixes) through that filter.
  A source supports at most 32 input channels. The PipeWire
  process callback applies independent recording gain to each selected capture source. Gain
  updates use shared memory without rebuilding nodes; `capture-levels.conf` saves them for an
  engine started without the GUI. The engine remaps hardware links at each sample rate and
  reconnects after PipeWire or the interface returns. Ports remain visible but unlinked when
  their selected channels are unavailable. Applications connect manually to the device ports.
  A changed selection rebuilds the routing filter and drops its application links; PipeWire
  restarts also remove them.
- It runs as a systemd **user service**: `openface-mixer-engine` for the Digiface,
  `openface-mixer-engine@KEY` (`@ff802`, `@raydat` and so on) for the others. The GUI starts the
  engine for the selected device when the app opens. After exit the engine stays, holding the
  interface's mix and the Desktop Audio devices, with or without streams or PipeWire; only an
  engine that never found its interface and has no desktop ports assigned is asked to leave
  (it waits for external playback links to disappear first). The GUI enables the device's
  user service at login once it has seen the interface, or when Desktop Audio devices are
  enabled, and never disables it; installation restarts the engines that run or are enabled
  and enables those with saved Desktop Audio devices.
  The units are ordered after PipeWire (`After=`)
  but neither require nor start it. At startup the engine loads the
  device's `matrix.bin` (gain matrix, output gains and device settings), which the GUI keeps up
  to date; files from before the 94-channel layout are expanded into place. A file it does not
  recognise (another format, cut short, or with anything left over) is ignored as a whole
  (`matrix_file.c`): the engine logs that and starts with the default routing, playback n to
  output n, as on a fresh install. On every interface but the Digiface that default has all
  outputs off, because what they were set to before is not known. When it exits, the interface keeps mixing with the last mix.
- One engine runs per device and user: it holds a lock (`flock`) on the device's shared-memory
  file for as long as it lives, so the kernel drops the lock however the engine ends. A second
  engine waits a second for the first to go, then says so in one line and exits with status 3,
  which the units list under `RestartPreventExitStatus`.
- PipeWire is optional to the hardware mixer. If it is running, the engine creates the selected
  virtual playback device and links its channels to the corresponding RME playback ports.
- The Fireface 802 can't report its DSP state, so on every (re)connect the engine sends the whole
  mix and all settings, about 3,700 transactions, 10 ms of them per tick so the meters and the
  heartbeat keep running (over USB, the same as register writes, spread over the ticks the MIDI
  output buffer needs). The 800 takes its mixer as one block write
  per output, so a full send is about 60 transactions.

## Recorder (`engine/openface-mixer-recorder.c`)

Recording is a program of its own, started by the GUI for one take and gone when the take
ends. Nothing it does (a slow or full disk, a crash) can reach the engine or the mix.

- The engine tells it where the audio is: whenever the interface's PipeWire nodes appear,
  change or go, `publish_nodes()` rewrites the device's `audio-nodes` file (`capture NAME`,
  `playback NAME`). The engine already finds these nodes for Desktop Audio, by name prefix,
  ALSA card or FireWire GUID depending on the backend; the recorder is given the names.
- The GUI (`recorder.py`, no Qt; `record_controls.py`) turns the armed strips into tracks:
  `--track in:3:Kick.wav`, `--track play:0,1:DAW.wav`, with the driver's PCM channel numbers
  (`Device.pcm_channels()`), into a new dated folder. `state["record_arm"]` holds the armed
  strip keys per interface; it is not part of a mix or a preset. The recordings folder, the
  file format and whether the recorder is shown are in `ui.json`.
- The recorder is a PipeWire filter with one input port per channel. It links them itself to
  the capture node's `capture_AUXn` ports and, for playback channels, to the playback node's
  `monitor_AUXn` ports (`FL`/`FR` in a stereo profile). If a port is missing after three
  seconds it prints `missing ...` and records nothing.
- The audio thread only copies samples into a ring buffer (about 2.7 s at 48 kHz); a writer
  thread converts to 24 bit and writes one WAV file per track. It takes every port's buffer in
  every cycle, also before the take has started: a buffer left waiting stalls the port on
  PipeWire 1.0. Frames that find the ring full are counted and reported, never waited for.
- A track whose file name ends in `.flac` is encoded with libFLAC (level 5) in the writer
  thread, the others are WAV; one take can hold both. FLAC is a build option: the Makefile
  defines `HAVE_FLAC` when `pkg-config` finds `flac`, so a machine without the headers still
  builds a recorder (an in-app update can't install packages), and builds it again when the
  libFLAC version changes (`engine/.recorder-flac`). The library is loaded with `dlopen`, so one
  that has gone takes only FLAC with it. `--formats` prints what can be written, and the GUI
  offers FLAC only then.
- Samples are scaled by 2^23, as PipeWire does the other way: the files hold the interface's own
  24-bit samples.
- Every file's header gets the length so far every second, so a take that is cut off still
  opens. At the end every file is completed before the first is synced to disk, and an error
  there becomes the reason in `stopped`. Files are created with `O_EXCL`: nothing is
  overwritten.
- It reports on stdout (`started RATE`, `status FRAMES BYTES LOST` twice a second,
  `stopped REASON FRAMES LOST`) and stops on `stop` or end of file on stdin (the GUI going
  away ends the take cleanly), on a signal, when a link disappears (unplugged, another
  profile), when the rate changes, when less than 64 MB is free, or at the WAV size limit.

### True-peak meter

The interface reports sample peaks and RMS; a true peak needs the audio. With `--meter in:0-33
--meter play:0-33` instead of tracks, the same program writes no files: its second thread
oversamples every channel to at least 176.4 kHz (`engine/true_peak.h`: four times at 48 kHz, not
at all at 192 kHz) and prints a `levels` line 50 times a second. A channel PipeWire doesn't have
is reported as `missing` and reads 0.

Two things keep it to the level at the interface. It follows the volume PipeWire applies to the
device (the monitor ports come before it, the capture ports after it), and it leaves out the
first moment after the start, after a change of that volume and after lost frames, where a jump
in the signal would read as a peak.

`true_peak.py` runs it only while the meters are set to *True peak* and the window is shown, for
the channels that have a strip (it restarts when those change). When the program ends by itself,
as after a sample rate change, it is started again (after 3 s, at most every 30 s). `true_peak.py`
also maps the levels back to channels. The rest of the meter data still comes from the
engine: a strip without a true peak (every output) shows its sample peak. The OSC remote and
the dynamics panel always use sample peaks.

## Shared memory (`engine/shm_layout.h`)

One `struct ofm_shm` per user and device at `/dev/shm/openface-mixer-<uid>` (Digiface) or
`/dev/shm/openface-mixer-<device>-<uid>`. It has room for 94 inputs, 94 playback channels and 94
outputs, enough for the UFX III; source k is input k below 94 and playback k − 94 above. The
Digiface uses inputs 0–31, playback 0–33 and outputs 0–33; the 802 inputs 0–31 (30/31 its FX
returns), playback 0–29 and outputs 0–29; the 800 inputs, playback and outputs 0–27; the 400 and
the AES 0–17 and 0–15; the UCX II 0–19; the UFX and UFX II 0–29; the UFX III 0–93; the AIO
the card's own numbers up to 19.

| Field | Writer | Meaning |
| --- | --- | --- |
| header (64 bytes) | engine | magic `OFMX`, version, heartbeat, sample rate, pid, legacy PipeWire link status |
| `gui_heartbeat` (header) | GUI | counted up with every meter read; while it moves, the engine reads the device's meters at full rate |
| `hw_state`, `hw_nodes`, `hw_levels` | engine | hardware mixer status, routes in use, meters live |
| `gain[94][188]` | GUI | linear send gains, with pan, source mute and solo folded in |
| `out_gain[94]` | GUI | output master per channel, 0 when muted |
| `peak_src[188]`, `peak_out[94]` | engine raises, GUI zeroes | max-hold peak meters |
| `rms_src`, `rms_out`, `over_src`, `over_out` (after `dev_cmd`) | engine raises, GUI zeroes | RMS levels where the device reports them (Digiface, USB Firefaces; HDSPe inputs and playback), and full-scale samples in a row where it counts them (HDSPe) |
| `dev_status`, `dev_status2` (header) | engine | device status (802: sync status register; 800: its two status quadlets) |
| `dev_config`, `dev_cmd[4096]` | GUI | 802 configuration register and setting commands (0 = unused); 800: `dev_cmd[0..2]` are the configuration quadlets, sent while `dev_config` is 1 |
| `pw_reload` | GUI | legacy counter; no longer written by the app |
| `pw_connected`, `pw_nodes`, `pw_linked` | engine | PipeWire connection state; `pw_nodes` counts virtual sinks and `pw_linked` remains zero |

No locks are used: 32-bit float stores are atomic on the supported platforms, and a torn meter
reset costs at most one missed peak. The engine never blocks on the GUI.

## GUI (`openface_mixer/`)

```
app.MainWindow
 ├─ model.py        state dict  ──compute_matrix()──▶ engine.write_matrix()
 ├─ presets.py      PresetBank (8 slots), shared channel FX presets + mix file import/export
 ├─ widgets.py      Strip = name tag + Knob + S/M/ST buttons + Fader + Meter + readouts
 │                  Row = a title that folds the row + its Strips + docked global FX panel
 ├─ matrix_view.py  grid editor for the same sends
 ├─ fx.py / fx_panels.py  TotalMix FX effects (802, UFX, UCX II): model and commands / EQ, D, FX panels
 ├─ settings_panel  hardware.Hardware (amixer)  /  hardware.pw_digiface_card (pactl)
 │                  hardware.pw_clock, set_pw_clock (pw-metadata: PipeWire's rate and buffer)
 ├─ sinks.py        named duplex Desktop Audio device configuration (no Qt)
 ├─ remote_link.py  RemoteLink (UDP socket) ⇄ osc_remote.py (TotalMix Global OSC, no Qt)
 ├─ mackie_link.py  optional ALSA MIDI bridge ⇄ mackie.py (surface focus and fader pickup)
 ├─ commands.py     lines a second start sends on the window's local socket (app.serve)
 ├─ tray_icon.py    Tray (QSystemTrayIcon) ⇄ tray.py (when it shows, menu, state; no Qt)
 └─ config.py       state.json / matrix.bin / presets.json / channel-fx-presets.json
```

### The mixer model

- **Sources** are mono channels (`in` 0–35, `play` 0–35). Adjacent pairs can be stereo-linked
  (`model.set_stereo`): the pair then has one strip, and the right channel takes the left one's
  level and mute. What the two channels had on their own (sends, mutes, the right channel's
  fader group) is kept in `state["unlinked"]`, which is part of the mix, and comes back on
  unlink; the right channel's name, colour, icon and effect settings simply stay stored. A
  submix whose level or balance was changed while linked, and a pair with nothing kept, unlink
  as in TotalMix: both channels at the pair's level, panned hard left and right.
- **Outputs** are stereo pairs (0–17; on the Digiface pair 16 = phones at single speed).
- The device decides which channels exist at the current rate and their names
  (`Device.channels()`, `chan_label()`, `pair_label()`); the window only builds strips for those.
- **Device settings** (Firefaces) live in `state["hw"]`. `fireface802.commands()` (and
  `ucx2.usb_commands()`) turns them into the DSP command list the engine sends, in a fixed slot
  order so only changed slots go out; `fireface800.config_words()` (and `fireface400`'s) into the
  three configuration quadlets. Over FireWire the configuration holds the clock source and is
  write only, so the GUI shows what the unit's status reports and sends no configuration until
  the user changes a setting (`config_ready()` in the protocol modules, `follow_unit()` in
  `app.py`): connecting never changes the unit's clock. On the 802 and UCX II the command list ends with the TotalMix FX effects
  (`fx.commands()`: channel strip effects, FX sends and returns, reverb, echo, Room EQ), whose
  parameters sit in the slots before their effect's switch and are sent whether it is on or off, so
  an effect never starts with settings another controller left in the unit. The effects follow
  the mix: a muted channel, or one left out by a solo, has its FX send off, and a linked pair
  gets its left channel's effects on both channels (the right channel's own stay stored). The HDSPe cards' settings are ALSA controls (`hdspe.py`), read
  and written live; what is stored is the "Use anyway" answer to the driver warning, which
  reaches the engine as a non-zero configuration word, and the card picked among several of a
  model, whose name is a string in the command slots (the backend's `attach()` gives it the
  shared memory to look at when it opens the card). The settings panel picks its layout by `Device.family` ("latter", "former",
  "hdspe").
- `sends[kind][channel][pair] = [gain_dB | None, pan]` holds the TotalMix-style submixes. The
  faders show the sends into the selected pair (`state["selected"]`).
- A mono source is panned across the pair with constant power, as in TotalMix: full level at
  either end and 3 dB down on both sides at the centre (`model.pan_gains`). In a linked stereo
  pair, left goes to left and right goes to right, and pan is their balance: full level on both
  sides at the centre. Until state version 5 mono sources used the balance law too. States,
  presets and mix files from then (`presets.json` and mix files: version 1) are converted when
  they are read, so they sound as they did (`model.convert_pan_law`); the one thing that can't be
  kept is a level above the fader's +6 dB, which is held there.
- **Solo** (`state["solo"]`) is TotalMix's solo-in-place: while any source is soloed, the
  unsoloed ones are left out of the *selected* output pair only, so it follows the submix you
  are editing. Solo is never saved (`save_state` drops it, `matrix.bin` is written without it,
  `upgrade_state` clears it) and is not part of a mix. Only a channel with a strip can be
  soloed: whenever the strips are rebuilt (a strip or channel group hidden, a recall, another
  sample rate), `MainWindow.solo_as_shown` switches solo off for every channel without one,
  so nothing out of sight can silence a submix.
- `compute_matrix()` folds sends, pan, source mutes and solo into the 94×188 gain matrix;
  `compute_out_gains()` gives the output masters, which map to the DSP's own output faders.
- **Fader groups** live in `state["groups"]` as `{strip_key: 1..4}`. Moving a grouped fader
  applies the same dB change to the other members (`model.group_follow`). −∞ counts as the
  fader floor (−80 dB), so a group can go all the way down and come back up together.
- **Mute and solo groups** (TotalMix's, 4 of each). `state["mute_groups"]` holds per group
  whether it is on and its sends as `[strip_key, pair]`: a mute group mutes a channel in one
  submix only, and `compute_matrix()` leaves those sends out while the group is on.
  `state["solo_groups"]` is `{strip_key: 1..4}`; a solo group button just sets the solo of its
  channels, so solo itself is unchanged.
- **Mirror** (`state["mirror"]`, `{"out:3": 1}`): the pair plays the other pair's submix and
  follows it, with its own output level. `model.submix_of()` gives the pair whose sends a pair
  plays; the faders, the matrix view and the remote edit that one. Copy, paste and clear of a
  submix or of a channel's sends (`copy_mix`, `paste_mix`, `copy_sends`, ...) also change what
  a linked pair keeps for unlinking, and the window applies them through `replace_mix`, so
  *Restore previous mix* takes them back.
- **Trim** (`state["trim"]`, saved, not part of a mix): a source fader moves every send of its
  channel that is on by the same dB (`model.trim_sends`), between -80 and +6 dB. A drag that
  starts at -∞ switches on the send in the selected submix only, so it can't lift the others.
- **Cue** is the window's `cue` (an output pair or None), never saved: `control_room.apply()`
  copies that pair's rows of the matrix over Main Out's before Mono, Speaker B, Dim and Talkback.
- **Presets** store `extract_mix(state)`: stereo links and what they keep for unlinking, mutes,
  sends, output levels, mirrors and the fader, mute and solo groups.
  UI state such as the selected output and active tab is not stored, and neither are device
  settings, as in TotalMix's snapshots.
- **Files are checked before they are used.** `model.checked_mix()` copies a mix into today's
  shape and raises `ValueError` if any part of it is damaged; presets, imported mixes and
  `apply_mix()` all go through it, so a damaged file is refused whole and the live mix is never
  left half-changed. `config.load_state()` reads `state.json` the same strict way, falls back
  to `state.json.bak` (the save before it, kept by `atomic_write`), and only then repairs what
  it can; the window says once which of the two happened. Everything outside the mix (names,
  control room, remote, device and effect settings) is put back to its default where its type
  or range is wrong, so no file can stop the window from opening. `state["sinks"]` holds
  desktop port names, `state["desktop_endpoints"]` holds named playback endpoints, and
  `state["desktop_capture"]` holds selected mono inputs and stereo pairs. A preset slot that is
  damaged shows as empty; the next save keeps that `presets.json` as `presets.json.bak`.
- **Replacing the mix** (recall, import, reset, restore) goes through `MainWindow.replace_mix`,
  which first writes the outgoing mix to `previous-mix.json` (one file, overwritten each time)
  for *Restore previous mix*, then clears the sends and fader groups of channels the device
  doesn't have at any sample rate (`model.clear_sends_outside`, also run when the state is
  loaded).

### Updating flow

1. A widget emits a signal (for example `Fader.changed`).
2. `MainWindow` updates `self.st` and applies group follow, then calls `push_matrix()`.
3. `push_matrix()` recomputes the matrix, writes it to shared memory, and schedules a debounced
   save of `state.json` and `matrix.bin`. On the UCX II the way also goes back: every 40 ms
   `follow_ucx2()` takes what was changed on the unit from shared memory into `self.st`, pushes the
   matrix and then acknowledges the change, from when on the engine goes by the matrix again
   (docs/HARDWARE.md, *Changes made on the UCX II*).
4. Timers poll the meters (30 Hz), engine status (2 Hz), ALSA controls (1 Hz) and the
   PipeWire profile (every 3 s) while the window is shown (`MainWindow.pace_timers`). Hidden
   in the background, only the engine status is polled, every 2 s: the ARC and the network
   remote follow the interface through it. The meters are read 10 times a second if an OSC
   controller or the Send to host gets levels, and not at all otherwise. Showing the window
   polls everything once at that moment. The OSC and ARC links run on their own timers,
   shown or not.
5. Nothing sleeps on the interface thread: the engine is started and restarted through
   timers (`start_engine`, `restart_engine`), `poll_engine` sends the mix to an engine that
   has just come up, and the name of the Send to host is looked up on a thread
   (`RemoteLink.set_target`).
6. Selecting another output pair re-pushes the matrix while anything is soloed.

The experimental Mackie bridge runs in the window, not the C engine, and is off on launch.
It exposes separate surface-facing and DAW-facing virtual MIDI ports. Hardware focus edits
playback sends in the selected submix; DAW focus forwards surface MIDI and live DAW feedback.
Fader pickup and touch handling keep focus and mapping changes from silently moving a different
control. It does not change the hardware routing when focus changes, and port availability is
not proof that either endpoint is connected.
