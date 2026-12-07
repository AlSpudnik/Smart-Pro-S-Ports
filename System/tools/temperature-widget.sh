#!/bin/sh
# Replacement for the stock static_temperature refresh script.
# Screen off (standby) -> skip: nobody sees the widget, and every refresh
# costs a shell + temperature.sh process chain (standby-saver also freezes
# the OSD daemon, this gate covers the remaining cases like music standby).
[ "$(cat /sys/class/backlight/backlight0/brightness 2>/dev/null)" = "0" ] && exit 0
status=/tmp/trimui_osd/toggle_temperature
mkdir -p "$status" || exit 1
value=$(/bin/sh /mnt/SDCARD/System/tools/temperature.sh 2>/dev/null) || value=N/A
[ -n "$value" ] || value=N/A
printf '%s' "$value" > "$status/temperature.$$" || exit 1
mv -f "$status/temperature.$$" "$status/temperature"
