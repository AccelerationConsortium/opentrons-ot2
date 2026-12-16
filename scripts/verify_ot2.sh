#!/bin/sh
# Verify both services are up on the robot: Tailscale and the SiLA2 connector. Also
# checks that the connector hasn't been crash-looping, that / is read-only, and prints
# how much the SD card is holding in the places that grew without limit before.
# Every check runs regardless of whether an earlier one failed -- exits non-zero
# only at the end, if anything failed.
# Usage: ./scripts/verify_ot2.sh <host>

HOST="${1:?Usage: $0 <host>}"
FAILED=0

check() {
    label="$1"
    shift
    if ssh "root@$HOST" "$@"; then
        echo "[PASS] $label"
    else
        echo "[FAIL] $label"
        FAILED=1
    fi
}

echo "=== Tailscale ==="
check "start-tailscale service active" systemctl is-active start-tailscale
check "tailscale status" '/data/tailscale_*/tailscale status'

echo ""
echo "=== SiLA2 connector ==="
check "sila2-connector service active" systemctl is-active sila2-connector
check "sila2-connector logs (last 20 lines)" journalctl -u sila2-connector -n 20 --no-pager
# NRestarts counts automatic restarts since the service was last started by hand, so
# any value above 0 means the connector has crashed at least once. Left alone, a crash
# loop runs for months: each start writes to the SD card and adds to the journal.
check "sila2-connector has not crashed since it was started" \
    'n=$(systemctl show -p NRestarts --value sila2-connector); echo "NRestarts=$n"; [ "$n" -eq 0 ]'
# findmnt isn't on the OT-2, so read the mount options from /proc/mounts. The last
# entry for / is the one in effect.
check "root filesystem is mounted read-only" \
    'opts=$(awk "\$2 == \"/\" { o = \$4 } END { print o }" /proc/mounts); echo "/ is mounted $opts"; case "$opts" in ro | ro,*) ;; *) exit 1 ;; esac'

echo ""
echo "=== Storage on the SD card (for comparison between runs) ==="
ssh "root@$HOST" '
echo "Active release:   $(readlink /var/sila2_ot2/current) (previous: $(cat /var/sila2_ot2/previous-release 2>/dev/null || echo none))"
echo "Journal:          $(journalctl --disk-usage | sed "s/^.*take up //")"
echo "/data/images:     $(ls /data/images 2>/dev/null | wc -l) entries"
echo "/data/opentrons_robot_server: $(ls /data/opentrons_robot_server 2>/dev/null | wc -l) entries"
echo "nginx access log: $(du -k /data/nginx-access.log 2>/dev/null | cut -f1) KB"
' || echo "(could not read storage details)"

echo ""
echo "=== opentrons HTTP API (port 31950) ==="
# The systemd/log checks above only prove the process is running -- not that the
# in-process robot-server actually answers. HardwareNotYetInitialized (light
# controller never populated, or hardware init genuinely stuck) shows up here,
# not in "service active".
# Every check below is passed to check() as ONE single-quoted shell argument (never
# split across several), because check() forwards "$@" straight to ssh -- ssh rejoins
# multiple arguments with plain spaces before the remote shell reparses them, which
# silently destroys any quoting boundary between separate arguments. Being one single-
# quoted argument means no literal ' may appear anywhere inside; the heredoc delimiter
# is double-quoted (<<"PYEOF", not <<'PYEOF') for exactly that reason. A double-quoted
# (or single-quoted) heredoc delimiter disables all $/backtick expansion in the body,
# so python's own double-quoted strings inside pass through untouched.
check "GET /health returns 200" 'python3 <<"PYEOF"
import urllib.request
req = urllib.request.Request("http://localhost:31950/health", headers={"Opentrons-Version": "*"})
urllib.request.urlopen(req, timeout=10)
PYEOF'

# POST /runs is the endpoint that actually needs the light controller (see
# _create_app_with_robot_server's docstring) -- /health alone does not exercise it.
# Clean up the created run immediately so repeated verify runs do not accumulate.
# robot-server rejects a body without "data" with 422 ("Field required"), so an empty
# run is {"data": {}}, not {}. Creating and deleting it doesn't move the robot.
check "POST /runs creates a run (201)" 'python3 <<"PYEOF"
import json
import urllib.request
headers = {"Opentrons-Version": "*"}
req = urllib.request.Request("http://localhost:31950/runs", method="POST", headers=headers, data=json.dumps({"data": {}}).encode())
req.add_header("Content-Type", "application/json")
with urllib.request.urlopen(req, timeout=10) as resp:
    run_id = json.load(resp)["data"]["id"]
urllib.request.urlopen(
    urllib.request.Request("http://localhost:31950/runs/" + run_id, method="DELETE", headers=headers),
    timeout=10,
)
PYEOF'

exit $FAILED
