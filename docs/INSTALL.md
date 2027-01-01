# Installation

## Quick install

On Arch, CachyOS, Debian, Ubuntu, Fedora or openSUSE, run this as yourself (not root):

```sh
curl -fsSL https://raw.githubusercontent.com/thomas-nelson23/Openface-Mixer/main/scripts/get.sh | bash
```

It downloads Openface Mixer to `~/.local/src/Openface-Mixer` (or the checkout an earlier
install came from), installs any missing packages with your package manager, and runs
`make install` there. It asks for your password for the packages and, once, for the udev rules
that let it talk to the interface. Keep that folder: **Updates** in the settings updates from
it. Run the same line again to update or repair an install. `OPENFACE_DIR=/some/folder`
before `bash` puts the checkout somewhere else.

## Debian, Ubuntu and Mint packages

Each [release](https://github.com/thomas-nelson23/Openface-Mixer/releases/latest) has two `.deb`
files for 64-bit PCs (amd64):

| System | File |
| --- | --- |
| Debian 13, Ubuntu 25.04 and newer, LMDE 7 | `openface-mixer_VERSION_amd64.deb` |
| Ubuntu 24.04, Linux Mint 22 | `openface-mixer_VERSION_ubuntu24.04_amd64.deb` |

The second one is larger because Ubuntu 24.04 has no PySide6 packages, so it brings its own. Open
the file with your software installer, or install it in a terminal, from the folder it is in:

```sh
sudo apt install ./openface-mixer_VERSION_amd64.deb
```

apt adds what it needs, and there is nothing to compile. On Debian 12 and other older releases,
use the quick install above.

If you installed with the quick install or `make install` before, close the Openface Mixer window
and install the package: it takes over from that copy and removes it from your home folder. Mixes,
presets and settings stay, and the engines go on with the package's version. A keyboard shortcut
you made with the full path `~/.local/bin/openface-mixer` needs just `openface-mixer` now. The downloaded source
(`~/.local/src/Openface-Mixer` for the quick install) stays too; delete it if you don't need it.
Someone who wasn't logged in at the time runs `make uninstall` in that folder themselves.

**Updates** in the settings tells you when there is a newer release and opens its download page.
Install the new `.deb` over the old one; the engines restart with the new version. Remove it with
`sudo apt remove openface-mixer`. Mixes and presets stay in `~/.config/openface-mixer`.

To build a package for the system you are on, install the build packages for Debian and Ubuntu
below and `dpkg-dev`, then run `packaging/deb/build-deb.sh`. It writes to `dist/`.

## Requirements

- Linux 6.12 or newer (Digiface USB support in `snd-usb-audio`), or for the Fireface 802, UFX,
  800 or 400 a FireWire port and the `snd-fireface` driver (in the kernel since 5.x), or for the
  USB Firefaces the interface in Class Compliant mode (`snd-usb-audio`, any recent kernel),
  or for the HDSPe cards the `snd-hdspm` driver (in the kernel; cards before 2022) or the
  `snd-hdspe` driver (cards from 2022 on; see
  [hardware notes](HARDWARE.md#selecting-and-using-supported-interfaces)).
- For the [original Babyface](HARDWARE.md#rme-babyface), use proprietary USB mode.
  The mixer and meters work without a PCM driver. For computer audio the optional
  `snd-fireface-uc` driver (hwdep ABI 9) must be installed separately.
- The Digiface USB on its standard firmware, **not** Class Compliant mode. Its Class Compliant
  firmware has no hardware mixer (no TotalMix), so there is nothing for Openface Mixer to
  control; switch back with RME's Firmware Update Tool (Windows or macOS).
- PipeWire with WirePlumber for PipeWire's rate and buffer settings. The hardware mixer works
  without it (under JACK alone, for example).
- Python 3.10+ with PySide6.
- libusb 1.0 and udev rules for the Digiface, Babyface mixer, Babyface Pro hardware meters and FireWire access (installed by `make install`).
- Build tools: a C compiler, `pkg-config`, and the libpipewire development headers.
- Optional: the FLAC library's development headers, for recording to FLAC as well as WAV.
- `amixer` (alsa-utils) and `pactl` (libpulse).

On Arch / CachyOS:

```sh
sudo pacman -S --needed pyside6 qt6-svg libpipewire libusb alsa-utils libpulse flac gcc pkgconf make
```

On Debian 13 / Ubuntu 25.04 or newer:

```sh
sudo apt install python3-pyside6.qtwidgets python3-pyside6.qtnetwork python3-pyside6.qtsvg libpipewire-0.3-dev libusb-1.0-0-dev libflac-dev alsa-utils pulseaudio-utils build-essential pkg-config
```

Ubuntu 24.04 and Debian 12 have no PySide6 packages. There, leave the three `python3-pyside6`
packages out and install PySide6 for your user with pip:
`pip install --user --break-system-packages PySide6-Essentials`.

On Fedora:

```sh
sudo dnf install python3-pyside6 qt6-qtsvg pipewire-devel libusb1-devel flac-devel alsa-utils pulseaudio-utils gcc make pkgconf-pkg-config
```

On openSUSE Tumbleweed (PySide6 is named after the Python version, `python313-pyside6` for
Python 3.13):

```sh
sudo zypper install python313-pyside6 pipewire-devel libusb-1_0-devel flac-devel alsa-utils pulseaudio-utils gcc make pkgconf-pkg-config
```

`make install` installs these by itself where it finds pacman, apt, dnf or zypper.
`OPENFACE_PKG=none make install` skips that, for when you install them some other way.

## Install from source

```sh
git clone https://github.com/thomas-nelson23/Openface-Mixer.git
cd Openface-Mixer
make install
```

This installs to `~/.local` (or `make install PREFIX=/somewhere/else`), adds **Openface Mixer**
to your app menu and installs the engine's user services. The services are started on demand by
the app and enabled at login once the app has seen the interface, so its mix is restored at
every login. Installing an update restarts the engines that run or are enabled; after a
package upgrade, open each configured device in the app once to enable its service.

Remove it with `make uninstall` (with the same `PREFIX=` if you gave one). The udev rules belong
to root, so it prints the one command that removes them. Mixes and presets stay.

On Arch, [packaging/aur](../packaging/aur) has a recipe for a system package
(`openface-mixer-git`). A packaged copy is updated by the package manager, not by the
**Updates** section.

## Updates

**Updates** in the settings panel shows which version is installed. A few seconds after the app
starts it looks on GitHub for a newer one, without a word unless there is one: then the gear
button gets a dot and the section lists what is new. Untick *Check when the app starts* to look
only when you press **Check for updates**.

*Update to* chooses what you get:

- **Releases** (the default): versions that have been tried, tagged `vX.Y.Z` on `main`. A
  copy that is already past the newest release stays as it is until the next one. Until the
  first release is tagged, this follows `main`.
- **Latest changes**: every change as soon as it is merged into `main`. For testers.
- **Development preview**: the `dev` branch, where contributors' work is tried out before it
  comes to `main`. Work in progress: things may change or break. (It was called *Desktop Audio
  preview*, on the `desktop-audio` branch; a copy that followed it moves to `dev` by itself.)

**Update and restart** backs up `~/.config/openface-mixer` (the newest three backups are
kept), fast-forwards the checkout you installed from, reinstalls and restarts. Choosing a
preview, or going back from one to Releases or Latest changes, shows **Switch and restart**,
which switches that checkout to the other branch the same way. Keep the checkout where it is
and on `main` or the preview's branch; if it has local changes or commits of its own, update
by hand with `git pull && make install`.

What changed in each version is in [CHANGELOG.md](../CHANGELOG.md), with a list of fixes that
still need a tester with the hardware.
