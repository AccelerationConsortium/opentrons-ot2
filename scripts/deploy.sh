#!/bin/sh
# Deploy the SiLA2 connector to an OT-2, then verify the robot.
#
# Usage:
#   sh scripts/deploy.sh <host>                             latest build of main
#   sh scripts/deploy.sh <host> --artifact <file.tar.gz>    a release tarball you built
#   sh scripts/deploy.sh <host> --release <release id>      roll back to a release that
#                                                            is already on the robot
#
# The latest build comes from the rolling "ot2-latest" GitHub Release, which
# .github/workflows/build-ot2-arm-wheels.yml updates on every push to main. It's a
# public release asset, so curl needs no token.
#
# Uses config/ot2_config.local.json as the robot's config if it exists, otherwise the
# ot2_config.json shipped in the release.
set -eu

usage() {
    echo "Usage: $0 <host> [--artifact <file.tar.gz> | --release <release id>]" >&2
    exit 2
}

HOST="${1:-}"
[ -n "$HOST" ] || usage
shift
ARTIFACT=""
ROLLBACK_ID=""
if [ $# -eq 2 ] && [ "$1" = "--artifact" ]; then
    ARTIFACT="$2"
elif [ $# -eq 2 ] && [ "$1" = "--release" ]; then
    ROLLBACK_ID="$2"
elif [ $# -ne 0 ]; then
    usage
fi

REPO="AccelerationConsortium/opentrons-ot2"
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
REMOTE_BASE="/var/sila2_ot2"
REMOTE_UPLOAD="$REMOTE_BASE/upload"

if [ -n "$ROLLBACK_ID" ]; then
    echo "=== Switching $HOST back to release $ROLLBACK_ID ==="
    ssh "root@$HOST" "sh $REMOTE_BASE/releases/$ROLLBACK_ID/robot/install.sh --activate $ROLLBACK_ID"
    echo ""
    echo "=== Verifying ==="
    exec sh "$REPO_DIR/scripts/verify_ot2.sh" "$HOST"
fi

echo "=== Checking robot compatibility: $HOST ==="
ARCH="$(ssh "root@$HOST" "uname -m")"
PYVER="$(ssh "root@$HOST" "python3 -c 'import sys; print(f\"{sys.version_info.major}.{sys.version_info.minor}\")'")"
if [ "$ARCH" != "armv7l" ]; then
    echo "ERROR: unsupported architecture '$ARCH' (expected armv7l). Refusing to deploy." >&2
    exit 1
fi
# The robot's Python version tells the two OT-2 software generations apart; each needs
# its own build (Dockerfile.build vs Dockerfile.build.py312).
case "$PYVER" in
    3.10) VARIANT="ot2-connector-arm-py310" ;;
    3.12) VARIANT="ot2-connector-arm-py312" ;;
    *)
        echo "ERROR: unsupported robot Python '$PYVER' (expected 3.10 or 3.12). Refusing to deploy." >&2
        exit 1
        ;;
esac
echo "Robot: arch=$ARCH python=$PYVER -> $VARIANT"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

if [ -n "$ARTIFACT" ]; then
    TARBALL="$ARTIFACT"
else
    echo ""
    echo "=== Downloading $VARIANT from the latest main build ==="
    TARBALL="$WORK/$VARIANT.tar.gz"
    if ! curl -sL --fail "https://github.com/$REPO/releases/download/ot2-latest/$VARIANT.tar.gz" -o "$TARBALL"; then
        echo "ERROR: could not download $VARIANT.tar.gz from the 'ot2-latest' release." >&2
        echo "Has the 'Build OT-2 ARM Wheels' workflow finished on main yet? Check:" >&2
        echo "  https://github.com/$REPO/releases/tag/ot2-latest" >&2
        exit 1
    fi
fi

# Unpack locally to read the release id, install.sh and the shipped config.
mkdir "$WORK/release"
tar xzf "$TARBALL" -C "$WORK/release"
RELEASE_ID="$(sed -n 's/.*"releaseId": *"\([^"]*\)".*/\1/p' "$WORK/release/release.json")"
if [ -z "$RELEASE_ID" ]; then
    echo "ERROR: $TARBALL has no releaseId in release.json; it isn't a release tarball." >&2
    exit 1
fi
if [ -f "$REPO_DIR/config/ot2_config.local.json" ]; then
    CONFIG="$REPO_DIR/config/ot2_config.local.json"
    echo "Config: config/ot2_config.local.json (local override)"
else
    CONFIG="$WORK/release/ot2_config.json"
    echo "Config: ot2_config.json from the release"
fi

mkdir "$WORK/upload"
cp "$TARBALL" "$WORK/upload/release.tar.gz"
cp "$WORK/release/robot/install.sh" "$WORK/upload/install.sh"
cp "$CONFIG" "$WORK/upload/config.json"

echo ""
echo "=== Installing release $RELEASE_ID on $HOST ==="
ssh "root@$HOST" "rm -rf $REMOTE_UPLOAD && mkdir -p $REMOTE_UPLOAD"
# -O: the OT-2's dropbear has no SFTP server, so use the legacy SCP protocol.
scp -O "$WORK/upload/release.tar.gz" "$WORK/upload/install.sh" "$WORK/upload/config.json" "root@$HOST:$REMOTE_UPLOAD/"
ssh "root@$HOST" "sh $REMOTE_UPLOAD/install.sh $RELEASE_ID $REMOTE_UPLOAD/release.tar.gz $REMOTE_UPLOAD/config.json && rm -rf $REMOTE_UPLOAD"

echo ""
echo "=== Verifying ==="
sh "$REPO_DIR/scripts/verify_ot2.sh" "$HOST"
