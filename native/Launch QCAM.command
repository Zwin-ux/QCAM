#!/bin/sh
set -eu
umask 077
root=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
: "${QCAM_PYTHON:=python3}"
exec "$QCAM_PYTHON" -I -B "$root/launch.py" "$@"
