#!/bin/sh
# Install a connector release on the OT-2 and make it the one that runs. This runs on
# the robot; scripts/deploy.sh copies it over and starts it.
#
# Usage:
#   sh install.sh <release id> <release tarball> <config file>
#       Unpack the release (or reuse it if it's already installed), install the config,
#       and switch to the release.
#   sh install.sh --activate <release id>
#       Switch back to a release that is already installed, e.g. to roll back.
#
# Each release lives in /var/sila2_ot2/releases/<release id>/ and is unpacked once, when
# it's deployed. /var/sila2_ot2/current points at the active one. Nothing here deletes
# an installed release; old ones are listed at the end with the command to remove them.
#
# ROOT is prepended to every path this script writes, so tests can run it against a
# temporary directory with systemctl and mount stubbed out.
set -eu

ROOT="${ROOT:-}"
BASE="$ROOT/var/sila2_ot2"
RELEASES="$BASE/releases"
STOCK_SERVICES="opentrons-robot-server opentrons-status-leds opentrons-gpio-setup"

usage() {
    echo "Usage: $0 <release id> <release tarball> <config file>" >&2
    echo "       $0 --activate <release id>" >&2
    exit 2
}

if [ "${1:-}" = "--activate" ]; then
    [ $# -eq 2 ] || usage
    RELEASE_ID="$2"
    TARBALL=""
    CONFIG=""
else
    [ $# -eq 3 ] || usage
    RELEASE_ID="$1"
    TARBALL="$2"
    CONFIG="$3"
fi

# The release id becomes a directory name, so don't accept anything that could point
# outside $RELEASES.
case "$RELEASE_ID" in
    "" | . | .. | *[!A-Za-z0-9._-]*)
        echo "ERROR: invalid release id '$RELEASE_ID'" >&2
        exit 2
        ;;
esac

RELEASE="$RELEASES/$RELEASE_ID"
current_release="$(basename "$(readlink "$BASE/current" 2>/dev/null || echo none)")"

# 1. Unpack the release, unless it's already installed.
if [ -n "$TARBALL" ]; then
    mkdir -p "$RELEASES"
    if [ -f "$RELEASE/.release-complete" ]; then
        echo "Release $RELEASE_ID is already installed; reusing it."
    else
        if [ -e "$RELEASE" ]; then
            # A release directory without the marker comes from an install that was cut
            # off between moving the files into place and marking them complete.
            if [ "$current_release" = "$RELEASE_ID" ]; then
                echo "ERROR: the active release $RELEASE_ID has no .release-complete marker." >&2
                echo "Deploy a different release, or roll back with --release, before redeploying this one." >&2
                exit 1
            fi
            echo "Removing an incomplete earlier install of $RELEASE_ID."
            rm -rf "$RELEASE"
        fi
        rm -rf "$RELEASE.tmp"
        mkdir "$RELEASE.tmp"
        echo "Unpacking $RELEASE_ID..."
        tar xzf "$TARBALL" -C "$RELEASE.tmp"

        echo "Checking files..."
        if ! (cd "$RELEASE.tmp" && sha256sum -c SHA256SUMS >/dev/null); then
            echo "ERROR: release $RELEASE_ID doesn't match its SHA256SUMS; the copy is damaged." >&2
            (cd "$RELEASE.tmp" && sha256sum -c SHA256SUMS 2>&1 | grep -v ': OK$' | head -20) >&2 || true
            rm -rf "$RELEASE.tmp"
            exit 1
        fi
        # CI's tarballs keep the executable bit, but one rebuilt from a downloaded
        # GitHub artifact wouldn't (artifact upload drops file modes). Setting it here
        # is cheaper than failing on "Permission denied".
        chmod +x "$RELEASE.tmp/connector/connector"

        # This only shows that the executable starts on this robot and finds its
        # libraries. CI's simulator start is the test for imports and create_app().
        echo "Checking that the connector starts..."
        if ! "$RELEASE.tmp/connector/connector" --help >/dev/null; then
            echo "ERROR: release $RELEASE_ID doesn't start on this robot ('connector --help' failed)." >&2
            rm -rf "$RELEASE.tmp"
            exit 1
        fi

        mv "$RELEASE.tmp" "$RELEASE"
        touch "$RELEASE/.release-complete"
    fi
    rm -f "$TARBALL"

    # The config lives outside the releases, so redeploying the same release with a
    # changed config still takes effect.
    mv "$CONFIG" "$BASE/config.json"
else
    if [ ! -f "$RELEASE/.release-complete" ]; then
        echo "ERROR: release $RELEASE_ID isn't installed in $RELEASES." >&2
        exit 1
    fi
fi

# 2. Switch to the release. The link is relative so it stays valid under $ROOT.
if [ "$current_release" != "$RELEASE_ID" ] && [ "$current_release" != "none" ]; then
    echo "$current_release" > "$BASE/previous-release"
fi
ln -sfn "releases/$RELEASE_ID" "$BASE/current"
echo "Active release: $RELEASE_ID"

# 3. Install the unit and journald settings from the release. / is read-only on the
# OT-2. The traps put it back to read-only if anything below fails or the SSH session
# drops; a signal exits rather than carrying on against a read-only /.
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
install -m 644 "$RELEASE/robot/sila2-connector.service" "$ROOT/etc/systemd/system/sila2-connector.service"
mkdir -p "$ROOT/etc/systemd/journald.conf.d"
install -m 644 "$RELEASE/robot/journald-sila2.conf" "$ROOT/etc/systemd/journald.conf.d/sila2.conf"
for svc in $STOCK_SERVICES; do
    systemctl disable "$svc" 2>/dev/null || true
done
systemctl enable sila2-connector
systemctl daemon-reload
trap - EXIT HUP INT TERM
remount_ro

# 4. Restart. The stock services hold the GPIO lines and the serial port the connector
# needs. journald is restarted so the new size limit applies now.
for svc in $STOCK_SERVICES; do
    systemctl stop "$svc" 2>/dev/null || true
done
systemctl restart systemd-journald
systemctl restart sila2-connector
echo "Restarted sila2-connector."

# 5. List what could be cleaned up. Nothing is removed automatically.
previous_release="$(cat "$BASE/previous-release" 2>/dev/null || echo none)"
cleanup=""
for dir in "$RELEASES"/*; do
    [ -d "$dir" ] || continue
    name="$(basename "$dir")"
    if [ "$name" != "$RELEASE_ID" ] && [ "$name" != "$previous_release" ]; then
        cleanup="$cleanup $dir"
    fi
done
# Left over from the one-file executable and the venv installs before it.
for old in connector bin lib include pyvenv.cfg tmp; do
    if [ -e "$BASE/$old" ]; then
        cleanup="$cleanup $BASE/$old"
    fi
done
if [ -n "$cleanup" ]; then
    echo ""
    echo "Not needed any more (kept: current $RELEASE_ID, previous $previous_release). To remove:"
    echo "  rm -rf$cleanup"
fi
# nginx appends every HTTP request to this file, and nothing on the image rotates it.
nginx_log="$ROOT/data/nginx-access.log"
if [ -f "$nginx_log" ]; then
    nginx_log_kb="$(du -k "$nginx_log" | cut -f1)"
    if [ "$nginx_log_kb" -gt 20480 ]; then
        echo ""
        echo "nginx access log is ${nginx_log_kb} KB. To empty it:"
        echo "  : > /data/nginx-access.log"
    fi
fi
