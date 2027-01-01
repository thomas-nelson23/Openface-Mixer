"""scripts/install.sh and uninstall.sh, run for real in a throwaway HOME.

systemctl, pkill, sudo and pacman are stand-ins first on PATH: they log their calls and keep
which units are enabled and running in two files, so the tests see what the scripts would do to
the user's services without touching the machine. id is one too, so the scripts work for a
user who does not exist: uninstall.sh removes that user's engine segments from /dev/shm, and the
real ones may belong to engines that are running. A command the scripts start to use that acts
outside HOME needs a stand-in here too.
"""
import glob
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openface_mixer.devices import DIGIFACE_USB_PIDS, RME_USB_VENDOR, usb_devices

REPO = Path(__file__).resolve().parent.parent
NOBODY = "4000000000"
DIGIFACE = "openface-mixer-engine.service"
FF802 = "openface-mixer-engine@ff802.service"
SYSTEMCTL = r"""#!/bin/bash
echo "systemctl $*" >> "$STUB/log"
for unit; do :; done                    # the last argument
case " $* " in
    *" is-enabled "*) grep -qx "$unit" "$STUB/enabled" ;;
    *" list-units "*) grep -- "${unit%\*}" "$STUB/running" | sed 's/$/ loaded active running/' ;;
    *" enable "*) echo "$unit" >> "$STUB/enabled" ;;
    *" disable "*) sed -i "/^$unit\$/d" "$STUB/enabled" "$STUB/running"
                   rm -f "$HOME/.config/systemd/user/"*.wants/"$unit" ;;
esac
"""
STUBS = {"systemctl": SYSTEMCTL,
         "pkill": '#!/bin/sh\necho "pkill $*" >> "$STUB/log"\n',
         # sudo installs packages and refuses the rest (the udev rules), as when declined
         "sudo": '#!/bin/sh\necho "sudo $*" >> "$STUB/log"\n'
                 'case "$1" in pacman|apt-get|dnf|zypper) exit 0 ;; esac\nexit 1\n',
         "pacman": "#!/bin/sh\nexit 0\n",
         "id": f"#!/bin/sh\necho {NOBODY}\n",
         "gtk-update-icon-cache": "#!/bin/sh\nexit 0\n"}       # would add a cache file


def digiface_connected():
    return any(pid in DIGIFACE_USB_PIDS for pid, _ in usb_devices(RME_USB_VENDOR))


class ScriptTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if subprocess.run(["make", "engine"], cwd=REPO, capture_output=True).returncode:
            raise unittest.SkipTest("the engine does not build here")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home, self.stub = self.tmp / "home", self.tmp / "stub"
        self.config = self.home / ".config"
        self.stub.mkdir()
        for name, text in STUBS.items():
            (self.stub / name).write_text(text)
            (self.stub / name).chmod(0o755)
        self.set_units(enabled=(), running=())

    def set_units(self, enabled, running):
        (self.stub / "enabled").write_text("".join(f"{u}\n" for u in enabled))
        (self.stub / "running").write_text("".join(f"{u}\n" for u in running))

    def run_script(self, name, **env):
        """Run a script; returns its output and the stand-ins' calls since the last run."""
        log = self.stub / "log"
        log.write_text("")
        env = {"HOME": str(self.home), "STUB": str(self.stub),
               "PATH": f"{self.stub}:{os.environ['PATH']}", **env}
        r = subprocess.run(["bash", str(REPO / "scripts" / name)], env=env, text=True,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(r.returncode, 0, r.stdout)
        return r.stdout, log.read_text().splitlines()


class InstallTest(ScriptTest):
    def files(self, root):
        return sorted(str(p.relative_to(root)) for p in root.rglob("*")
                      if not p.is_dir() and "openface_mixer" not in p.parts)

    def test_staged_install_for_a_package(self):
        pkg = self.tmp / "pkg"
        _, calls = self.run_script("install.sh", DESTDIR=str(pkg), PREFIX="/usr")
        self.assertEqual(self.files(pkg), [
            "usr/bin/openface-mixer", "usr/bin/openface-mixer-engine",
            "usr/bin/openface-mixer-recorder",
            "usr/lib/systemd/user/openface-mixer-engine.service",
            "usr/lib/systemd/user/openface-mixer-engine@.service",
            "usr/lib/udev/rules.d/70-rme-babyface-pro.rules",
            "usr/lib/udev/rules.d/70-rme-digiface.rules",
            "usr/lib/udev/rules.d/70-rme-fireface.rules",
            "usr/share/applications/openface-mixer.desktop",
            "usr/share/icons/hicolor/scalable/apps/openface-mixer.svg",
            "usr/share/openface-mixer/install-source"])
        usr = pkg / "usr"
        rules = (usr / "lib/udev/rules.d/70-rme-babyface-pro.rules").read_text()
        self.assertIn('ATTR{idVendor}=="2a39|0424", ATTR{idProduct}=="3fc7"', rules)
        self.assertIn('ATTR{idVendor}=="2a39", ATTR{idProduct}=="3fc0"', rules)
        self.assertTrue((usr / "share/openface-mixer/openface_mixer/app.py").is_file())
        self.assertFalse(list(usr.rglob("__pycache__")))
        self.assertEqual((usr / "share/openface-mixer/install-source").read_text(), "package\n")
        self.assertIn('\nExec="/usr/bin/openface-mixer"\n',
                      (usr / "share/applications/openface-mixer.desktop").read_text())
        self.assertIn('\nExecStart="/usr/bin/openface-mixer-engine"\n',
                      (usr / "lib/systemd/user/openface-mixer-engine.service").read_text())
        self.assertIn('\nExecStart="/usr/bin/openface-mixer-engine" --device %i\n',
                      (usr / "lib/systemd/user/openface-mixer-engine@.service").read_text())
        launcher = (usr / "bin/openface-mixer").read_text()
        self.assertIn('PYTHONPATH="/usr/share/openface-mixer$', launcher)
        self.assertIn(" exec /usr/bin/python3 -m openface_mixer ", launcher)
        # only files are staged: no services, no root, nothing in the builder's home
        self.assertEqual(calls, [])
        self.assertFalse(self.home.exists())

    def test_user_install_then_uninstall(self):
        prefix = self.home / "my apps"            # a prefix other than ~/.local, with a space
        _, calls = self.run_script("install.sh", PREFIX=str(prefix))
        units = self.config / "systemd/user"
        # the checkout it came from is recorded for the update button; a tarball has none
        checkout = (["my apps/share/openface-mixer/install-source"]
                    if (REPO / ".git").exists() else [])
        self.assertEqual(self.files(self.home), [
            ".config/systemd/user/openface-mixer-engine.service",
            ".config/systemd/user/openface-mixer-engine@.service",
            "my apps/bin/openface-mixer", "my apps/bin/openface-mixer-engine",
            "my apps/bin/openface-mixer-recorder",
            "my apps/share/applications/openface-mixer.desktop",
            "my apps/share/icons/hicolor/scalable/apps/openface-mixer.svg"] + checkout)
        self.assertIn(f'\nExec="{prefix}/bin/openface-mixer"\n',
                      (prefix / "share/applications/openface-mixer.desktop").read_text())
        self.assertIn(f'\nExecStart="{prefix}/bin/openface-mixer-engine" --device %i\n',
                      (units / "openface-mixer-engine@.service").read_text())
        if checkout:
            source = (prefix / "share/openface-mixer/install-source").read_text().splitlines()
            self.assertEqual(source[0], str(REPO))
        # engines are stopped by the 15 characters the kernel keeps of their name
        self.assertIn(f"pkill -u {NOBODY} -x openface-mixer-", calls)
        # A connected Babyface must wait for the user to select it. Only a
        # Digiface gets its engine enabled during a fresh install.
        starts = [c for c in calls if " enable " in c or " restart " in c]
        if digiface_connected():
            self.assertEqual(starts, [f"systemctl --user enable {DIGIFACE}",
                                      f"systemctl --user restart {DIGIFACE}"])
        else:
            self.assertEqual(starts, [])
            self.assertIn(f"systemctl --user disable --now {DIGIFACE}", calls)

        rules = [r for r in ("70-rme-digiface.rules", "70-rme-babyface-pro.rules", "70-rme-fireface.rules")
                 if Path("/etc/udev/rules.d", r).exists()]
        if rules and os.access("/etc/udev/rules.d", os.W_OK):
            self.skipTest("uninstall.sh would remove this machine's udev rules")
        autostart = self.config / "autostart"
        autostart.mkdir()
        for name in ("openface-mixer-digiface.desktop", "openface-mixer-ff802.desktop",
                     "another-app.desktop"):
            (autostart / name).write_text("[Desktop Entry]\n")
        mix = self.config / "openface-mixer" / "state.json"
        mix.parent.mkdir()
        mix.write_text("{}")
        self.set_units(enabled=(DIGIFACE, FF802), running=(DIGIFACE, FF802))
        segments = glob.glob("/dev/shm/openface-mixer*")
        out, calls = self.run_script("uninstall.sh", PREFIX=str(prefix))
        self.assertEqual(glob.glob("/dev/shm/openface-mixer*"), segments)
        self.assertEqual(self.files(self.home), [".config/autostart/another-app.desktop",
                                                 ".config/openface-mixer/state.json"])
        for unit in (DIGIFACE, FF802):
            self.assertIn(f"systemctl --user disable --now {unit}", calls)
        self.assertIn(f"pkill -u {NOBODY} -x openface-mixer-", calls)
        self.assertFalse([c for c in calls if c.startswith("sudo")])
        self.assertEqual("sudo rm" in out, bool(rules))      # they are root's: it says how

    def test_the_deb_takes_over_from_a_user_install(self):
        """packaging/deb/user-setup, which the .deb runs as each logged-in user: the copy in the
        home folder goes, its engines go on, and the mixes and login entries stay."""
        if any(Path("/etc/udev/rules.d").glob("70-rme-*")) and os.access("/etc/udev/rules.d",
                                                                         os.W_OK):
            self.skipTest("uninstall.sh would remove this machine's udev rules")
        lib = self.tmp / "lib"
        lib.mkdir()
        for script in ("packaging/deb/user-setup", "scripts/uninstall.sh"):
            shutil.copy(REPO / script, lib)
        self.run_script("install.sh")
        mix = self.config / "openface-mixer" / "state.json"
        mix.parent.mkdir()
        mix.write_text('{"mine": 1}')
        login = self.config / "autostart" / "openface-mixer-ff802.desktop"
        login.parent.mkdir()
        login.write_text(f"[Desktop Entry]\nExec={self.home}/.local/bin/openface-mixer --background\n")
        wants = self.config / "systemd" / "user" / "default.target.wants"
        wants.mkdir()
        for unit in (DIGIFACE, FF802):
            (wants / unit).symlink_to(f"../{unit}")
        self.set_units(enabled=(DIGIFACE, FF802), running=(FF802,))
        _, calls = self.run_script(lib / "user-setup")
        self.assertEqual([f for f in self.files(self.home) if not f.startswith(".cache")],
                         [".config/autostart/openface-mixer-ff802.desktop",
                          ".config/openface-mixer/state.json"])
        self.assertEqual(mix.read_text(), '{"mine": 1}')
        self.assertIn("Exec=/usr/bin/openface-mixer --background", login.read_text())
        self.assertIn(f"systemctl --user enable {DIGIFACE} {FF802}", calls)
        self.assertIn(f"systemctl --user start {FF802}", calls)
        # an upgrade of the package: nothing of the user's is touched, running engines restart
        _, calls = self.run_script(lib / "user-setup")
        self.assertEqual(calls, ["systemctl --user daemon-reload",
                                 "systemctl --user try-restart openface-mixer-engine*"])
        self.assertTrue(login.exists() and mix.exists())

    def test_update_keeps_a_digiface_users_engine(self):
        """Enabled before, a Digiface mix saved: it stays enabled and is restarted once, with
        the Digiface plugged in or not."""
        mix = self.config / "openface-mixer" / "state.json"
        mix.parent.mkdir(parents=True)
        mix.write_text("{}")
        self.set_units(enabled=(DIGIFACE,), running=(DIGIFACE, FF802))
        _, calls = self.run_script("install.sh")
        self.assertFalse([c for c in calls if " disable " in c])
        self.assertEqual(calls.count(f"systemctl --user restart {DIGIFACE}"), 1)
        self.assertEqual(calls.count(f"systemctl --user restart {FF802}"), 1)
        # enabled but not running (it had stopped): started again all the same
        self.set_units(enabled=(DIGIFACE,), running=())
        _, calls = self.run_script("install.sh")
        self.assertFalse([c for c in calls if " disable " in c])
        self.assertEqual(calls.count(f"systemctl --user restart {DIGIFACE}"), 1)

    def test_update_switches_off_a_digiface_engine_nobody_used(self):
        """Older installs enabled the Digiface engine for everyone. With no Digiface connected
        and no Digiface mix ever saved, the update switches it off and leaves the rest."""
        if digiface_connected():
            self.skipTest("a Digiface is connected")
        other = self.config / "openface-mixer" / "ff802" / "state.json"
        other.parent.mkdir(parents=True)
        other.write_text("{}")
        self.set_units(enabled=(DIGIFACE, FF802), running=(DIGIFACE, FF802))
        _, calls = self.run_script("install.sh")
        self.assertIn(f"systemctl --user disable --now {DIGIFACE}", calls)
        self.assertNotIn(f"systemctl --user restart {DIGIFACE}", calls)
        self.assertEqual(calls.count(f"systemctl --user restart {FF802}"), 1)

    def test_update_moves_engines_to_the_login(self):
        """Before 0.4.0 the units were wanted by pipewire.service and so never started without
        PipeWire. An update enables them again for the login (default.target), once."""
        mix = self.config / "openface-mixer" / "state.json"
        mix.parent.mkdir(parents=True)
        mix.write_text("{}")
        wants = self.config / "systemd" / "user" / "pipewire.service.wants"
        wants.mkdir(parents=True)
        for unit in (DIGIFACE, FF802):
            (wants / unit).symlink_to(f"../{unit.split('@')[0]}")
        self.set_units(enabled=(DIGIFACE, FF802), running=(DIGIFACE,))
        _, calls = self.run_script("install.sh")
        for unit in (DIGIFACE, FF802):
            self.assertEqual(calls.count(f"systemctl --user reenable {unit}"), 1)
        units = (self.config / "systemd" / "user" / "openface-mixer-engine.service").read_text()
        self.assertIn("\nWantedBy=default.target\n", units)
        self.assertIn("\nAfter=pipewire.service wireplumber.service\n", units)
        self.assertNotIn("Requires=", units)
        self.assertNotIn("\nWants=", units)     # would start PipeWire where it is kept off
        # the next update finds nothing to move
        for unit in (DIGIFACE, FF802):
            (wants / unit).unlink()
        _, calls = self.run_script("install.sh")
        self.assertFalse([c for c in calls if "reenable" in c])

    def test_update_does_not_bring_back_an_engine_it_switched_off(self):
        if digiface_connected():
            self.skipTest("a Digiface is connected")
        wants = self.config / "systemd" / "user" / "pipewire.service.wants"
        wants.mkdir(parents=True)
        (wants / DIGIFACE).symlink_to(f"../{DIGIFACE}")
        self.set_units(enabled=(DIGIFACE,), running=(DIGIFACE,))
        _, calls = self.run_script("install.sh")
        self.assertIn(f"systemctl --user disable --now {DIGIFACE}", calls)
        self.assertFalse([c for c in calls if "reenable" in c])

    def test_update_restores_services_for_saved_desktop_selections(self):
        from openface_mixer import config, sinks
        from openface_mixer.devices import DEVICES
        with mock.patch.object(config, "CONFIG_DIR", self.config / "openface-mixer"):
            for key in ("digiface", "ff802"):
                dev = DEVICES[key]
                state, _ = config.load_state(dev)
                state["desktop_endpoints"] = [sinks.new_endpoint("Test", "stereo", [sinks.default_pair(dev)])]
                if key != "digiface":
                    state["desktop_endpoints"][0]["inputs"] = [
                        {"ch": 0, "stereo": False}]
                config.save_state(state, dev)
                config.save_sinks(state, dev)
        _, calls = self.run_script("install.sh")
        for unit in (DIGIFACE, FF802):
            self.assertIn(f"systemctl --user enable --now {unit}", calls)

    def missing_packages(self, pkg, **stubs):
        """The package-install call install.sh makes with OPENFACE_PKG=pkg, nothing installed."""
        for name, text in stubs.items():
            (self.stub / name).write_text(text)
            (self.stub / name).chmod(0o755)
        _, calls = self.run_script("install.sh", OPENFACE_PKG=pkg)
        return [c.split() for c in calls if c.split()[:2] == ["sudo", self.MANAGER[pkg]]]

    MANAGER = {"apt": "apt-get", "dnf": "dnf", "zypper": "zypper"}

    def test_missing_packages_on_debian_and_ubuntu(self):
        nothing = "#!/bin/sh\nexit 1\n"
        calls = self.missing_packages("apt", **{"dpkg-query": nothing,
                                                "apt-cache": "#!/bin/sh\nexit 0\n"})
        self.assertEqual(calls[0][:3], ["sudo", "apt-get", "install"])
        self.assertEqual(calls[1:], [["sudo", "apt-get", "install", "libflac-dev"]])
        for pkg in ("python3-pyside6.qtwidgets", "python3-pyside6.qtsvg",
                    "libpipewire-0.3-dev", "libusb-1.0-0-dev", "pulseaudio-utils"):
            self.assertIn(pkg, calls[0])

    def test_declining_the_flac_library_does_not_stop_the_install(self):
        nothing = "#!/bin/sh\nexit 1\n"
        declined = STUBS["sudo"].replace("case", 'case "$*" in *flac*) exit 1 ;; esac\ncase', 1)
        calls = self.missing_packages("apt", **{"dpkg-query": nothing, "sudo": declined,
                                                "apt-cache": "#!/bin/sh\nexit 0\n"})
        self.assertEqual(calls[-1][3:], ["libflac-dev"])
        self.assertTrue((self.home / ".local" / "bin" / "openface-mixer-recorder").exists())

    def test_the_recorder_is_built_again_when_the_flac_library_changes(self):
        tree = self.tmp / "tree"
        (tree / "engine").mkdir(parents=True)
        shutil.copy(REPO / "Makefile", tree)
        for name in ("openface-mixer-recorder.c", "true_peak.h"):
            shutil.copy(REPO / "engine" / name, tree / "engine")
        cc = self.stub / "cc"
        cc.write_text('#!/bin/sh\necho "$*" >> "$STUB/cc-log"\n: > engine/openface-mixer-recorder\n')
        cc.chmod(0o755)
        built = []
        for version in ("", "", "1.4.3", "1.4.3", "1.5.0"):
            pkg_config = self.stub / "pkg-config"
            pkg_config.write_text('#!/bin/sh\ncase "$*" in "--modversion flac") '
                                  f'[ -n "{version}" ] && echo "{version}" ;; esac\n')
            pkg_config.chmod(0o755)
            log = self.stub / "cc-log"
            log.write_text("")
            subprocess.run(["make", "engine/openface-mixer-recorder", f"CC={cc}"], cwd=tree,
                           check=True, capture_output=True,
                           env={**os.environ, "STUB": str(self.stub),
                                "PATH": f"{self.stub}:{os.environ['PATH']}"})
            built.append("flac" if "-DHAVE_FLAC" in log.read_text() else
                         "wav" if log.read_text() else "kept")
        self.assertEqual(built, ["wav", "kept", "flac", "kept", "flac"])

    def test_the_flac_library_alone_never_asks_for_a_password_without_a_terminal(self):
        # an update from inside the app: everything is installed but the optional FLAC headers
        only_flac = ('#!/bin/sh\ncase "$*" in *libflac-dev*) exit 1 ;; esac\n'
                     'echo "install ok installed"\n')
        (self.stub / "dpkg-query").write_text(only_flac)
        (self.stub / "dpkg-query").chmod(0o755)
        (self.stub / "apt-cache").write_text("#!/bin/sh\nexit 0\n")
        (self.stub / "apt-cache").chmod(0o755)
        out, calls = self.run_script("install.sh", OPENFACE_PKG="apt")
        self.assertFalse([c for c in calls if c.split()[:2] == ["sudo", "apt-get"]])
        self.assertIn("FLAC recording needs libflac-dev", out)

    def test_missing_packages_on_fedora_and_opensuse(self):
        nothing = "#!/bin/sh\nexit 1\n"
        dnf = self.missing_packages("dnf", rpm=nothing)
        self.assertEqual(dnf[0][:3], ["sudo", "dnf", "install"])
        for pkg in ("python3-pyside6", "pipewire-devel", "libusb1-devel", "pkgconf-pkg-config"):
            self.assertIn(pkg, dnf[0])
        self.assertEqual(dnf[1][3:], ["flac-devel"])
        zypper = self.missing_packages("zypper", rpm=nothing)
        self.assertEqual(zypper[0][:3], ["sudo", "zypper", "install"])
        self.assertIn("python%d%d-pyside6" % sys.version_info[:2], zypper[0])
        self.assertIn("libusb-1_0-devel", zypper[0])

    def test_no_package_manager(self):
        out, calls = self.run_script("install.sh", OPENFACE_PKG="none")
        self.assertFalse([c for c in calls if c.split()[:2] in (["sudo", m] for m in
                          ("pacman", "apt-get", "dnf", "zypper"))])


class OneLineInstallTest(ScriptTest):
    """scripts/get.sh, from a clone of this checkout instead of GitHub."""
    def setUp(self):
        super().setUp()
        if subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"],
                          capture_output=True).returncode:
            self.skipTest("not a git checkout")
        (self.stub / "id").write_text("#!/bin/sh\necho 1000\n")    # not root

    def test_clones_installs_then_updates_the_same_checkout(self):
        src = self.home / ".local/src/Openface-Mixer"
        source = self.home / ".local/share/openface-mixer/install-source"
        out, _ = self.run_script("get.sh", OPENFACE_REPO=str(REPO))
        self.assertIn(f"Downloading Openface Mixer to {src}", out)
        self.assertEqual(source.read_text().splitlines()[0], str(src))
        self.assertTrue((self.home / ".local/bin/openface-mixer").is_file())
        # run again (from anywhere): the checkout the install came from is updated, not a new one
        out, _ = self.run_script("get.sh", OPENFACE_REPO=str(REPO))
        self.assertIn(f"Updating {src}", out)
        self.assertEqual(source.read_text().splitlines()[0], str(src))

    def test_refuses_a_folder_that_is_not_a_checkout(self):
        other = self.tmp / "taken"
        other.mkdir()
        (other / "notes.txt").write_text("mine")
        r = subprocess.run(["bash", str(REPO / "scripts/get.sh")], text=True,
                           env={"HOME": str(self.home), "STUB": str(self.stub),
                                "PATH": f"{self.stub}:{os.environ['PATH']}",
                                "OPENFACE_DIR": str(other), "OPENFACE_REPO": str(REPO)},
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("is not an Openface Mixer checkout", r.stdout)
        self.assertEqual(os.listdir(other), ["notes.txt"])


if __name__ == "__main__":
    unittest.main()
