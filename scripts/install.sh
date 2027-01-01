#!/usr/bin/env bash
# Install Openface Mixer for the current user, in ~/.local or PREFIX. No root needed unless
# build/runtime packages are missing (installed with pacman, apt, dnf or zypper) or the udev
# rules are new.
#
# With DESTDIR set it only stages the files for a package (packaging/aur, packaging/deb): the
# units and udev rules go under PREFIX as well, and nothing on the running system is touched.
set -euo pipefail
cd "$(dirname "$0")/.."

PREFIX="${PREFIX:-$HOME/.local}"
DESTDIR="${DESTDIR:-}"
case "$PREFIX" in /*) ;; *) echo "PREFIX must be an absolute path" >&2; exit 1 ;; esac
SHARE="$PREFIX/share/openface-mixer"
if [ -n "$DESTDIR" ]; then
    UNIT_DIR="$PREFIX/lib/systemd/user"
else
    CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
    UNIT_DIR="$CONFIG/systemd/user"
fi

# --- build and runtime packages, from the distribution's package manager. OPENFACE_PKG picks
# one by hand (pacman, apt, dnf, zypper), or none to skip this and install them yourself.
detect_pkg() {
    local pm
    for pm in pacman apt-get dnf zypper; do
        if command -v "$pm" >/dev/null; then echo "${pm%-get}"; return; fi
    done
    echo none
}
PKG="${OPENFACE_PKG:-$(detect_pkg)}"
pyside_ok() {   # Python 3.10+ with the PySide6 modules the app uses
    python3 -c 'import sys
from PySide6 import QtNetwork, QtSvg, QtWidgets
sys.exit(sys.version_info < (3, 10))' 2>/dev/null
}
rpm_has() { rpm -q --whatprovides "$1" &>/dev/null; }
pip_pyside=
# optional: FLAC recording. Without it the recorder is built for WAV alone, so an update from
# inside the app (no terminal, so no sudo) never fails for want of it.
optional=()
case "$PKG" in
    pacman)
        optional=(flac)
        pkgs=(pyside6 qt6-svg libpipewire libusb alsa-utils libpulse gcc pkgconf make)
        has() { pacman -Qq "$1" &>/dev/null; }
        add=(sudo pacman -S --needed) ;;
    apt)    # Debian 13, Ubuntu 25.04 and newer package PySide6; older releases get it from pip
        pkgs=(libpipewire-0.3-dev libusb-1.0-0-dev alsa-utils pulseaudio-utils build-essential
              pkg-config)
        if apt-cache show python3-pyside6.qtwidgets &>/dev/null; then
            pkgs+=(python3-pyside6.qtwidgets python3-pyside6.qtnetwork python3-pyside6.qtsvg)
        elif ! pyside_ok; then
            pkgs+=(python3-pip libxcb-cursor0)
            pip_pyside=1
        fi
        optional=(libflac-dev)
        has() { dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep -q 'ok installed'; }
        add=(sudo apt-get install) ;;
    dnf)
        pkgs=(python3-pyside6 qt6-qtsvg pipewire-devel libusb1-devel alsa-utils pulseaudio-utils
              gcc make pkgconf-pkg-config)
        optional=(flac-devel)
        has() { rpm_has "$1"; }
        add=(sudo dnf install) ;;
    zypper) # openSUSE names PySide6 after the Python version: python313-pyside6
        py=$(python3 -c 'import sys; print("python%d%d" % sys.version_info[:2])' 2>/dev/null ||
             echo python3)
        pkgs=("$py-pyside6" pipewire-devel libusb-1_0-devel alsa-utils pulseaudio-utils gcc make
              pkgconf-pkg-config)
        optional=(flac-devel)
        has() { rpm_has "$1"; }
        add=(sudo zypper install) ;;
    none) pkgs=() ;;
    *) echo "OPENFACE_PKG must be pacman, apt, dnf, zypper or none" >&2; exit 1 ;;
esac
if [ -z "$DESTDIR" ] && ((${#pkgs[@]})); then
    missing=()
    for pkg in "${pkgs[@]}"; do
        has "$pkg" || missing+=("$pkg")
    done
    wanted=()
    for pkg in "${optional[@]}"; do
        has "$pkg" || wanted+=("$pkg")
    done
    ask=
    if ((${#missing[@]})) || [ -t 0 ]; then ask=1; fi
    if ((${#missing[@]})); then
        echo "Installing missing packages: ${missing[*]}"
        "${add[@]}" "${missing[@]}"
    fi
    # on its own, so that declining it, or a release without it, doesn't stop the install
    if ((${#wanted[@]})); then
        if [ -n "$ask" ]; then
            echo "Installing ${wanted[*]}, for recording to FLAC (optional)"
            "${add[@]}" "${wanted[@]}" ||
                echo "Going on without ${wanted[*]}: recordings are WAV files."
        else
            echo "FLAC recording needs ${wanted[*]}: run 'make install' in a terminal to add it."
        fi
    fi
    if [ -n "$pip_pyside" ]; then
        echo "This release has no PySide6 package: installing it for your user with pip…"
        python3 -m pip install --user --break-system-packages PySide6-Essentials
    fi
fi
if [ -z "$DESTDIR" ] && [ "$PKG" = none ] && [ -z "${OPENFACE_PKG:-}" ]; then
    echo "No pacman, apt, dnf or zypper here: install the packages in docs/INSTALL.md yourself."
fi

make engine

# --- files
# The menu entry and the units name the commands by their full path, so neither depends on
# PREFIX/bin being on the session's PATH.
bindir=$(printf '%s' "$PREFIX/bin" | sed 's/[&|\\]/\\&/g')
fill() {    # fill SRC DEST: install SRC with @BINDIR@ filled in
    install -Dm644 /dev/null "$2"
    sed "s|@BINDIR@|$bindir|g" "$1" > "$2"
}
install -Dm755 engine/openface-mixer-engine "$DESTDIR$PREFIX/bin/openface-mixer-engine"
install -Dm755 engine/openface-mixer-recorder "$DESTDIR$PREFIX/bin/openface-mixer-recorder"
rm -rf "$DESTDIR$SHARE"
mkdir -p "$DESTDIR$SHARE"
cp -r openface_mixer "$DESTDIR$SHARE/"
find "$DESTDIR$SHARE" -name __pycache__ -prune -exec rm -rf {} +
fill packaging/openface-mixer.desktop "$DESTDIR$PREFIX/share/applications/openface-mixer.desktop"
install -Dm644 openface_mixer/openface-mixer.svg "$DESTDIR$PREFIX/share/icons/hicolor/scalable/apps/openface-mixer.svg"
fill packaging/openface-mixer-engine.service "$DESTDIR$UNIT_DIR/openface-mixer-engine.service"
fill packaging/openface-mixer-engine@.service "$DESTDIR$UNIT_DIR/openface-mixer-engine@.service"
# a package's PySide6 belongs to the system's Python, whichever one is first on PATH
python=python3
if [ -n "$DESTDIR" ]; then python=/usr/bin/python3; fi
cat > "$DESTDIR$PREFIX/bin/openface-mixer" <<SH
#!/bin/sh
PYTHONPATH="$SHARE\${PYTHONPATH:+:\$PYTHONPATH}" exec $python -m openface_mixer "\$@"
SH
chmod 755 "$DESTDIR$PREFIX/bin/openface-mixer"

if [ -n "$DESTDIR" ]; then
    install -Dm644 -t "$DESTDIR$PREFIX/lib/udev/rules.d" packaging/70-rme-{digiface,babyface-pro,fireface}.rules
    # the GUI's Updates section then leaves updating to the package manager
    echo package > "$DESTDIR$SHARE/install-source"
    exit 0
fi

gtk-update-icon-cache -q -t "$PREFIX/share/icons/hicolor" 2>/dev/null || true
# where this was installed from, for the GUI's update button
if commit=$(git rev-parse HEAD 2>/dev/null); then
    printf '%s\n%s\n' "$PWD" "$commit" > "$SHARE/install-source"
fi

# --- USB access for the hardware mixer (needs root once)
RULE=/etc/udev/rules.d/70-rme-digiface.rules
if ! cmp -s packaging/70-rme-digiface.rules "$RULE"; then
    echo "Installing $RULE so the mixer can talk to the Digiface over USB (needs sudo)…"
    if sudo install -Dm644 packaging/70-rme-digiface.rules "$RULE"; then
        sudo udevadm control --reload || true
        sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=2a39 || true
    else
        echo "  skipped: hardware mixing stays unavailable until the rule is installed"
    fi
fi

# --- Direct Babyface mixer control and Babyface Pro / Pro FS meters.
RULE=/etc/udev/rules.d/70-rme-babyface-pro.rules
if ! cmp -s packaging/70-rme-babyface-pro.rules "$RULE"; then
    echo "Installing $RULE for the Babyface mixer and Babyface Pro / Pro FS meters (needs sudo)…"
    if sudo install -Dm644 packaging/70-rme-babyface-pro.rules "$RULE"; then
        sudo udevadm control --reload || true
        sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=2a39 --attr-match=idProduct=3fc0 || true
        for vendor in 2a39 0424; do
            sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor="$vendor" --attr-match=idProduct=3fc7 || true
        done
    else
        echo "  skipped: the Babyface mixer and Babyface Pro meters need USB access"
    fi
fi

# --- FireWire access for the Fireface 802/800/400 hardware mixer (needs root once)
RULE=/etc/udev/rules.d/70-rme-fireface.rules
if ! cmp -s packaging/70-rme-fireface.rules "$RULE"; then
    echo "Installing $RULE so the mixer can talk to RME FireWire interfaces (needs sudo)…"
    if sudo install -Dm644 packaging/70-rme-fireface.rules "$RULE"; then
        sudo udevadm control --reload || true
        sudo udevadm trigger --subsystem-match=firewire || true
    else
        echo "  skipped: Fireface mixing stays unavailable until the rule is installed"
    fi
fi

# --- engine services. The GUI enables a device's engine once it has seen the interface, so the
# mix is restored at every login. Here the Digiface's is also enabled when one is connected, so
# is the engine of every interface with Desktop Audio devices, and every engine that runs or
# is enabled is restarted so the upgrade takes effect.
login_units=$(PYTHONPATH="$SHARE${PYTHONPATH:+:$PYTHONPATH}" python3 -c '
from openface_mixer import sinks
from openface_mixer.config import load_state, state_file
from openface_mixer.devices import DEVICES
for dev in DEVICES.values():
    if state_file(dev).exists():
        state, _ = load_state(dev)
        if (sinks.active_playback_pairs(state["desktop_endpoints"]) or
                sinks.active_capture_ports(state["desktop_endpoints"])):
            print(dev.service)
' || true)
digiface_connected() {      # a Digiface USB on its standard firmware (engine/digiface_usb.c)
    local vendor
    for vendor in /sys/bus/usb/devices/*/idVendor; do
        [ "$(cat "$vendor" 2>/dev/null)" = 2a39 ] || continue
        case "$(cat "${vendor%idVendor}idProduct" 2>/dev/null)" in 3f8c | 3fa0) return 0 ;; esac
    done
    return 1
}
DIGIFACE=openface-mixer-engine.service
if digiface_connected; then
    systemctl --user enable "$DIGIFACE"
elif [ ! -e "$CONFIG/openface-mixer/state.json" ]; then
    # Older installs enabled it for everyone. Without a saved Digiface mix it was never used:
    # switch it off, with its playback sink that goes nowhere.
    systemctl --user disable --now "$DIGIFACE" 2>/dev/null || true
fi
# Before 0.4.0 the engines were wanted by pipewire.service, so they never started without it:
# enable them again, for the login itself.
for link in "$UNIT_DIR"/pipewire.service.wants/openface-mixer-engine*.service; do
    if [ -L "$link" ]; then
        systemctl --user reenable "$(basename "$link")" || true
    fi
done
units=$(systemctl --user list-units --plain --no-legend 'openface-mixer-engine*' | awk '{print $1}')
if systemctl --user --quiet is-enabled "$DIGIFACE" 2>/dev/null; then
    units="$units $DIGIFACE"
fi
# An engine that starts before the window reads matrix.bin and sinks.conf as the old version
# wrote them: write them again from each saved mix, the way this version does.
PYTHONPATH="$SHARE${PYTHONPATH:+:$PYTHONPATH}" python3 -c '
from openface_mixer.config import refresh_engine_files
refresh_engine_files()
' || true
# Also stops engines started by hand or by the GUI without systemd. Process names are cut to
# 15 characters, so the full name would never match.
pkill -u "$(id -u)" -x openface-mixer- 2>/dev/null || true
systemctl --user daemon-reload
# shellcheck disable=SC2086  # unit names have no spaces: one word each
for unit in $(printf '%s\n' $units | sort -u); do
    systemctl --user restart "$unit"
done
while IFS= read -r unit; do
    if [ -n "$unit" ]; then
        systemctl --user enable --now "$unit"
    fi
done <<< "$login_units"

echo
echo "Installed. Launch 'Openface Mixer' from your app menu or run: $PREFIX/bin/openface-mixer"
