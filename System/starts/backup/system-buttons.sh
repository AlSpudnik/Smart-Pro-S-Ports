#!/bin/sh
# Protect physical Power/Home handling from game-created virtual input
# devices: keymon must run with the keymon-physical-input.so preload.
#
# This hook starts the preloaded keymon ONCE at boot, before runtrimui.sh's
# runifnecessary launches the stock one. runtrimui.sh sees our instance via
# pgrep and leaves it alone for the whole session - no polling loop, no
# wakeups, no CPU cost.
#
# If keymon ever dies it is restarted stock by runtrimui.sh and stays stock
# until the next reboot (degraded but functional). Update flows that kill
# keymon are the only known trigger; a reboot restores the preload.
SO=/mnt/UDISK/.tg5050-setup/lib/keymon-physical-input.so
[ -f "$SO" ] || SO=/mnt/SDCARD/System/lib/keymon-physical-input.so
[ -f "$SO" ] || exit 0
[ -e /dev/input/event2 ] || exit 0
pidof keymon >/dev/null 2>&1 && exit 0

exec 9>/tmp/tg5050-system-buttons.lock
flock -n 9 || exit 0
mkdir -p /tmp/trimui_inputd
cd /usr/trimui/bin || exit 1
HOME=/mnt/UDISK LD_LIBRARY_PATH=/usr/trimui/lib LD_PRELOAD="$SO" \
    /usr/trimui/bin/keymon 9>&- >/dev/null 2>&1 &
exit 0
