#!/usr/bin/env bash
# Install a built .deb on this system and check that it works: every library is found, the
# engine starts, the recorder writes FLAC, and the window opens on an X server. For a throwaway
# container (it needs root and installs packages): packaging/deb/test-deb.sh FILE.deb
set -euo pipefail
deb=$(realpath "$1")
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends "$deb" >/dev/null

echo "--- libraries"
missing=$(find /usr/bin/openface-mixer-{engine,recorder} /usr/lib/openface-mixer \
    \( -name '*.so*' -o -path '/usr/bin/*' \) ! -name libqgtk3.so -exec ldd {} + |
    grep 'not found' || true)
[ -z "$missing" ] || { echo "$missing"; exit 1; }

echo "--- recommended packages, FLAC"
apt-get install -y -qq "$deb" xvfb xauth >/dev/null
apt-get install -y -qq --reinstall --install-recommends "$deb" >/dev/null
# shellcheck disable=SC2046  # one word per package
apt-get install -y -qq $(dpkg-query -W -f='${Recommends}' openface-mixer | tr -d ',') >/dev/null
[ "$(openface-mixer-recorder --formats)" = "wav flac" ]

echo "--- engine and window"
useradd -m tester
# shellcheck disable=SC2016  # the inner bash expands it
runuser -u tester -- env HOME=/home/tester XDG_RUNTIME_DIR=/tmp xvfb-run -a bash -c '
    set -e
    openface-mixer-engine & engine=$!
    openface-mixer --device digiface > ~/log 2>&1 & window=$!
    for _ in $(seq 60); do
        sleep 0.5
        kill -0 $window || { cat ~/log; exit 1; }
        if openface-mixer --device digiface --dim 2>/dev/null; then ok=1; break; fi
    done
    cat ~/log
    [ -n "$ok" ]
    kill -0 $engine
    kill $window $engine
    ! grep -q Traceback ~/log'

echo "--- removal"
apt-get remove -y -qq openface-mixer >/dev/null
left=$(find /usr/share/openface-mixer /usr/lib/openface-mixer 2>/dev/null || true)
[ -z "$left" ] || { echo "left behind: $left"; exit 1; }
echo "OK: $(basename "$deb")"
