#!/bin/sh
# Menu CPU governor fix (2026-10-26, simplified 2026-10-29).
#
# Problem: the stock scene/FN keep-loops (com.trimui.cpuperformance.sh,
# com.trimui.cpusave.sh) re-asserted the last game's CPU mode forever, so the
# menu stayed pinned at 1416 MHz: ~53 C, fan at 22/31, heavy idle drain.
#
# This hook runs at every boot before the UI starts and installs the
# game-aware copies from /mnt/SDCARD/System/etc/menu-cpu-fix/ (survives
# firmware updates because the source lives on the SD card), then clears any
# stale keep-loop. premainui.sh re-asserts the idle state right after.
SRC=/mnt/SDCARD/System/etc/menu-cpu-fix
[ -d /usr/trimui/scene ] || exit 0
[ -f "$SRC/com.trimui.cpuperformance.sh" ] || exit 0

cp -f "$SRC/com.trimui.cpuperformance.sh" /usr/trimui/scene/com.trimui.cpuperformance.sh
cp -f "$SRC/com.trimui.cpuperformance.sh" /usr/trimui/apps/fn_editor/com.trimui.cpuperformance.sh
cp -f "$SRC/com.trimui.cpusave.sh" /usr/trimui/apps/fn_editor/com.trimui.cpusave.sh
chmod 755 /usr/trimui/scene/com.trimui.cpuperformance.sh /usr/trimui/apps/fn_editor/com.trimui.cpuperformance.sh /usr/trimui/apps/fn_editor/com.trimui.cpusave.sh 2>/dev/null

# Clear any stale keep-loop; premainui.sh re-applies the idle state right after.
killall com.trimui.cpuperformance.sh com.trimui.cpusave.sh 2>/dev/null
exit 0
