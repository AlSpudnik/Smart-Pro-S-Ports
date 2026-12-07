#!/bin/sh
# wifi-alive-keeper.sh - keep /tmp/stay_alive alive for the Wi-Fi Alive
# toggle (TG5050).
#
# The stock OS treats /tmp/stay_alive as a TRANSIENT hint: trimui_inputd
# creates it while a game runs (keep the device awake) and DELETES it when
# the game exits; musicserver removes its own marker when playback stops.
# The Wi-Fi Alive OSD toggle needs the file to EXIST for as long as the
# toggle is on: the patched keymon only skips the standby network teardown
# (and the deep suspend) while the file is there. One deleted marker after
# a game session was enough to kill SSH/SFTP on the next standby - the
# regression this keeper fixes.
#
# Every second: while the persistent toggle flag exists, re-create the
# marker if anything deleted it. When the toggle is off, remove the marker
# again - but only ever our own (content "wifi-alive"), so the stock
# users of the file (musicserver, inputd) are never disturbed.
#
# v1.1 (2026-11-25, audit remediation): every ~30 s the keeper also
# de-duplicates the wlan0 DHCP client. Stock bring-up paths (wifi toggle
# in hardwareservice, the boot guard) can each start `udhcpc -i wlan0`
# without killing the previous one - the audit found two racing
# instances. All but the newest (largest /proc/<pid>/stat starttime) are
# killed; event logging disabled (2026-11-27).
#
# Like standby-watchdog.sh, this keeper re-locates itself to /tmp so it
# never keeps the SD card busy (USB storage mode needs it unmountable).
FLAG=/mnt/UDISK/.tg5050-setup/wifi-alive
STAY=/tmp/stay_alive
MARKER=wifi-alive
DLOG=/dev/null

case "$0" in
    /mnt/sdcard/*|/mnt/SDCARD/*)
        cp "$0" /tmp/wifi-alive-keeper.sh 2>/dev/null \
            && exec /bin/sh /tmp/wifi-alive-keeper.sh
        ;;
esac

N=0
while :; do
    if [ -f "$FLAG" ]; then
        if ! [ -f "$STAY" ]; then
            echo $MARKER > "$STAY"
        fi
    else
        if [ "$(cat "$STAY" 2>/dev/null)" = "$MARKER" ]; then
            rm -f "$STAY"
        fi
    fi
    # every 30th loop (~30 s): keep exactly one udhcpc on wlan0
    N=$((N + 1))
    if [ $((N % 30)) -eq 0 ]; then
        PIDS=$(pgrep -f '[u]dhcpc -i wlan0' 2>/dev/null)
        if [ -n "$PIDS" ] && [ "$(echo "$PIDS" | grep -c .)" -gt 1 ]; then
            KEEP=$(for p in $PIDS; do
                       echo "$(awk '{print $22}' /proc/$p/stat 2>/dev/null || echo 0) $p"
                   done | sort -rn | head -n 1 | cut -d' ' -f2)
            for p in $PIDS; do
                if [ "$p" != "$KEEP" ]; then
                    kill "$p" 2>/dev/null
                    echo "$(date '+%Y-%m-%d %H:%M:%S') udhcpc dedup: killed $p (kept $KEEP)" >> "$DLOG"
                fi
            done
        fi
    fi
    sleep 1
done
