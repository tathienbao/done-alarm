#!/bin/sh
set -e
dest="${PREFIX:-$HOME/.local}/bin"
mkdir -p "$dest"
cp "$(dirname "$0")/done_alarm.py" "$dest/done-alarm"
chmod +x "$dest/done-alarm"
echo "installed to $dest/done-alarm"
case ":$PATH:" in *":$dest:"*) ;; *) echo "note: add $dest to your PATH" ;; esac
