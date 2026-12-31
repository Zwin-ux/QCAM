#!/bin/zsh -f
# Finder entry point for a local source build. Never replaces an earlier installation.
set -eu
umask 077
root="${0:A:h}"
python="${CREATE_PYTHON:-}"
if [[ -z "$python" ]]; then
    for python in /opt/homebrew/bin/python3.12 /usr/local/bin/python3.12 /Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12; do
        [[ -x "$python" ]] && break
    done
fi
if [[ "$python" != /* || ! -x "$python" ]]; then
    print -u2 "Install Python 3.12 for macOS first, or set CREATE_PYTHON to a trusted absolute interpreter path."
    exit 1
fi
exec "$python" -IB "$root/create/tools/install_macos.py" "$@"
