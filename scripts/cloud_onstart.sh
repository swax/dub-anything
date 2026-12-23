#!/bin/sh
# Vast.ai startup script for a dub-anything box (docs/cloud/recovery.md): starts
# cloud_watchdog.sh at every boot. Rent with --onstart scripts/cloud_onstart.sh.
# Vast caps a startup script at about 4 KB, so this one only finds the
# watchdog: the repo's copy once cloud_setup.sh has cloned it, GitHub's before.
W=/workspace/dub-anything/scripts/cloud_watchdog.sh
if [ ! -f "$W" ]; then
  mkdir -p /workspace
  W=/workspace/cloud_watchdog.sh
  curl -fsSL --retry 3 --max-time 60 -o "$W" \
    https://raw.githubusercontent.com/swax/dub-anything/main/scripts/cloud_watchdog.sh || exit 0
fi
bash "$W" > /dev/null 2>> /workspace/watchdog.log
