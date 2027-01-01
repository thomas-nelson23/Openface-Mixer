# Openface Mixer

A TotalMix-style mixer and control panel for the **RME Digiface USB**, the
**original RME Babyface** (proprietary USB mode), the **RME Babyface Pro and Pro FS**
(ALSA hardware mixer), the
**RME Fireface 802** (FireWire, or USB in Class Compliant mode), the **RME Fireface UFX**
(FireWire or USB in Class Compliant mode), the **RME Fireface UCX II, UFX II, UFX III and UFX+**
(USB in Class Compliant mode), the **RME Fireface 800 and 400** (FireWire), and the **RME HDSPe RayDAT, AIO, AIO Pro and AES**
(PCIe) on Linux. [Other TotalMix interfaces](docs/HARDWARE.md#interfaces-not-supported-yet)
are not supported yet.

![Openface Mixer: mixer view with input, playback and output rows, presets and hardware panel](docs/screenshots/mixer.png)

RME's TotalMix only runs on Windows and macOS. Linux streams audio to these interfaces
(`snd-usb-audio` for the Digiface since kernel 6.12 and USB Firefaces,
`snd-fireface` for the 802, UFX, 800 and 400 over FireWire, `snd-hdspm` or `snd-hdspe` for the HDSPe
cards), but nothing gave them the TotalMix workflow. Openface Mixer drives the interface's own
DSP mixer, over USB or FireWire on the Firefaces and the Digiface and through the kernel driver
on the HDSPe cards and Babyface Pro series.

For the [original Babyface](docs/HARDWARE.md#rme-babyface), choose **RME Babyface**
or run `openface-mixer --device babyface`. The mixer and meters work directly over USB.
Computer playback and recording require a separate driver. Support for `snd-fireface-uc`
is experimental.

For the [Babyface Pro and Pro FS](docs/HARDWARE.md#rme-babyface-pro-and-pro-fs), select
the **Pro Audio** profile in PipeWire for multichannel audio. Both models support Class
Compliant mode. Live hardware meters require the `snd-usb-babyface-pro` driver in proprietary mode.

- **Mixer view:** Hardware Inputs, Playback and Hardware Outputs, one row each.
  Pick an output, and the input and playback faders set the submix sent to it.
- **Matrix view:** route any input or playback channel to any output with a click.
- **Presets:** 8 snapshot slots, like TotalMix, plus export and import of mixes as files.
  Mix file import and export default to `~/.config/openface-mixer/usermx`.
- **Workspaces:** *Save workspace* in the Mix section of the settings puts everything for one
  interface in one file, as TotalMix's workspaces do: the mix, names, colours, icons, layouts,
  presets, control room, device and effect settings, and the meter and ARC key options.
  *Load workspace* checks the whole file before it changes anything, keeps the mix it replaces
  for *Restore previous mix* and reopens the window. A workspace for another interface is
  refused. Save and Load default to `~/.config/openface-mixer/userws`. Solo, the network
  remote's settings, and Desktop Audio selection/names are local settings rather than workspace
  contents.
- **Settings window:** the gear (Ctrl+,) opens the settings in a window of their own, wider
  than tall, with tabs down the left: *Interface*, *Control Room*, *Desktop Audio*, *View*,
  *Remote Control*, *Mix Files* and *About*. The interface picker stays above the tabs and a
  strip along the bottom shows the hardware mixer, engine and Desktop Audio state whichever tab
  is open. The window opens over the mixer, stays where you put it and reopens on the tab you
  left.

  ![The settings window: tabs down the left, the Interface tab open](docs/screenshots/settings.png)
- **UI scale:** *UI scale* on the View tab scales the whole window from 80% to 200%, on top of
  the desktop's display scale. The window is laid out larger or smaller (not rasterised and
  stretched), so it stays sharp at every scale, and the change applies right away.
- **Fader groups:** 4 groups that move together relatively. Hold Shift to move one fader alone.
- **Mute and solo groups like TotalMix:** 4 of each, switched with **MUTE 1–4** and **SOLO 1–4**
  at the end of the Hardware Inputs title. A mute group mutes its channels in the submix they
  were added in, so no other output is muted by mistake; a solo group solos its channels.
- **Submix tools like TotalMix:** right-click an output to copy its mix and paste it into
  another, or to mirror it (the other output then plays the same mix and follows every change).
  Right-click an input or playback channel to copy, paste or clear its sends to every output.
  **Trim** makes each fader move all of its channel's sends together, in every submix, and
  **Cue** on an output plays its mix on Main Out.
- **Channel strips:** compact, laid out like Pro Tools: name tag on top, pan with its value,
  solo, mute, stereo link, fader with its scale beside the peak meter, and level and peak
  readouts at the bottom. Active Mute buttons are yellow and active Solo buttons are red,
  including group and global controls. The Hardware Outputs row holds the output master faders.
- **Channel names, colours and icons like TotalMix:** right-click a strip → *Rename…* to give
  it your own name, *Color* to pick a colour for its name tag, and *Icon* for one of some fifty
  instrument, studio and device icons on the tag (all saved per device). *Custom channel
  names* on the View tab of the settings switches between your names and the standard
  ones.
- **Fold a row:** click the title of the Hardware Inputs, Playback or Hardware Outputs row to
  fold it to a slim strip of channel names over their meters; the other rows take the height.
  A folded row still shows which channels are soloed, muted or have clipped. Click the title
  again to unfold it. Which rows are folded is remembered per device.
- **Hide unused channels:** *Show* in the Display box hides whole channel groups (ADAT 1–4,
  AES, S/PDIF, Analog, Phones, as the interface has them) from the mixer and matrix. Hidden
  channels keep their routing; hiding one switches its solo off.
- **Layouts:** eight *Layouts* slots on the settings' View tab store the view: hidden channel
  groups and strips, folded rows and *Custom channel names*. Click *Store*, then a slot, to save
  the view under a name; click a filled slot to bring it back. A layout never changes the mix
  (a strip it hides has its solo switched off). Layouts are saved per device.
- **Meters like TotalMix:** the bright bar is the RMS level and the dimmer bar above it the
  peak, on interfaces that report RMS (Digiface, Babyface, Babyface Pro and Pro FS in proprietary
  mode, USB Firefaces, and HDSPe inputs and
  playback; the FireWire Firefaces show peak only). On the View tab, *Meters show* chooses
  between *Peak + RMS*, *Peak*, *RMS* and *True peak*; the number under the meter follows it.
  True peak (ITU-R BS.1770) is worked out on the computer from the interface's PipeWire
  channels while the window is open, for inputs and playback; outputs show the sample peak
  there, because the interface mixes them itself. *Peak hold* sets how long the peak line stays, and on the HDSPe
  cards *Clip after* sets how many full-scale samples in a row light the clip light (at 1, a true
  peak above 0 dB lights it too). These are
  kept for this computer, for all devices.
- **Solo like TotalMix:** solo-in-place, post fader, in the current submix only.
- **Pan and stereo link like TotalMix:** a mono channel is 3 dB down on both sides at the
  centre. Linking two channels keeps what each had on its own, and unlinking brings it back.
- **Hardware controls and effects:** model-specific device controls, effects, and known
  limitations are documented in [docs/HARDWARE.md](docs/HARDWARE.md).
- **PipeWire desktop audio:** **Settings → Desktop Audio** has two lists side by side.
  **Outputs** are devices programs play to: click **+ Add output**, name it, and choose Mono,
  Stereo, Quad, 5.1, 6.0 Front, 7.1 or Cube and the interface channels for each speaker (a
  mono output takes one channel). **Inputs** are devices programs record from, like a
  microphone: click **+ Add input**, name it, choose Mono or Stereo and the interface input it
  records (**+ Channel** adds more, up to 32 input channels per device, a stereo pair counting
  as two). Everything is edited in place on the tab; the tick on each card switches a device on
  or off (it keeps its settings), and × removes it. A device may play and record under one
  name (older setups made them that way): it shows in both lists, and × in one list removes
  only that side. Each interface starts with one stereo output, *Openface Mixer Playback*, on
  its first playback pair; remove it or switch it off if you want nothing in your sound
  settings. A mix from before Desktop Audio keeps the sinks and sources it had, as devices
  with the same names. Devices and names are local to the interface and
  are not part of a workspace. Descriptions and ports are prefixed by the Openface Mixer device
  key (for example, `ufx3:`). Multiple physical units of the same model are not supported yet,
  so no numeric instance suffix is used.

  ![The Desktop Audio tab: Outputs and Inputs side by side, a card per device](docs/screenshots/desktop-audio.png)

  Inputs carry the interface's capture channels, not a DSP submix. Each has a **DA M** (mono) or
  **DA S** (stereo) fader pinned at the right of Hardware Inputs, controlled by the **Cntrl Rm**
  display toggle. Recording gain is independent per device and does not change hardware
  monitoring. The bottom selector changes the assigned hardware input without disconnecting
  applications; the meter shows its hardware level before this gain. Ports disappear at sample
  rates where their hardware channels are unavailable.
  The engine also exposes the selected routes in its device-specific PipeWire node. Playback
  inputs include the selected output pair, PCM channel and speaker position, for example
  `ufx3:ofm:playback/B 5 27:FL`; capture outputs use concise labels such as
  `ufx3:ofm:capture/Studio A Input AN 9:MONO`. The matching `ufx3:ofm:hardware_capture/…`
  and `ufx3:ofm:hardware_playback/…` ports link to the interface. These are PCM hardware
  channels, not DSP submixes. Application links are manual; changing a device selection or
  restarting PipeWire removes them. The **Desktop Audio** lamp under **Settings → Status**
  reports hardware link status for each selected input and output.
- **PipeWire's sample rate and buffer** at the end of the Clock box: Auto, or a rate from 44.1
  to 192 kHz and a buffer from 32 to 2048 frames.
- **Several interfaces:** pick the device in the settings panel. Each has its own mix, presets
  and engine, so a Digiface and a Fireface can run side by side.
- **Engine lifecycle:** the app starts the engine when it opens, and the engine keeps running
  after the app exits, so the interface keeps its mix and the Desktop Audio devices stay
  available. Once the app has seen the interface, the installed per-interface user service
  starts the engine at every login and restores the saved mix and Desktop Audio devices, with
  or without any device set up. Switch every Desktop Audio device off to disconnect them from
  the hardware; the mix is still restored at login.
  Login startup requires the installed systemd user service. A source checkout still runs its own
  engine while the app is open; login uses the installed engine. Application routing links remain
  the responsibility of PipeWire or a graph manager such as qpwgraph. If login startup reports a
  static service, update the installation to install the current service unit.

> **How mixing works:** Openface Mixer drives the interface's own DSP mixer (over USB on the
> Digiface, over FireWire or USB MIDI on the Firefaces, through `snd-hdspm` or `snd-hdspe` on the HDSPe cards), like TotalMix, so input monitoring has no added latency and the mix keeps running in the
> interface even with the computer idle. Desktop Audio's optional recording gains are applied
> in software. See
> [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/HARDWARE.md](docs/HARDWARE.md).

### Matrix view

![Matrix view: click a cell to route any input or playback channel to any output](docs/screenshots/matrix.png)

## Installation

On Debian 13, Ubuntu 24.04 and newer, or Mint 22, download the `.deb` for your system from the
[latest release](https://github.com/thomas-nelson23/Openface-Mixer/releases/latest) and open it,
or see [which one to take](docs/INSTALL.md#debian-ubuntu-and-mint-packages).

To follow development, or on Arch, CachyOS, Debian, Ubuntu, Fedora or openSUSE:

```sh
curl -fsSL https://raw.githubusercontent.com/thomas-nelson23/Openface-Mixer/main/scripts/get.sh | bash
```

See [installation and requirements](docs/INSTALL.md) for dependencies, install and uninstall
commands, and update options.

Hardware-specific connection and compatibility notes are in
[docs/HARDWARE.md](docs/HARDWARE.md).

## First run

1. Open **Openface Mixer**. It opens the interface that is connected; to pick another, use
   **Device** at the top of the settings, where the connected interfaces say so.
2. Monitoring works in any PipeWire profile, because the mix happens in the interface. To
   *record* all 32 inputs in apps, switch the Digiface to the **Pro Audio** profile: click
   *Record all inputs* in the settings panel (Digiface only), or pick the profile in your sound
   settings.
3. In **Settings → Desktop Audio**, click **+ Add output** for a device your programs play to,
   and **+ Add input** for one they record from (a microphone on an interface input, say).
4. Click an output's name tag (bottom row) to select its submix, then raise input and playback
   faders. Alternatively, click cells in the **Matrix** view.

### Sample rate and buffer

*PipeWire rate* and *Buffer* in the Clock box set PipeWire's `clock.force-rate` and
`clock.force-quantum` (with `pw-metadata`), so they apply to every program and every device, not
only this interface. **Auto** lets PipeWire choose and writes nothing. A forced value lasts
until PipeWire restarts; Openface Mixer does not set it again at login, because it is not the
app's alone (two devices' windows, or another tool, could disagree) and the app may not be
running. For a permanent choice, set `default.clock.rate` and `default.clock.quantum` in a file
under `~/.config/pipewire/pipewire.conf.d/`.

The interface follows the rate PipeWire plays at. On an HDSPe card, *Internal rate* is the
rate the card runs at while nothing plays (and its master rate when *Clock mode* is Master); as
soon as PipeWire opens the card it sets the card to the PipeWire rate. On the FireWire
Firefaces the rate comes from the driver the same way, and *Clock source* only says where the
clock comes from. With an external clock (word clock, ADAT, AES), choose the rate that clock
runs at.

### Controls

| Action | How |
| --- | --- |
| Fine fader move | Ctrl + drag (or Ctrl + scroll) |
| Fader from the keyboard | Click a fader (or Tab to it), then Up/Down (1 dB, Ctrl = 0.5 dB), Page Up/Down (6 dB), Home (0 dB), End (-∞) |
| Fader to 0 dB | Double-click or Alt-click |
| Type a fader level | Double-click the level under the fader (or press Enter on the fader), type `-12`, `+3` or `off`, then Enter. Esc cancels |
| Centre pan | Double-click the knob (or Home); Left/Right move it |
| Reset peak / clip | Click the meter |
| Solo | **S** on a strip: solo-in-place in the current submix |
| Store a preset | Click an empty slot. To overwrite one, click **Store**, then the slot (Esc cancels), or right-click it. In a narrow window: **Presets ▾** |
| Export / import a mix | Settings → Mix |
| Save or load everything for this interface | Settings → Mix → *Save workspace…* / *Load workspace…* |
| Store or recall a layout | Settings → Display → *Layouts*: **Store**, then a slot (Esc cancels); click a filled slot to recall it |
| Recall a preset | Click a lit slot |
| Take back a recall, import, reset, paste or clear | Right-click a slot → *Restore previous mix* (in a narrow window: **Presets ▾**). It brings back the mix as it was just before |
| Fader groups | Right-click a strip → *Fader group*. Hold Shift to move one fader alone. |
| Mute and solo groups | Right-click a strip → *Mute group in …* (for the submix being edited) or *Solo group*, then switch the group with **MUTE 1–4** or **SOLO 1–4** |
| Copy a submix | Right-click an output → *Copy mix*, then right-click another → *Paste mix from …* or *Mirror mix of …*. *Remove mirror* gives the output its own copy again |
| Copy or clear a channel's sends | Right-click an input or playback strip → *Copy sends*, *Paste sends from …* or *Clear sends…* |
| Trim | **Trim** at the end of the Hardware Inputs title: a fader moves all of its channel's sends by the same amount, in every submix. Sends that are off stay off |
| Cue | **Cue** on an output strip: hear that output's mix on Main Out. Press it again, or another output's, to end it |
| Desktop audio | Select hardware inputs and output pairs under **Settings → Desktop Audio** |
| Rename a channel | Double-click its name, or right-click the strip → *Rename…* (empty = standard name). Settings → Display → *Custom channel names* toggles custom / standard names |
| Fold a row | Click the row's title (or Tab to it and press Space or Enter). Click again to unfold. In a folded row of inputs or playback channels, a click on a name unfolds it too |
| Hide channels | Right-click a strip → *Hide channel*, or Settings → Display → *Show*: untick a channel group. Right-click empty mixer space to bring hidden ones back |
| Matrix | Click an empty cell for 0 dB, drag up or down to set its level, double-click or Delete to clear it. Scrolling moves the grid; Ctrl + scroll changes a level. Arrow keys move the selection, Enter types a level |
| Mixer / Matrix view | Ctrl+1 / Ctrl+2 |
| Effects (802, original UFX, UCX II) | **EQ** / **D** on a strip open or close floating windows; **Reset** restores defaults and switches off that window's effects. **FX** or Ctrl+E opens Reverb and Echo. Knobs: drag or scroll (Shift = fine), double-click for the default, right-click or Enter to type a value. Esc or Ctrl+W closes a panel |
| Show or hide settings | Ctrl+, (or the gear). Settings open in a separate window without reducing the mixer, follow it when moved, and return beside it when reopened. The mixer reopens at its last size, with settings open or closed as you left them |

### Recording

Openface records straight to files, without a DAW: one WAV or FLAC file per channel.

![The recorder: R buttons on the strips, and the folder, counter and Record in the top bar](docs/screenshots/recording.png)

1. Click **Rec** in the top bar. The recorder appears: an **R** button on every input and
   playback strip, and the recordings folder, a counter and **Record** in the top bar. Click
   **Rec** again to put it all away; what you armed is remembered.
2. Arm the channels to record with their **R** buttons. **Arm all** at the end of the Hardware
   Inputs title arms every input shown, and a second click disarms them; the Playback row has
   its own.
3. Click **Record** (Ctrl+R). The counter shows the running time and the size on disk.
   Click **Stop** (Ctrl+R) to end the take.

- **Files:** every take gets a folder of its own, named after the date and time
  (`2026-12-21 14-05`), inside the recordings folder. Each armed strip is one file named after
  the strip (`Kick.wav`): mono for a mono strip, stereo for a linked pair. 24 bit, at the
  interface's sample rate. Nothing is ever overwritten.
- **Folder:** the folder button in the top bar shows where takes go, `~/Music/Openface` to
  begin with. Click it to choose another folder, open it, or open the last take.
- **File format:** WAV to begin with. Choose **FLAC** in the same menu for smaller files
  with exactly the same audio (lossless) and no 4 GB limit. The choice is remembered, and the
  folder button shows it. FLAC is offered when Openface was built with the FLAC library:
  `make install` in a terminal adds it (the `flac` package on Arch, `libflac-dev` on Debian and Ubuntu, `flac-devel` on
  Fedora and openSUSE).
- **What is recorded:** inputs are recorded as they arrive at the interface, before the mixer:
  faders, mutes, pans and solo don't change the files. Playback channels are recorded as your
  programs play them. The mix outputs can't be recorded, because the interface mixes them
  itself and doesn't send them back to the computer.
- A take stops by itself, with complete files, when the disk is nearly full, the sample rate
  changes, the interface is unplugged, or a file reaches the 4 GB a WAV file can hold (about
  8 hours mono or 4 hours stereo at 48 kHz; FLAC has no such limit). Closing the window to the tray keeps recording;
  quitting ends the take. Recording runs in a program of its own
  (`openface-mixer-recorder`), so a slow disk can't disturb the mixer.
- Recording needs PipeWire to show the channels. If a take says a channel has no port, switch
  the interface to its **Pro Audio** profile (*Record all inputs* on the Interface tab for the
  Digiface, or your sound settings).

### Keyboard shortcuts

The same list is in the app: **Keyboard shortcuts** at the bottom of the settings, then
**Show**. The effects are on the Fireface 802, original UFX and UCX II.

| Where | Keys | What they do |
| --- | --- | --- |
| Window | Ctrl+, | Show or hide settings |
| Window | Ctrl+1, Ctrl+2 | Mixer, Matrix |
| Window | Ctrl+R | Start or stop recording |
| Window | Tab, Shift+Tab | Next, previous control |
| Window | Esc | Cancel Store or typing |
| Window | Ctrl+Q | Quit |
| Row title | Space, Enter | Fold or unfold the row |
| Fader | Up, Down | 1 dB (Ctrl: 0.5 dB) |
| Fader | Page Up / Down | 6 dB |
| Fader | Home | 0 dB |
| Fader | End | Off (-∞) |
| Fader | Enter | Type a level |
| Pan knob | Left, Right | Pan |
| Pan knob | Home | Centre |
| Matrix | Arrow keys | Move the selection |
| Matrix | Enter | Type a level |
| Matrix | Delete | Clear the cell |
| Effects | Ctrl+E | Reverb and Echo |
| Effects | Esc, Ctrl+W | Close a panel |
| Effects knob | Arrow keys | Turn (Shift: fine) |
| Effects knob | Page Up / Down | Ten steps |
| Effects knob | Home | Default value |
| Effects knob | Enter | Type a value |

### Desktop shortcuts

A running mixer takes commands, so the desktop's own keyboard shortcut settings can give it
global hotkeys. On KDE Plasma: *System Settings → Keyboard → Shortcuts → Add New → Command or
Script*. On GNOME: *Settings → Keyboard → View and Customize Shortcuts → Custom Shortcuts*.

| Command | What it does |
| --- | --- |
| `openface-mixer --dim` | Dim on or off |
| `openface-mixer --mute-main` | Main Out mute on or off |
| `openface-mixer --recall 3` | Recall preset 3 (1 to 8) |
| `openface-mixer --show` | Show the window, starting the mixer if needed |

With two interfaces, add `--device <key>` (for example `--device ff802`). If that mixer is not
running, a command other than `--show` does nothing, so a hotkey never opens a window by
surprise: it prints why and exits with status 1.

### Control room and ARC USB

At the right of **Hardware Outputs**, the **Control Room** section has Main Out, Speaker B and
Phones strips that mirror the assigned hardware output controls and meters, with the assigned
destination shown below each fader. Assigned outputs are hidden from the ordinary Hardware
Outputs strips, even when the Control Room section is hidden; they remain available in the
matrix and submix selector.
Their channel settings, including FX Return where supported, remain accessible from the Control
Room strip. Speaker B uses Main Out's fader and mute, as it does when switched on. Choose
**None** for an assignment in the settings to hide its strip; Phones
can also have several pairs, or be cleared with **None**. Without Main Out, its monitoring
switches and Recall are inactive; Phones and Talkback continue to work. Use **Display → Show →
Cntrl Rm** to show or hide the section without changing its routing.

Each enabled Desktop Audio playback device has one strip pinned at the right of the Playback
row. Its fader and mute control the whole desktop device and are shared with the desktop sound
settings; they do not change hardware mixer sends. The meter shows the highest hardware playback
level across the device's channels. Disabled devices have no strip, and an unavailable device's
strip is disabled. The **Cntrl Rm** display toggle also shows or hides these strips. Hardware
outputs remain in the Hardware Outputs row unless assigned to Main Out, Speaker B or Phones.
Each pinned section scrolls horizontally when needed.

The **Control Room** box in the settings panel has TotalMix's monitoring switches. They act on
the output pair set as **Main Out** and are not part of presets:

| Switch | What it does |
| --- | --- |
| Dim | Lowers Main Out by the amount set under *Dim* (20 dB to start with) |
| Recall | Sets Main Out to the level set under *Recall level* |
| Mono | Sums Main Out to mono |
| Speaker B | Sends the Main Out mix to the Speaker B pair instead, at the Main Out level. Pick the pair under *Speaker B* first; it stays silent while Speaker B is off |
| Talkback | Sends the talkback mic input to the Phones, with the rest of their mix turned down by the amount set under *Talkback dim* |
| Ext In | Replaces the Main Out mix with the External In input pair |
| Cue | **Cue** on an output strip plays that output's mix on Main Out, at the Main Out level, until it is pressed again or another output is cued. Dim, Speaker B and Talkback still work. Not saved |

*Phones* takes up to four headphone outputs. Talkback always goes to all of them; tick further
outputs under *Talkback to* if others should hear it too.

Plug in an **RME ARC USB** (into the computer, not the interface: an ARC on a remote port such as the UFX+'s is read by the unit itself and never reaches the computer) and it works with the default
TotalMix layout printed on it:

- Rows 1 and 2: recall presets 1 to 8.
- Row 3: Mono, Volume Phones 1 and 2, External Input.
- Bottom: Talkback (tap to latch, hold to talk), Speaker B, Dim.
- Encoder: Main Out volume in 0.5 dB steps, or the volume of the first or second Phones output
  (in the order they were ticked) while its key is lit. With one Phones output both keys
  select it and both light up. Faders grouped with it follow, as with the mouse.

Key LEDs follow the state. **Keys…** beside the ARC's status on the Control Room tab of the settings opens a
window that shows the ARC: its wheel with the fader it turns right now, and every key with what
it does. Click a key there (or press it on the ARC), then pick what it does from the lists on
the right. Any key can do any of these:

- Control room: Dim, Mono, Speaker B, Talkback, External In, Recall level, Mute Main Out.
- Wheel: point the wheel at **any fader**: an input, a playback channel or an output, chosen by
  name, besides Main Out and the Phones. The key is lit while the wheel is on its fader, and
  pressing it again puts the wheel back on Main Out. The wheel only moves that fader's level
  (for an input or a playback channel, the level you see on its fader); it never changes
  which submix is shown.
- Presets 1 to 8, next and previous preset.
- Mute groups and solo groups 1 to 4, Clear solo (lit while anything is soloed).
- View: next and previous submix, Trim, layouts 1 to 8, Show the window.
- Nothing.

While that window is open the ARC's keys only pick a key in it, so nothing is recalled or
switched by accident. *Reset all keys to default* brings back the printed layout. The choice is
kept for this computer, not with the mix. The ARC needs no driver or setup; Openface Mixer must
be running for it to work (its window can be hidden, see below).

### Mackie Control sharing (experimental)

The **Mackie Control** settings section can share one Mackie Control surface between this mixer
and a DAW. This is separate from the ARC USB and is off on every launch. Install the optional
`python-rtmidi` package to enable it. Focus changes do **not** change audio routing or turn
off direct monitoring.

Enable sharing to create four ALSA MIDI ports. Connect the surface output to **Openface surface
in**, **Openface surface out** to the surface input, **Openface daw out** to the DAW's Mackie
input, and the DAW's Mackie output to **Openface daw in**. Do not also connect the surface
directly to the DAW, or connect these ports back to one another: MIDI feedback loops can result.
The port-open status does not verify these connections or that a DAW is
running. Set the DAW to Mackie/Logic Control, not HUI.

In **Hardware mixer** focus, the first eight faders address the first eight visible playback
strips' sends to the currently selected submix, including stereo links and mirrored submixes.
They edit those sends directly, without fader-group or Trim following. Other surface controls
do nothing in this mode. Refresh sends current hardware fader positions to the surface. In
**DAW** focus, MIDI messages and live DAW feedback pass through; no hardware sends are changed.
DAW faders wait for current DAW feedback and pickup before accepting movement. If no feedback
arrives after switching, reconnect or refresh the DAW control surface. DAW feedback and
connection recovery are not yet guaranteed across every controller or DAW.

Faders require pickup when their target changes; touch-sensitive fader feedback is deferred
until release. A focus switch is refused while a surface button or fader is held. Changing
hardware submix or strip mapping during a touched fader blocks that fader until release.
This first prototype has not been validated against physical Mackie hardware or Cubase.

### Network remote (OSC)

Openface Mixer can be controlled over the network by anything that speaks TotalMix FX's
**Global OSC** (TotalMix FX 2.1 and later): a Q-SYS or Crestron plugin, Bitfocus Companion, a
Stream Deck, TouchOSC. Tick **Allow OSC control** on the **Remote Control** tab of the settings and
point the controller at this computer's IP address and the UDP port shown there (7001, the
TotalMix default). Replies go back to the address and port each controller sends from; a
controller that listens on a port of its own (TouchOSC, or anything set up for TotalMix's "Port
outgoing") also gets everything at the **Send to** host and **Port out** (9001, the TotalMix
default).

What a controller can do, with TotalMix's addresses and zero-based channel numbers:

| Address | What it does |
| --- | --- |
| `/mix/in/<ch>/<out>/faderlin`, `fader` | Send from an input to an output pair (0..1 TotalMix fader position, or dB) |
| `/mix/pb/<ch>/<out>/faderlin`, `fader` | The same for a playback channel |
| `/mix/in/<ch>/<out>/solo`, `/mix/pb/…/solo` | Solo, and select that output pair's submix |
| `/input/<ch>/mute`, `/playback/<ch>/mute` | Channel mute |
| `/input/<ch>/stereo`, `/playback/<ch>/stereo` | Link or unlink a pair |
| `/output/<ch>/faderlin`, `volume`, `mute` | Output pair level and mute |
| `/controlroom/dim`, `mainmono`, `speakerb`, `talkback`, `externalin` | Control Room switches |
| `/globalsolo` | Switch all solos off (0) |
| `/snapshot/load/<1-8>`, `/snapshot/save/<1-8>` | Recall or store a preset |
| `/sendall`, `/sendstate`, `/sendsubmix/<out>`, `/sendchan/<bus>/<ch>` | Ask for the current state |

Openface Mixer sends names, link state, faders, mutes, solos, the Control Room switches, the lit
preset and (unless switched off) peak levels in dB to `/level/in|pb|out/<ch>`, whenever they
change. Writing to either channel of a linked pair changes both. Phase, EQ, dynamics and
TotalMix's global mute have no equivalent and are ignored.

Anyone who can reach the port can change the mix while the remote is on, so only turn it on in
a network you trust. The remote works only while Openface Mixer is running. You can start the
app without showing its window with `openface-mixer --background --device <key>`; it is not
configured to start at login.

A mixer started in the background has an icon in the system tray: click it to show or hide the
window, right-click it for Dim, Mute main out, the presets and Quit. The icon gets a cyan dot while Dim
or the main out mute is on, and is greyed with a red dot while the engine is stopped or the
interface can't be used. **Tray icon** can show it **Always** (closing the
window then only hides it, for any mixer) or **Never**. On a desktop without a tray (GNOME without
an extension) nothing changes.

## Hardware support

The supported interface list, connection instructions, and hardware-specific limitations are
in [docs/HARDWARE.md](docs/HARDWARE.md). That guide also documents the underlying drivers,
protocols, channel mappings, and meters.

## Files

| Path | Contents |
| --- | --- |
| `~/.config/openface-mixer/state.json` | Current mix and UI state (Digiface) |
| `~/.config/openface-mixer/state.json.bak` | The save before the current one, loaded if `state.json` can't be read (Digiface) |
| `~/.config/openface-mixer/presets.json` | The 8 preset slots (Digiface) |
| `~/.config/openface-mixer/presets.json.bak` | Only after a `presets.json` that could not be read in full: that file as it was, kept when the presets are next saved (Digiface) |
| `~/.config/openface-mixer/channel-fx-presets.json` | Named EQ and Dynamics presets shared by supported interfaces |
| `~/.config/openface-mixer/previous-mix.json` | The mix as it was before the last recall, import, reset or workspace load, for *Restore previous mix* (Digiface) |
| `~/.config/openface-mixer/matrix.bin` | Flattened gain matrix that the engine loads at startup (Digiface) |
| `~/.config/openface-mixer/ucx2/unit-changes.conf` | What was changed on a Fireface UCX II while no window was open; the next window puts it into the mix |
| `~/.config/openface-mixer/sinks.conf` | Named duplex Desktop Audio devices and their hardware input/output mappings |
| `~/.config/openface-mixer/babyface/` | The original Babyface mix and selected preamp settings |
| `~/.config/openface-mixer/ff802/` | The same files for the Fireface 802 (its clock, AES and channel settings are saved in its `state.json` and `matrix.bin`) |
| `~/.config/openface-mixer/ff802usb/` | The same for the Fireface 802 over USB |
| `~/.config/openface-mixer/ff800/` | The same for the Fireface 800 |
| `~/.config/openface-mixer/ucx2/`, `ff400/` | The same for the Fireface UCX II and 400 |
| `~/.config/openface-mixer/ufx/`, `ufxfw/`, `ufx2/`, `ufx3/`, `ufxplus/` | The same for each UFX model and connection |
| `~/.config/openface-mixer/raydat/`, `aio/`, `aiopro/`, `aes/` | The same for the HDSPe cards |
| `~/.config/openface-mixer/device` | The device the GUI opened last |
| `~/.config/openface-mixer/ui.json` | Window (UI) scale and size, the Updates choices, the meter options, the ARC USB keys, the recordings folder and file format, and the Tray icon setting, shared by all devices |
| `~/.config/openface-mixer/audio-nodes` | The interface's PipeWire devices as the engine found them, for the recorder (one per interface, beside its `state.json`) |
| `~/Music/Openface/` | Recordings, a dated folder per take (the folder can be changed from the top bar) |
| `~/.cache/openface-mixer/engine-<device>.log` | Engine log (only when started without systemd) |

## Development

```sh
make          # build the engine
make test     # unit tests (no hardware or display needed)
make lint     # byte-compile and pyflakes
make run      # run the GUI from the source tree
make help     # list all targets
```

Read [CONTRIBUTING.md](CONTRIBUTING.md) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) first.
Hardware notes are in [docs/HARDWARE.md](docs/HARDWARE.md).

## Status and limitations

See [hardware status and unsupported interfaces](docs/HARDWARE.md#status-and-limitations).

## Acknowledgements

- **Asahi Lina** wrote the Digiface USB support in the Linux kernel and
  [rmectl](https://github.com/hoshinolina/rmectl). The USB protocol for the hardware mixer comes
  from those two; the level-meter format was decoded for this project
  (see [docs/HARDWARE.md](docs/HARDWARE.md)).
- **Takashi Sakamoto** wrote the kernel's `snd-fireface` driver and
  [snd-firewire-ctl-services](https://github.com/alsa-project/snd-firewire-ctl-services), whose
  Fireface 802, 800 and 400 protocol code is where their register and DSP layouts come
  from.
- [oscmix](https://github.com/michaelforney/oscmix) by Michael Forney does the same job for the
  Fireface UCX II and was the model for controlling the interface's own mixer instead of mixing
  in software. Its documentation of the Class Compliant SysEx protocol and of the Fireface 802's
  registers (on its wiki, with contributions from its users) is what the 802's and UCX II's
  USB support is built on. None of its code is used here, and it does not support the Digiface.
- [LinuxFace Mixer](https://github.com/kordax/LinuxFace-Mixer) by kordax, a fork of this project, showed
  how to follow changes made on a UCX II without sending them back.
- The [oscmix device mappings](https://github.com/huddx01/oscmix) by its contributors provided
  protocol details for the UFX, UFX II and UFX III. Apart from preliminary UFX FireWire testing,
  these mappings have not been verified on physical units with Openface Mixer.

## License

MIT. See [LICENSE](LICENSE). The bundled fonts (Sora, JetBrains Mono, Michroma, in
`openface_mixer/fonts/`) are under the SIL Open Font License; see the OFL files next to them. Not affiliated with RME (Audio AG). "TotalMix", "Digiface" and
"Fireface" are trademarks of their respective owners.
