#!/bin/sh
# 07-rm-refresh-hook.sh - keep the stock "Refresh Roms" hook installed.
#
# MainUI resolves "rm" through PATH, and /usr/trimui/bin is first.  The hook
# makes the stock Refresh Roms action run the one-shot ROM sync before it
# wipes the cache DBs, so newly added ROMs appear without a reboot.
#
# The hook lives on the SD card so it survives OS updates; this boot-time
# one-shot copies it into place if the internal file is missing or stale.
# No daemon, no polling.

SRC=/mnt/SDCARD/System/bin/rm-refresh-hook
DST=/usr/trimui/bin/rm

[ -f "$SRC" ] || exit 0
if ! cmp -s "$SRC" "$DST" 2>/dev/null; then
    cp "$SRC" "$DST" && chmod 755 "$DST"
fi
exit 0
