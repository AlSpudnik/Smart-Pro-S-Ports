#!/bin/sh
# 05-standby-saver.sh - start the deep-standby power saver at boot.
#
# Runs before MainUI; the daemon waits until the screen has been on once
# (or until the system has been up 3 minutes) before it ever acts, so the
# boot splash and first menu draw are never touched.
# Log: /tmp/standby-saver.log   Kill switch: System/etc/standby-saver.json
TOOL=/mnt/SDCARD/System/tools/standby-saver.py
[ -f "$TOOL" ] || exit 0
if ! pgrep -f standby-saver.py >/dev/null 2>&1; then
    /usr/bin/python3 "$TOOL" >/dev/null 2>&1 &
fi
WD=/mnt/SDCARD/System/tools/standby-watchdog.sh
[ -f "$WD" ] || exit 0
if ! pgrep -f standby-watchdog.sh >/dev/null 2>&1; then
    /bin/sh "$WD" >/dev/null 2>&1 &
fi
exit 0
