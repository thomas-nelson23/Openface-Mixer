#!/usr/bin/env bash
# Build an Openface Mixer .deb for the Debian or Ubuntu release this runs on.
#
#   packaging/deb/build-deb.sh [OUTPUT_DIR]        (default: dist)
#
# On Debian 13, Ubuntu 25.04 and newer it uses the distribution's PySide6 packages. Ubuntu 24.04
# (and so Mint 22) has none, so there the package carries the parts of PySide6 the app uses, in
# /usr/lib/openface-mixer. PYSIDE=system or PYSIDE=bundled chooses by hand.
#
# Needs docs/INSTALL.md's build packages and dpkg-dev, and for a bundled PySide6 python3-pip and
# network access. .github/workflows/packages.yml builds, tests and publishes both.
#
# Based on packaging/deb in LinuxFace Mixer (https://github.com/kordax/LinuxFace-Mixer), a fork
# of Openface Mixer by kordax (Dmitry Morozov), under the same MIT license.
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
# also in a container, where the checkout can belong to another user
git() { command git -c safe.directory="$repo" "$@"; }
mkdir -p "${1:-$repo/dist}"
out=$(cd "${1:-$repo/dist}" && pwd)
cd "$repo"
PYSIDE_VERSION=6.12.1
QT_LIB=/usr/lib/openface-mixer

pyside=${PYSIDE:-}
if [ -z "$pyside" ]; then
    pyside=bundled
    if apt-cache show python3-pyside6.qtwidgets &>/dev/null; then pyside=system; fi
fi
case "$pyside" in system | bundled) ;; *) echo "PYSIDE must be system or bundled" >&2; exit 1 ;; esac

# --- version: the number of a release tag, or that number and the commit past it
version=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' openface_mixer/__init__.py)
[ -n "$version" ] || { echo "no __version__ in openface_mixer/__init__.py" >&2; exit 1; }
if commit=$(git rev-parse --short=7 HEAD 2>/dev/null) &&
        ! git tag --points-at HEAD | grep -qx "v$version"; then
    version="$version+git$(git log -1 --format=%cd --date=format:%Y%m%d%H%M).$commit"
fi
arch=$(dpkg --print-architecture)
name="openface-mixer_${version}_$arch"
if [ "$pyside" = bundled ]; then
    # shellcheck source=/dev/null
    . /etc/os-release
    # sorts below the plain version, so the release's own package replaces it after an upgrade
    # of the distribution
    name="openface-mixer_${version}_$ID${VERSION_ID}_$arch"
    version="$version~$ID$VERSION_ID"
fi
SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct 2>/dev/null || date +%s)}
export SOURCE_DATE_EPOCH

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
root="$work/root"

# --- build in a copy, with Debian's compiler flags: a checkout's own engine is left alone
mkdir "$work/src"
cp -r Makefile engine openface_mixer packaging scripts "$work/src"
cd "$work/src"
make -s clean
CFLAGS="$(dpkg-buildflags --get CFLAGS) $(dpkg-buildflags --get CPPFLAGS)"
CFLAGS="$CFLAGS -Wall -Wextra -Wno-unused-parameter"
LDFLAGS=$(dpkg-buildflags --get LDFLAGS)
export CFLAGS LDFLAGS
DESTDIR="$root" PREFIX=/usr OPENFACE_PKG=none ./scripts/install.sh
strip --strip-unneeded "$root"/usr/bin/openface-mixer-{engine,recorder}
echo deb > "$root/usr/share/openface-mixer/install-source"      # see updater.py
install -Dm755 -t "$root$QT_LIB" packaging/deb/user-setup scripts/uninstall.sh

# --- the parts of PySide6 the app uses, and the Qt libraries those need
binaries=("$root"/usr/bin/openface-mixer-{engine,recorder})
if [ "$pyside" = bundled ]; then
    python3 -m pip install --quiet --disable-pip-version-check --no-deps --no-compile \
        --only-binary :all: --root-user-action=ignore --target "$work/pip" \
        "PySide6-Essentials==$PYSIDE_VERSION" "shiboken6==$PYSIDE_VERSION"
    from="$work/pip/PySide6" to="$root$QT_LIB/PySide6"
    mkdir -p "$to/Qt/lib" "$to/Qt/plugins"
    cp -r "$work/pip/shiboken6" "$root$QT_LIB/"
    rm -rf "$root$QT_LIB"/shiboken6/{include,*.pyi}
    cp "$from"/*.py "$from"/libpyside6.abi3.so.* "$to"
    for module in Core DBus Gui Network Svg Widgets; do
        cp "$from/Qt$module.abi3.so" "$to"
    done
    for plugin in platforms/libq{xcb,wayland,offscreen}.so platformthemes xcbglintegrations \
            platforminputcontexts/lib{compose,ibus}platforminputcontextplugin.so \
            iconengines imageformats/libq{svg,ico,jpeg,gif}.so wayland-decoration-client \
            wayland-graphics-integration-client wayland-shell-integration; do
        mkdir -p "$to/Qt/plugins/$(dirname "$plugin")"
        cp -r "$from/Qt/plugins/$plugin" "$to/Qt/plugins/$plugin"
    done
    # copy each library of Qt's own that something here needs, until nothing is missing
    more=1
    while [ -n "$more" ]; do
        more=
        while read -r lib; do
            if [ -e "$from/Qt/lib/$lib" ] && [ ! -e "$to/Qt/lib/$lib" ]; then
                cp "$from/Qt/lib/$lib" "$to/Qt/lib/"
                more=1
            fi
        done < <(find "$to" -name '*.so*' -exec readelf -d {} + | sed -n 's/.*(NEEDED).*\[\(.*\)\]/\1/p' |
                 sort -u)
    done
    find "$root$QT_LIB" -name '*.so*' -exec chmod 644 {} +
    # the GTK theme plugin is used where GTK is installed, and is no reason to install it
    while IFS= read -r lib; do binaries+=("$lib"); done < <(
        find "$root$QT_LIB" -name '*.so*' ! -name libqgtk3.so)
    sed -i "s|^PYTHONPATH=\"|&$QT_LIB:|" "$root/usr/bin/openface-mixer"
fi

# --- what it depends on
depends="python3 (>= 3.10), alsa-utils, pulseaudio-utils, hicolor-icon-theme"
if [ "$pyside" = system ]; then
    depends+=", python3-pyside6.qtwidgets, python3-pyside6.qtnetwork, python3-pyside6.qtsvg"
fi
mkdir debian
printf 'Source: openface-mixer\n\nPackage: openface-mixer\nArchitecture: any\n' > debian/control
shlibs=$(dpkg-shlibdeps -O --ignore-missing-info -l"$root$QT_LIB/PySide6/Qt/lib" \
    -l"$root$QT_LIB/PySide6" -l"$root$QT_LIB/shiboken6" "${binaries[@]}" 2> "$work/shlibdeps") || {
    cat "$work/shlibdeps" >&2
    exit 1
}
depends+=", ${shlibs#shlibs:Depends=}"
recommends="pipewire, wireplumber, ca-certificates"
# the recorder loads libFLAC by name when it needs it, so nothing above sees it
pkg-config --exists flac || { echo "FLAC recording needs libflac-dev" >&2; exit 1; }
flac=$(readlink -f "$(gcc -print-file-name=libFLAC.so)")
recommends+=", $(dpkg-query -S "*/${flac##*/}" | sed 's/:.*//;q')"

# --- package documentation and control files
doc="$root/usr/share/doc/openface-mixer"
install -Dm644 "$repo/packaging/deb/copyright" "$doc/copyright"
gzip -9nc "$repo/CHANGELOG.md" > "$doc/changelog.gz"
chmod 644 "$doc/changelog.gz"
mkdir "$root/DEBIAN"
install -m755 packaging/deb/{postinst,prerm,postrm} "$root/DEBIAN/"
cat > "$root/DEBIAN/control" <<CONTROL
Package: openface-mixer
Version: $version
Architecture: $arch
Maintainer: thomas-nelson23 <55816943+thomas-nelson23@users.noreply.github.com>
Installed-Size: $(du -sk "$root" | cut -f1)
Depends: $depends
Recommends: $recommends
Suggests: python3-rtmidi
Section: sound
Priority: optional
Homepage: https://github.com/thomas-nelson23/Openface-Mixer
Description: TotalMix-style mixer for RME audio interfaces
 Openface Mixer drives the hardware mixer inside RME's Digiface USB, Babyface
 Pro, Fireface and HDSPe interfaces: submixes, routing matrix, presets, channel
 settings, effects, control room and recording, where the interface has them.
CONTROL
(cd "$root" && find . -path ./DEBIAN -prune -o -type f -printf '%P\0' | LC_ALL=C sort -z |
    xargs -0 md5sum > DEBIAN/md5sums)
chmod -R u+w,go=rX "$root"
find "$root" -newermt "@$SOURCE_DATE_EPOCH" -print0 | xargs -0r touch -hd "@$SOURCE_DATE_EPOCH"
dpkg-deb --root-owner-group -Zxz --build "$root" "$out/$name.deb"
