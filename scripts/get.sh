#!/usr/bin/env bash
# Openface Mixer in one line:
#
#   curl -fsSL https://raw.githubusercontent.com/thomas-nelson23/Openface-Mixer/main/scripts/get.sh | bash
#
# Clones the repository (or updates the checkout an earlier install came from) and runs
# scripts/install.sh there, which installs any missing packages with pacman, apt, dnf or
# zypper. The checkout stays: the app's Updates section updates and reinstalls from it.
# OPENFACE_DIR chooses where it goes (default ~/.local/src/Openface-Mixer).
#
# Everything is inside main, run on the last line, so a download cut short runs nothing.
set -euo pipefail

main() {
    local repo="${OPENFACE_REPO:-https://github.com/thomas-nelson23/Openface-Mixer.git}"
    local dir="${OPENFACE_DIR:-}" source="$HOME/.local/share/openface-mixer/install-source"

    if [ "$(id -u)" = 0 ]; then
        echo "Run this as yourself, not as root: Openface Mixer installs for your user and" >&2
        echo "asks for sudo itself when it needs it." >&2
        exit 1
    fi

    # an earlier `make install` from a checkout: update that one rather than clone a second
    if [ -z "$dir" ] && [ -r "$source" ]; then
        dir=$(head -n1 "$source")
        [ -d "$dir/.git" ] || dir=
    fi
    dir="${dir:-$HOME/.local/src/Openface-Mixer}"

    if ! command -v git >/dev/null; then
        echo "Installing git (needs sudo)…"
        if command -v pacman >/dev/null; then sudo pacman -S --needed git
        elif command -v apt-get >/dev/null; then sudo apt-get install git
        elif command -v dnf >/dev/null; then sudo dnf install git
        elif command -v zypper >/dev/null; then sudo zypper install git
        else echo "Install git, then run this again." >&2; exit 1
        fi
    fi

    if [ -d "$dir/.git" ]; then
        echo "Updating $dir"
        if [ -n "$(git -C "$dir" status --porcelain --untracked-files=no)" ]; then
            echo "  it has local changes: installing it as it is"
        elif ! git -C "$dir" pull --ff-only --quiet; then
            echo "  could not update it: installing it as it is"
        fi
    elif [ -e "$dir" ] && [ -n "$(ls -A "$dir")" ]; then
        echo "$dir exists and is not an Openface Mixer checkout. Move it, or choose another" >&2
        echo "folder: curl … | OPENFACE_DIR=/some/folder bash" >&2
        exit 1
    else
        echo "Downloading Openface Mixer to $dir"
        mkdir -p "$(dirname "$dir")"
        git clone --quiet "$repo" "$dir"
    fi

    cd "$dir"
    # piped into bash, stdin is this script: the package managers' questions need the terminal
    if [ -t 0 ] || ! { : </dev/tty; } 2>/dev/null; then
        ./scripts/install.sh
    else
        ./scripts/install.sh </dev/tty
    fi
}

main "$@"
