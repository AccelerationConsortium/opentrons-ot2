# OT-2 Scripts

Everything here does one of three things: **set up Tailscale**, **deploy the connector**,
or **verify the robot is up**. Every script is meant to be run from the repo root
(`sh scripts/<name>.sh <host>`), never inlined by hand on the robot — see AGENTS.md's
"Hardware Driver Rules" / canonical-scripts convention.

The connector ships as a self-contained PyInstaller folder — no venv, no `pip`, no Python
installation required on the robot. Each release is unpacked once, when it's deployed,
into `/var/sila2_ot2/releases/<release id>/`; starting the connector writes nothing to the
SD card. (The earlier one-file executable unpacked itself onto the SD card on every start,
and a crash loop turned that into terabytes of writes. See `../sd_card_wear_plan.md`.)

**Requirements on the machine you run these from:** a POSIX shell (`sh`), an SSH client
(`ssh`/`scp`) with key-based auth to the robot already working, `curl`, and `tar` — all
of which already ship by default on macOS, Linux, and Windows 10+. No GitHub CLI (`gh`),
auth token, or Python needed — `deploy.sh` downloads the release as a `.tar.gz` from a
public release asset, which doesn't require authentication.

## The 3-step flow

### 1. Set up Tailscale — `setup_tailscale.sh` (one-time, per physical robot)

```sh
TS_AUTHKEY=tskey-auth-... sh scripts/setup_tailscale.sh <host>
```

Only needed once, when a robot has never had Tailscale on it (or a reflash wiped `/data`).
Uploads the Tailscale binary, writes the auth key, then calls `install_tailscale_service.sh`.
Skip this step for a robot that's already reachable over Tailscale.

### 2. Deploy the connector — `deploy.sh` (every deploy)

```sh
sh scripts/deploy.sh <host>                            # latest build of main
sh scripts/deploy.sh <host> --artifact <file.tar.gz>   # a release tarball you built
sh scripts/deploy.sh <host> --release <release id>     # roll back to a release on the robot
```

`deploy.sh` runs on your machine and reaches the robot only over SSH. It:

1. Checks the robot's architecture and Python version, and refuses to continue if there's
   no matching build for that OT-2 generation.
2. Downloads the matching release from the rolling `ot2-latest` GitHub Release (published
   automatically on every push to `main`), unless you pass `--artifact`.
3. Copies the release tarball, `robot/install.sh` and the config to the robot in one
   `scp`. The config is `config/ot2_config.local.json` if it exists, otherwise the
   `ot2_config.json` shipped in the release.
4. Runs `robot/install.sh` on the robot over one `ssh` (see below).
5. Runs `verify_ot2.sh`.

`setup_ot2.sh` still works and runs `deploy.sh` with the same arguments.

### 3. Verify everything is up — `verify_ot2.sh`

```sh
sh scripts/verify_ot2.sh <host>
```

Checks `start-tailscale` (+ `tailscale status`), `sila2-connector` (+ its last 20 log
lines), that the connector **hasn't restarted since it was started** (`NRestarts` is 0),
that `/` is read-only, and the HTTP API. Then prints the active and previous release,
the journal size, entry counts in robot-server's directories and the nginx access log
size, so growth shows up between runs. Run it standalone any time you want a health check.

## What `robot/install.sh` does on the robot

1. Unpacks the release into `/var/sila2_ot2/releases/<release id>/`, checks every file
   against `SHA256SUMS`, and checks that `connector --help` runs. If the release is
   already installed (it has `.release-complete`), it's reused.
2. Installs the config as `/var/sila2_ot2/config.json`, outside the releases, so a
   changed config takes effect even when the release is the same.
3. Records the old release in `/var/sila2_ot2/previous-release` and points
   `/var/sila2_ot2/current` at the new one.
4. Remounts `/` read-write just long enough to install `robot/sila2-connector.service`
   and the journald size limit (`robot/journald-sila2.conf`), disable the stock services
   that hold the GPIO lines, and enable `sila2-connector`. `/` goes back to read-only
   even if a step fails or the SSH session drops.
5. Restarts journald and `sila2-connector`.
6. Prints a `rm -rf` command for releases and old-layout files it no longer needs, and
   flags a large nginx access log. **Nothing is deleted automatically.**

To restart the connector by hand: `ssh root@<host> systemctl restart sila2-connector`.

## Everything else in this directory

| Script | Called by | Purpose |
|--------|-----------|---------|
| `install_tailscale_service.sh` | `setup_tailscale.sh` | Write/enable/restart the `start-tailscale` systemd unit |
| `start_tailscale.sh` | the `start-tailscale` systemd unit | Actually starts `tailscaled` and runs `tailscale up` |
| `setup_ot2.sh` | older instructions | Runs `deploy.sh` with the same arguments |

## Not part of the 3-step flow

| Script | Purpose |
|--------|---------|
| `switch_mode.sh` | Toggle the robot between the stock Opentrons app mode and the SiLA2 connector mode; persists across reboot. |
