#!/bin/sh
# toggle_wifialive - "Wi-Fi Alive" OSD toggle (TG5050).
#
# ON:  /tmp/stay_alive is created (with our marker) and a persistent flag is
#      kept on UDISK, so keymon keeps the network up and skips the deep
#      suspend when the display turns off. Restored at boot by boot-lazy.
# OFF: stock standby behavior (screen off -> wifi down -> suspend).
#
# The runtime flag is only removed when we own it (marker match), so other
# stock users of /tmp/stay_alive (musicserver, inputd) are never disturbed.
FLAG=/mnt/UDISK/.tg5050-setup/wifi-alive
STAY=/tmp/stay_alive
MARKER=wifi-alive
STATUS_DIR=/tmp/trimui_osd/toggle_wifialive

mkdir -p "$STATUS_DIR"

if [ $# -eq 0 ] ; then
    value=0
    [ -f "$FLAG" ] && value=1
    echo $value > "$STATUS_DIR/status"
else
    if [ -f "$FLAG" ] ; then
        rm -f "$FLAG"
        if [ "$(cat $STAY 2>/dev/null)" = "$MARKER" ] ; then
            rm -f "$STAY"
        fi
        echo 0 > "$STATUS_DIR/status"
    else
        mkdir -p /mnt/UDISK/.tg5050-setup
        echo on > "$FLAG"
        if ! [ -f "$STAY" ] ; then
            echo $MARKER > "$STAY"
        fi
        echo 1 > "$STATUS_DIR/status"
    fi
fi
