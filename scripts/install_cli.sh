#!/bin/sh
set -eu
root=$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)
bin=${1:-"$HOME/.local/bin"}
mkdir -p "$bin"
ln -s "$root/scripts/fin.py" "$bin/fin"
printf 'Installed %s/fin\n' "$bin"
