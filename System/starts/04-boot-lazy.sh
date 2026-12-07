#!/bin/sh
# 04-boot-lazy.sh - fast boot: defer non-critical work until after the menu.
#
# MainUI does not need the ROM-format patch check, hardware patch scripts,
# zram, fan-mode restore, rumble gate or the runtrimui fast-boot patch during
# its first seconds, so they run in the background once the menu is on
# screen. Log: /tmp/boot-lazy.log
TOOL=/mnt/SDCARD/System/tools/boot-lazy.py
[ -f "$TOOL" ] || exit 0
if pgrep -f boot-lazy.py >/dev/null 2>&1; then
    exit 0
fi
/usr/bin/python3 "$TOOL" >/dev/null 2>&1 &
exit 0
