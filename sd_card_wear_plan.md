# Plan: Stop the connector from wearing out the OT-2's SD card, and clean up the install

Status: merged to `main` in #54 (2026-12-16) and running on Charlie (release
`3db429e`, the same connector code as `main`'s `1bf231e`). See "After implementation"
below for what the first builds and the hardware deploy turned up.

Differences from the plan as written:

- `verify_ot2.sh` fails whenever `NRestarts` is above 0, rather than only in the first
  10 minutes after a deploy. A deploy restarts the service by hand, which resets the
  count, so any later restart is a crash.
- `deploy.sh` copies `install.sh` alongside the tarball instead of extracting it on the
  robot, and passes the release id, tarball and config path to it as arguments.

## After implementation

### Recovering Charlie

- The old card read normally except its boot partition, which read at about
  100 kB/s. The root filesystem still had the journal from the interrupted deploy
  on 2026-12-03 unreplayed, so the robot hadn't mounted `/` since then. All
  partitions read back without errors.
- The card was imaged partition by partition (including the extended-partition
  tables, which sit in the gaps before `s5` and `s6`) into `~/ot2-sd-clone/`, with
  `sila2-connector` disabled in the copy, and written to a new 32 GB card. The robot
  booted from it with the same contents, including its name ("Charlie").
- Not checked: Charlie's calibration. The connector logs "Deck calibration not found"
  and pipette offsets of (0, 0, 0) at startup. The copy is byte-for-byte, so this was
  the state of the old card too; whether the robot was ever calibrated, or the files
  live somewhere this code doesn't read, is an open question.
- The UGREEN hub's SD slot dropped both cards repeatedly. Use the Mac's own slot
  (with a microSD adapter) for anything that has to read or write a whole card.

### CI

The first builds of the branch failed for reasons unrelated to the change itself:

- **libgpiod download.** `mirrors.edge.kernel.org` returns 404 for
  `libgpiod-1.6.3.tar.gz`, which breaks both builds whenever the Docker cache misses.
  Both Dockerfiles now download it from `cdn.kernel.org` (`2f8c9e2`).
- **Runners without 32-bit ARM.** Some `ubuntu-24.04-arm` runners can't run arm/v7
  binaries, and the build fails at its first `RUN` with
  `exec /bin/sh: exec format error`. Which runner a job gets is up to GitHub. The
  jobs now register QEMU first (`264e344`), so those runners fall back to
  emulation. An emulated py312 build takes about 45 minutes instead of 8.
- **Smoke test timing.** The simulator smoke test slept a fixed 15 s before looking
  for "SiLA server listening"; under emulation the connector wasn't there yet. It now
  polls for up to 2 minutes (`3db429e`).
- **Deployable branch artifacts.** Checksums and the tarball were only made in the
  publish job, which runs on `main`. Each build job now tars its own release before
  upload (`4f82b3f`), so any run's artifact works with `deploy.sh --artifact`.
- GitHub doesn't let `main` use Docker layers cached on a feature branch, so the first
  `main` build after a merge rebuilds everything, including Python and grpc for py310.

### First hardware deploy

- `deploy.sh` installed release `2f8c9e2` in 1:40. `/` was read-only afterwards, the
  connector found both pipettes, the SiLA server came up on 50051, and robot-server
  on `/run/aiohttp.sock`. Nothing homed or moved. It then ran for about 15.5 hours
  with no failures and no restarts.
- **`GET /health` returned 500.** robot-server runs the system's `hostnamectl`, which
  inherited the `LD_LIBRARY_PATH` PyInstaller sets for the connector, loaded the
  bundle's `libcrypto.so.3` and failed with `OPENSSL_3.4.0 not found`. `create_app`
  now restores the original library path before anything starts child processes
  (`967bc6f`). The old one-file build bundled the same `libcrypto`; whether it passed
  the bundle's path on to child processes too wasn't checked. With release
  `3db429e`, `/health` returns 200.
- **`POST /runs` in `verify_ot2.sh` always failed** because it sent `{}`; robot-server
  9.0.0 requires `{"data": {}}`. Fixed in #55.
- Tailscale isn't running on Charlie. That predates this work and isn't covered here.

### Old installs

Robots still running the old unit keep the 5 s restart loop until they're redeployed.
The README, the CHANGELOG and the `ot2-latest` release description carry a warning
with the check (`NRestarts`, entries in `/var/sila2_ot2/tmp`) and the fix. Old
checkouts can't install the new release format: the old `deploy_executable.sh` stops
with "connector binary not found" before it touches the robot.

## What happened

OT-2 "Charlie" (`340154.local`) stopped booting. Its SD card reads normally except
for the boot partition, which reads at about 100 kB/s. The robot's journals on the
card show why the card wore out:

| | |
|---|---|
| Connector starts, 2026-10-29 to 2026-11-29 | 30,255 (about one every 90 s, around the clock) |
| Failure reported on each start | `AssertionError: Task runner was not initialized` |
| Real cause of the failure | robot-server's startup failed because the leaked images folders had hit ext4's subdirectory limit (fixed in `bf2aa28`) |
| Written to the SD card per start | about 81 MB in 3,281 files (PyInstaller one-file extraction into `TMPDIR=/var/sila2_ot2/tmp`) |
| Written in that month alone | about 2.4 TB, plus the matching metadata churn |
| Connector's share of the journal | 1.95 million entries, 183 MB of text; 1.4 GB of journal files under journald's default cap (10% of `/var`, at most 4 GB) |

The last log entry, on 2026-12-03, is a deploy over USB that had made `/`
writable with `mount -o remount,rw /`. The root filesystem's journal still needs
recovery, which shows the robot hasn't mounted `/` since then.

Three things combined to do the damage:

1. **Crash loop.** `Restart=on-failure`, `RestartSec=5`, with no backoff. Nothing
   noticed it for months.
2. **One-file build unpacked on every start.** The plan said "the ~2s extraction
   overhead on first start is negligible" (`single_executable_plan.md`). That held
   only while starts were rare. Commit `8387cf1` (2026-07-23) found `/tmp` full of
   leftover extraction folders from crash/restart cycles, and moved the extraction
   onto the SD card instead of stopping the loop.
3. **robot-server paths left unset.** With no images directory and no persistence
   directory set, robot-server makes new temporary folders, including a new SQLite
   database, on every start.

There are two smaller problems as well. The deploy scripts leave `/` mounted
read-write after they run. And nginx appends to `/data/nginx-access.log` without
limit (49 MB on Charlie), because the image's logrotate rule points at
`/var/log/nginx/*log`, not at the file nginx actually writes, and nothing
schedules logrotate anyway.

## Goals

- Starting the connector writes nothing to the SD card.
- A crash loop backs off, stays bounded in writes, and shows up in `verify`.
- Logs on the SD card stay bounded.
- `/` is read-only again after every install step, including when a step fails or
  the SSH session drops.
- One deploy entry point, laid out like the Flex connector, with no inline unit
  files and no `pkill` workarounds.
- A bad release can be rolled back without downloading anything.
- py310 and py312 robots both stay supported.

## Decisions

| Question | Decision |
|---|---|
| Packaging | PyInstaller **one-folder** build, unpacked once per deploy |
| Install structure | Flex-style: `scripts/deploy.sh` on the laptop, `robot/install.sh` on the robot |
| robot-server database | `OT_ROBOT_SERVER_persistence_directory=/data/opentrons_robot_server` (run history starts empty) |
| robot-server images | `OT_ROBOT_SERVER_images_directory=/data/images`, set in the unit only (see section 4) |
| Restart backoff | 10 s, growing over 6 steps to 15 min; never gives up |
| `pkill` before start | Removed |
| py310 build | Kept, also switched to one-folder |
| PRs | One PR on `fix/robot-server-images-dir`, on top of `bf2aa28` |

## Robot facts this plan relies on

Checked in Charlie's root filesystem image (OT-2 software 9.0.0):

- systemd 256 (`libsystemd-shared-256.so`).
- No `bash`, `findmnt`, `pkill` or `stat`. Busybox provides `install` (with `-D`
  and `-m`), `ln -sfn`, `tar`, `sync`, `readlink`, `cmp` and `sha256sum`.
  `mount` is a separate binary.
- `/var` is its own partition (`/dev/mmcblk0p6`), mounted read-write. `/` is
  mounted read-only.
- The stock `opentrons-robot-server.service` sets
  `OT_ROBOT_SERVER_persistence_directory` twice. The second value, `/data/images`,
  wins (an upstream typo), so the stock database is `/data/images/robot_server.db`.
- robot-server 9.0.0 creates and migrates a fixed persistence directory once, so
  it doesn't write a fresh database on every start.

Not checked: the systemd version and partition layout of older (py310) OT-2
images.

## Changes

### 1. Build: one-folder instead of one-file

- `Dockerfile.build` and `Dockerfile.build.py312`: change `--onefile` to `--onedir`.
  PyInstaller 5.13.2 (pinned in both) writes a flat folder:
  `/exe-output/connector/connector` with the libraries next to it, including
  `libgpiod.so.2`. (`_internal/` only arrived in PyInstaller 6.) Point both smoke
  tests, `--help` and the simulator start, at `/exe-output/connector/connector`.
- `.github/workflows/build-ot2-arm-wheels.yml`: copy the whole folder out of the
  container, write `SHA256SUMS` covering every file, and **tar it in the build
  job itself**, before `actions/upload-artifact` (which drops file modes) sees
  it. That keeps the executable bit, and makes every run's artifact, branch runs
  included, a tarball `deploy.sh --artifact` can install. The publish job only
  republishes the two tarballs as `ot2-connector-arm-py310.tar.gz` and
  `ot2-connector-arm-py312.tar.gz`, with this layout:

  ```text
  connector/              PyInstaller one-folder output
  robot/install.sh
  robot/sila2-connector.service
  robot/journald-sila2.conf
  ot2_config.json
  release.json            {"releaseId": "<git sha>", "python": "3.12"}
  SHA256SUMS
  ```

  The asset names stay the same.

### 2. Laptop side: `scripts/deploy.sh <host> [--artifact FILE.tar.gz] [--release ID]`

This is the only entry point. It replaces `setup_ot2.sh`, `deploy_executable.sh` and
`install_connector_service.sh`.

1. Check the robot: `uname -m` must be `armv7l`. The Python version picks py310 or
   py312, as `setup_ot2.sh` does now. Refuse anything else.
2. Get the tarball: download it from `ot2-latest`, or take `--artifact` (a local
   build, for testing).
3. Copy over, with one `scp`:
   - the **tarball, still compressed**, to
     `/var/sila2_ot2/upload-<releaseId>.tar.gz`;
   - the config, to `/var/sila2_ot2/config.json.new`. That's
     `config/ot2_config.local.json` when it exists, otherwise the shipped
     `ot2_config.json`, as `deploy_executable.sh` does now.
4. Run one `ssh`: extract `robot/install.sh` from the tarball and run it with `sh`.
5. Verify by running `scripts/verify_ot2.sh <host>` (see section 5).

`--release ID` is the rollback: it skips steps 2–3 and runs `install.sh --activate
ID`, which only re-points `current` at a release already on the robot and restarts
the service.

Keep `scripts/setup_ot2.sh` as a one-line wrapper that runs `deploy.sh`, because
`hackathon_demo/setup.sh` and `hackathon_demo/ot2-charlie.md` call it by name.

### 3. Robot side: `robot/install.sh`

Runs under `sh` (the OT-2 has no bash), with `set -eu`. All robot-side steps live
here, in this order:

1. **Unpack the release.** If `/var/sila2_ot2/releases/<releaseId>/` already has
   `.release-complete`, reuse it. Otherwise extract the tarball straight into
   `releases/<releaseId>.tmp/` and check it with `sha256sum -c SHA256SUMS`. Then
   `chmod +x connector/connector` (in case the mode was lost again) and `mv` the
   folder to `releases/<releaseId>/`. Each file is written to the card once. The
   only thing the script deletes itself is a leftover `.tmp` folder from a failed
   earlier attempt. It never deletes a folder that `current` points to.
2. **Preflight:** `releases/<releaseId>/connector/connector --help`. This only
   proves the executable starts on this robot and its libraries load. The CI
   simulator start remains the test for imports and `create_app()`. If either the
   checksum check or the preflight fails, stop here: the running release is still
   active and nothing has been switched.
3. Write `.release-complete`.
4. **Install the config:** `mv config.json.new config.json` in `/var/sila2_ot2/`.
   The config lives outside the release folders, so redeploying the same build with
   a changed config takes effect.
5. **Switch releases:** record the old target of `current` in
   `/var/sila2_ot2/previous-release`, then `ln -sfn releases/<releaseId> current`.
6. **Change the system files.** Set the trap before `/` becomes writable:

   ```sh
   remount_ro() {
       sync
       if ! mount -o remount,ro /; then
           echo "ERROR: / is still mounted read-write. Run 'mount -o remount,ro /' on the robot." >&2
           exit 1
       fi
   }
   trap remount_ro EXIT
   trap 'exit 1' HUP INT TERM

   mount -o remount,rw /
   install -m 644 robot/sila2-connector.service /etc/systemd/system/
   install -D -m 644 robot/journald-sila2.conf /etc/systemd/journald.conf.d/sila2.conf
   for svc in opentrons-robot-server opentrons-status-leds opentrons-gpio-setup; do
       systemctl disable "$svc" || true
   done
   systemctl enable sila2-connector
   systemctl daemon-reload
   trap - EXIT HUP INT TERM
   remount_ro
   ```

   `HUP` covers a dropped SSH session. The signal traps `exit` rather than carry
   on, so the script never keeps going against a read-only `/`. A failed read-only
   remount prints an error and exits non-zero, either on the normal path or from
   the `EXIT` trap.
7. **Restart services:** stop the stock services above,
   `systemctl restart systemd-journald` (to apply the cap), then
   `systemctl restart sila2-connector`.
8. **Clean-up hint, printed only.** List releases other than `current` and
   `previous-release`, the old-layout files (`/var/sila2_ot2/connector`, `bin/`,
   `lib/`, `include/`, `pyvenv.cfg`, `tmp/`) and the size of
   `/data/nginx-access.log`, and print the commands to remove or truncate them
   (`: > /data/nginx-access.log` for the log).

`install.sh` removes the uploaded tarball once the release is marked complete.

### 4. Unit and journald files

`robot/sila2-connector.service`:

```ini
[Unit]
Description=SiLA2 OT-2 Connector
After=network.target opentrons-init-connections.service
Wants=opentrons-init-connections.service
# Never give up for good: an unattended robot has to come back on its own.
StartLimitIntervalSec=0

[Service]
Type=simple
ExecStart=/var/sila2_ot2/current/connector/connector start --app unitelabs.opentrons_ot2:create_app --config-path /var/sila2_ot2/config.json
Environment=RUNNING_ON_PI=true
Environment=OT_SMOOTHIE_ID=AMA
Environment=OT_ROBOT_SERVER_images_directory=/data/images
Environment=OT_ROBOT_SERVER_persistence_directory=/data/opentrons_robot_server
# Back off on repeated failures: 10 s at first, growing to 15 min.
Restart=on-failure
RestartSec=10
RestartSteps=6
RestartMaxDelaySec=15min

[Install]
WantedBy=multi-user.target
```

- No `TMPDIR`: nothing is extracted any more, so the default `/tmp` is fine.
- No `ExecStartPre` `pkill` and no `mkdir`.
- **Set the images directory in one place.** The environment wins over
  `robot_server_images_directory` in the config, so leave that config key unset
  in the shipped `ot2_config.json`. The fallback in `bf2aa28` (a temp folder,
  removed on shutdown) stays for runs outside systemd.
- **Known limits of the backoff:**
  - systemd only resets the restart counter on a manual start or stop. After six
    crashes, even weeks apart, every later crash waits the full 15 minutes. That's
    acceptable, and `verify_ot2.sh` reports the count.
  - A **hang**, for example hardware initialisation stuck, never exits, so
    `Restart=on-failure` never fires and `NRestarts` stays at 0. The Flex covers
    this with `Type=notify` and `WatchdogSec`. That needs readiness and heartbeat
    calls in the connector, so it's a follow-up, not part of this PR.
- `RestartSteps` and `RestartMaxDelaySec` need systemd 254 or later. Charlie has
  256. On an older robot they would be ignored with a warning, leaving a flat 10 s.
  Check the py310 images before relying on the backoff there.

`robot/journald-sila2.conf`:

```ini
[Journal]
SystemMaxUse=200M
```

It sorts after the image's own `log_storage.conf` (which only sets
`Storage=persistent` and `SyncIntervalSec=30s`), so the 200 MB limit wins.

### 5. Verification: `scripts/verify_ot2.sh`

Keep the current checks, and add:

- `systemctl show -p NRestarts --value sila2-connector`: fail if it's above 0
  within 10 minutes of a deploy, warn later on.
- `journalctl --disk-usage`.
- The release `/var/sila2_ot2/current` points to, and `previous-release`.
- Folder counts in `/data/images` and `/data/opentrons_robot_server`, so a
  regression of the leak shows up.
- `/` is read-only: `awk '$2=="/"{print $4}' /proc/mounts` must start with `ro`.
  `findmnt` isn't on the robot.
- Size of `/data/nginx-access.log`: warn above 20 MB.

### 6. Other scripts and docs

- `scripts/switch_mode.sh`: keep it, and use the same `remount_ro` and `trap` as
  `install.sh`. The service list stays as it is.
- Delete `deploy_executable.sh`, `scripts/install_connector_service.sh` and
  `scripts/start_connector.sh`. `systemctl restart sila2-connector` replaces
  `start_connector.sh`.
- Update `README.md`, `scripts/README.md` and `.claude/commands/deploy-ot2.md`
  for the new layout, the single `deploy.sh` entry point and `--release` rollback.
- Mark `single_executable_plan.md` as superseded and point it to this plan.
- `hackathon_demo` (a separate repo): update `ot2-charlie.md` and `OT2_STATUS.md`
  later. They keep working in the meantime through the `setup_ot2.sh` wrapper.
- `CHANGELOG.md`: add an entry.

### 7. Tests

- Shell: run `shellcheck` on `scripts/deploy.sh` and `robot/install.sh`, in CI.
- Unit file: a pytest check that `robot/sila2-connector.service` has no `TMPDIR`
  and no `pkill`, sets both `OT_ROBOT_SERVER_*` variables, has `RestartSteps`, and
  reads the config from `/var/sila2_ot2/config.json`.
- `install.sh` against a fake root: run it with `ROOT=` pointing at a temp folder,
  with `systemctl` and `mount` stubbed out. Check:
  - the release layout, the marker and the executable bit;
  - a checksum mismatch stops before anything is switched;
  - a second run of the same release reuses it but still installs a new config;
  - `--activate` switches back to the previous release;
  - the read-only remount runs after a failed step and after `HUP`, and a failing
    remount exits non-zero.
- Build: the existing CI smoke tests, run against the one-folder layout.

## Rollout for Charlie

1. ~~Write the cloned SD image to the new card~~ (done; booted 2026-12-15).
2. ~~Boot and check that `340154.local` answers on `en7` and accepts SSH~~ (done).
3. ~~Deploy~~: branch builds `2f8c9e2`, then `3db429e` (done; `/health` 200).
4. ~~Land the PR~~ (#54, merged 2026-12-16).
5. Deploy `main`'s build from `ot2-latest` once it's published:
   `scripts/deploy.sh 169.254.219.17`.
6. Watch `NRestarts`, journal size and folder counts for a day.
7. Run the printed clean-up commands by hand once that's confirmed, including
   truncating `/data/nginx-access.log` (48 MB on Charlie).

## Flex follow-up (other repo, not in this PR)

The Flex deploy already installs once into versioned releases, so it has no
per-start writes. It still needs:

- Restart backoff. It currently has `StartLimitIntervalSec=0` with a flat
  `RestartSec=10`.
- The same journald cap.
- The `trap` fix: its `trap cleanup 0 HUP INT TERM` carries on after INT and TERM,
  the same flaw as described in section 3.
- A check on the Flex itself of what its stock robot-server unit sets for the
  images and persistence directories, and whether its `/tmp` is a tmpfs.

## Open risks

- The one-folder build has run on hardware (data paths, `libgpiod`, robot-server,
  SiLA). One difference from one-file showed up there: the library path reaching
  child processes (see "First hardware deploy"). Other differences may only show up
  in features not exercised yet, such as modules or protocol runs.
- CI build time depends on which runner GitHub assigns. A self-hosted ARM runner with
  32-bit support would make it predictable.
- The robot-server database location changes, so run history from the stock
  service (in `/data/images/robot_server.db`) doesn't carry over.
- An OT-2 software update replaces `/` and with it the unit file and journald
  drop-in. That's no different from today. `verify_ot2.sh` catches a missing unit.
- Hangs aren't detected until the watchdog follow-up lands.
