# Deploy OT-2

Deploy the connector to the OT-2 robot.

**Usage:** `/deploy-ot2 [host]`

The host is the robot's Tailscale IP or hostname, or its USB-Ethernet name
(e.g. `340154.local`). Check the user's memory or ask if unknown.

---

Run the canonical script — do not run robot operations outside it:

```sh
sh scripts/deploy.sh $HOST
```

This checks the robot's architecture/Python version, downloads the matching connector
release from the rolling `ot2-latest` GitHub Release (published by the latest successful
"Build OT-2 ARM Wheels" run on `main`), installs it on the robot with `robot/install.sh`
(unpacked once into `/var/sila2_ot2/releases/`, `/` back to read-only afterwards), restarts
`sila2-connector`, and runs `scripts/verify_ot2.sh`. No venv, no Python required on the
robot. See `scripts/README.md` for each step.

If the latest commit on `main` has no completed build yet, wait for it first:

```sh
gh run list --limit 5
gh run watch <run-id> --exit-status
```

If the script reports a failure, show the full error and stop — do not attempt
workarounds outside the scripts. `install.sh` prints a `rm -rf` command for old releases;
don't run it unless the user asks.

To roll back to the release that was active before:

```sh
ssh root@$HOST cat /var/sila2_ot2/previous-release
sh scripts/deploy.sh $HOST --release <that release id>
```
