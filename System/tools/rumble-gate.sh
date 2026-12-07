#!/bin/sh
# rumble-gate.sh - fast path for the global Rumble gate (see rumble-gate.py).
# Compares the dropdown's rumblelevel with the last applied state and only
# starts python when they differ (or the vibrator driver got unbound).
#
# Called from boot-lazy.py (boot) and the first line of each
# Emus/<sys>/launch.sh. The flock serializes those callers so a game
# launched right after boot can't race the boot step; it is held on an fd
# the shell keeps open across `exec`, so it covers the python run too.
# No config files are checked or edited any more - see rumble-gate.py.
LOCK=/tmp/rumble-gate.lock
exec 9>"$LOCK"
flock -x -w 5 9 || exit 0

LVL=$(sed -n 's/.*"rumblelevel"[[:space:]]*:[[:space:]]*\([0-9][0-9]*\).*/\1/p' /mnt/UDISK/system.json)
[ -n "$LVL" ] || LVL=4
ST=$(cat /tmp/rumble-gate.state 2>/dev/null)
VIB=/sys/bus/platform/drivers/pwm-vibrator/soc@3000000:pwm_vibrator

if [ "$LVL" = "$ST" ] && [ -e "$VIB" ]; then
    exit 0
fi
exec /usr/bin/python3 /mnt/SDCARD/System/tools/rumble-gate.py
