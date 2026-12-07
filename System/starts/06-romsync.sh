#!/bin/sh
# 06-romsync.sh - the ONE boot-time ROM refresh (lazy, end of boot).
#
# runtrimui.sh runs every System/starts/*.sh sequentially in the FOREGROUND
# BEFORE MainUI, so this script returns immediately: the actual sync is a
# detached one-shot that first waits for the menu to appear (boot finished)
# and only then runs. Boot time is not affected, nothing monitors the card,
# and the process exits after a single pass.
#
# Log: disabled (2026-11-27)
/usr/bin/python3 /mnt/SDCARD/System/tools/rom-refresh.py --boot >/dev/null 2>&1 &
exit 0
