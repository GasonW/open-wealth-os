#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
unset WEALTH_OS_VAULT WEALTH_OS_HOME
export PYTHONDONTWRITEBYTECODE=1 WEALTH_OS_NO_PUSH=1
python3 -B scripts/check_pii.py
python3 -B -m unittest discover
if [ "$#" -gt 0 ]; then
    python3 -B scripts/verify_golden_parity.py "$@"
fi
