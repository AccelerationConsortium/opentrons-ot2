#!/bin/sh
# Kept so existing instructions and scripts that call setup_ot2.sh keep working.
# Use scripts/deploy.sh directly; it takes the same arguments.
exec sh "$(dirname "$0")/deploy.sh" "$@"
