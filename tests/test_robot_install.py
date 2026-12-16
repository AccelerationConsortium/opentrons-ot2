"""Tests for robot/install.sh and the files it installs on the OT-2.

install.sh runs for real under sh, with ROOT pointing at a temporary directory and
stand-in systemctl and mount commands that only record how they were called.
"""

import hashlib
import io
import os
import shutil
import signal
import subprocess
import tarfile
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
ROBOT_DIR = REPO / "robot"
INSTALL_SH = ROBOT_DIR / "install.sh"

pytestmark = pytest.mark.skipif(shutil.which("sha256sum") is None, reason="install.sh needs sha256sum")

# Stand-ins for the robot's systemctl and mount. They append each call to $STUB_LOG.
# STUB_FAIL_ON=<systemctl subcommand> makes that subcommand fail, STUB_SLEEP_ON makes it
# take 2 s, and STUB_FAIL_RO=1 makes the read-only remount fail.
SYSTEMCTL_STUB = """#!/bin/sh
echo "systemctl $*" >> "$STUB_LOG"
if [ "${STUB_SLEEP_ON:-}" = "$1" ]; then sleep 2; fi
if [ "${STUB_FAIL_ON:-}" = "$1" ]; then exit 1; fi
exit 0
"""
MOUNT_STUB = """#!/bin/sh
echo "mount $*" >> "$STUB_LOG"
if [ -n "${STUB_FAIL_RO:-}" ] && [ "$2" = "remount,ro" ]; then exit 1; fi
exit 0
"""
# Stands in for the PyInstaller executable. Shipped without the executable bit, as in a
# tarball rebuilt from a downloaded GitHub artifact, to check install.sh sets it.
CONNECTOR_STUB = "#!/bin/sh\necho connector-stub\n"


class Robot:
    """A temporary root for install.sh, with the stand-in commands on PATH."""

    def __init__(self, tmp_path: Path):
        self.tmp = tmp_path
        self.root = tmp_path / "root"
        (self.root / "etc/systemd/system").mkdir(parents=True)
        (self.root / "var/sila2_ot2").mkdir(parents=True)
        self.base = self.root / "var/sila2_ot2"
        self.log = tmp_path / "calls.log"
        self.log.touch()
        stub_bin = tmp_path / "bin"
        stub_bin.mkdir()
        for name, body in (("systemctl", SYSTEMCTL_STUB), ("mount", MOUNT_STUB)):
            (stub_bin / name).write_text(body)
            (stub_bin / name).chmod(0o755)
        self.env = {
            **os.environ,
            "ROOT": str(self.root),
            "PATH": f"{stub_bin}{os.pathsep}{os.environ['PATH']}",
            "STUB_LOG": str(self.log),
        }

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines()

    def release_tarball(self, release_id: str, *, damage: bool = False) -> Path:
        """Builds a release tarball laid out like the ones CI publishes.

        With damage=True, a file is changed after SHA256SUMS was written.
        """
        files = {
            "connector/connector": CONNECTOR_STUB,
            "connector/libexample.so": "not really a library\n",
            "robot/install.sh": INSTALL_SH.read_text(),
            "robot/sila2-connector.service": (ROBOT_DIR / "sila2-connector.service").read_text(),
            "robot/journald-sila2.conf": (ROBOT_DIR / "journald-sila2.conf").read_text(),
            "ot2_config.json": "{}\n",
            "release.json": f'{{"releaseId": "{release_id}", "python": "3.12"}}\n',
        }
        sums = "".join(f"{hashlib.sha256(body.encode()).hexdigest()}  ./{name}\n" for name, body in files.items())
        files["SHA256SUMS"] = sums
        if damage:
            files["connector/libexample.so"] = "changed in transit\n"

        tarball = self.tmp / f"{release_id}.tar.gz"
        with tarfile.open(tarball, "w:gz") as tar:
            for name, body in files.items():
                data = body.encode()
                info = tarfile.TarInfo(f"./{name}")
                info.size = len(data)
                info.mode = 0o644
                tar.addfile(info, io.BytesIO(data))
        return tarball

    def install(self, release_id: str, config: str = '{"name": "test"}\n', **kwargs) -> subprocess.CompletedProcess:
        tarball = self.release_tarball(release_id, damage=kwargs.pop("damage", False))
        config_file = self.tmp / f"config-{release_id}.json"
        config_file.write_text(config)
        return self.run(release_id, str(tarball), str(config_file), **kwargs)

    def run(self, *args: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["sh", str(INSTALL_SH), *args],
            env={**self.env, **(extra_env or {})},
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def current(self) -> str:
        return os.readlink(self.base / "current")


@pytest.fixture
def robot(tmp_path):
    return Robot(tmp_path)


def test_install_unpacks_and_activates_the_release(robot):
    result = robot.install("abc123")
    assert result.returncode == 0, result.stderr

    release = robot.base / "releases/abc123"
    assert (release / ".release-complete").is_file()
    assert os.access(release / "connector/connector", os.X_OK)
    assert robot.current() == "releases/abc123"
    assert (robot.base / "config.json").read_text() == '{"name": "test"}\n'
    assert (robot.root / "etc/systemd/system/sila2-connector.service").read_text() == (
        ROBOT_DIR / "sila2-connector.service"
    ).read_text()
    assert (robot.root / "etc/systemd/journald.conf.d/sila2.conf").is_file()
    # The uploaded tarball is removed once the release is installed.
    assert not (robot.tmp / "abc123.tar.gz").exists()

    calls = robot.calls()
    assert calls.index("mount -o remount,rw /") < calls.index("systemctl daemon-reload")
    assert calls.index("systemctl daemon-reload") < calls.index("mount -o remount,ro /")
    assert calls.index("mount -o remount,ro /") < calls.index("systemctl restart sila2-connector")
    assert "systemctl enable sila2-connector" in calls
    assert "systemctl disable opentrons-robot-server" in calls


def test_reinstalling_a_release_reuses_it_but_installs_the_new_config(robot):
    assert robot.install("abc123").returncode == 0
    marker = robot.base / "releases/abc123/connector/left-by-first-install"
    marker.touch()

    result = robot.install("abc123", config='{"name": "changed"}\n')
    assert result.returncode == 0, result.stderr

    assert "already installed" in result.stdout
    assert marker.exists(), "the release was unpacked again instead of reused"
    assert (robot.base / "config.json").read_text() == '{"name": "changed"}\n'


def test_a_damaged_release_is_refused_before_anything_changes(robot):
    assert robot.install("good").returncode == 0
    calls_before = robot.calls()

    result = robot.install("damaged", damage=True)

    assert result.returncode != 0
    assert "doesn't match its SHA256SUMS" in result.stderr
    assert not (robot.base / "releases/damaged").exists()
    assert not (robot.base / "releases/damaged.tmp").exists()
    assert robot.current() == "releases/good"
    assert robot.calls() == calls_before


def test_activate_switches_back_to_the_previous_release(robot):
    assert robot.install("first").returncode == 0
    assert robot.install("second").returncode == 0
    assert (robot.base / "previous-release").read_text().strip() == "first"

    result = robot.run("--activate", "first")
    assert result.returncode == 0, result.stderr

    assert robot.current() == "releases/first"
    assert (robot.base / "previous-release").read_text().strip() == "second"
    assert robot.calls()[-1] == "systemctl restart sila2-connector"


def test_activate_refuses_a_release_that_is_not_installed(robot):
    result = robot.run("--activate", "missing")

    assert result.returncode != 0
    assert "isn't installed" in result.stderr
    assert robot.calls() == []


def test_release_ids_that_could_escape_the_releases_directory_are_refused(robot):
    result = robot.run("--activate", "../etc")

    assert result.returncode == 2
    assert "invalid release id" in result.stderr


def test_root_is_remounted_read_only_when_a_step_fails(robot):
    result = robot.install("abc123", extra_env={"STUB_FAIL_ON": "daemon-reload"})

    assert result.returncode != 0
    calls = robot.calls()
    assert calls[-1] == "mount -o remount,ro /"
    assert "systemctl restart sila2-connector" not in calls


def test_a_failed_read_only_remount_is_reported(robot):
    result = robot.install("abc123", extra_env={"STUB_FAIL_RO": "1"})

    assert result.returncode == 1
    assert "/ is still mounted read-write" in result.stderr
    assert "systemctl restart sila2-connector" not in robot.calls()


def test_root_is_remounted_read_only_when_the_ssh_session_drops(robot):
    tarball = robot.release_tarball("abc123")
    config_file = robot.tmp / "config.json"
    config_file.write_text("{}\n")
    process = subprocess.Popen(
        ["sh", str(INSTALL_SH), "abc123", str(tarball), str(config_file)],
        env={**robot.env, "STUB_SLEEP_ON": "enable"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    # Hang up while / is writable, during `systemctl enable`.
    deadline = time.monotonic() + 30
    while "systemctl enable sila2-connector" not in robot.calls():
        assert time.monotonic() < deadline, "install.sh never reached systemctl enable"
        time.sleep(0.05)
    process.send_signal(signal.SIGHUP)
    process.wait(timeout=30)

    assert process.returncode != 0
    calls = robot.calls()
    assert calls[-1] == "mount -o remount,ro /"
    assert "systemctl daemon-reload" not in calls


def test_unit_file_runs_the_active_release_without_writing_to_the_sd_card():
    lines = (ROBOT_DIR / "sila2-connector.service").read_text().splitlines()
    settings = [line for line in lines if line and not line.startswith("#")]

    assert "ExecStart=/var/sila2_ot2/current/connector/connector start" in "\n".join(settings)
    assert "--config-path /var/sila2_ot2/config.json" in "\n".join(settings)
    # A one-file build unpacked itself into TMPDIR on every start; nothing should need
    # TMPDIR now, and the pkill workaround is gone with the old installer.
    assert not any(line.startswith("Environment=TMPDIR") for line in settings)
    assert not any("pkill" in line for line in settings)
    assert "Environment=OT_ROBOT_SERVER_images_directory=/data/images" in settings
    assert "Environment=OT_ROBOT_SERVER_persistence_directory=/data/opentrons_robot_server" in settings
    assert "RestartSteps=6" in settings
    assert "RestartMaxDelaySec=15min" in settings
