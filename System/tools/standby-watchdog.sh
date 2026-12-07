#!/bin/sh
# standby-watchdog.sh - safety net for standby-saver.py (TG5050).
#
# If the saver daemon stalls or dies while the system is frozen in deep
# standby, this restores the stock power state: CPUs online, DRAM controller
# back to the stock performance governor, MainUI/trimui_osdd resumed.
# Costs one file read every 5 s.
# 2026-11-12: the watchdog re-locates itself to /tmp before looping. Run
# directly from the SD card, the shell keeps the script file open (fd 255)
# and that alone made the SD card unmountable - the USB Storage app could
# never switch the card to USB mode ("umount: target is busy"). The /tmp
# copy holds nothing on the SD card. (The USB app still stops the watchdog
# while the card is exported, so its safety net cannot fight the USB mode
# process handling; 05-standby-saver.sh restarts it afterwards.)
case "$0" in
    /mnt/sdcard/*|/mnt/SDCARD/*)
        cp "$0" /tmp/standby-watchdog.sh 2>/dev/null \
            && exec /bin/sh /tmp/standby-watchdog.sh
        ;;
esac

HB=/tmp/standby-saver.hb
DMC=/sys/class/devfreq/3120000.dmcfreq/governor
LOG=/dev/null
LAST=/tmp/standby-watchdog.last

while :; do
  sleep 5
  now=$(date +%s)
  hb=$(cat "$HB" 2>/dev/null)
  case "$hb" in ''|*[!0-9.]*) continue;; esac
  hb=${hb%.*}
  [ -z "$hb" ] && continue
  age=$((now - hb))
  if [ "$age" -gt 30 ] && [ "$age" -lt 3600 ]; then
    # rate-limit the log to one line per 10 minutes
    last=$(cat "$LAST" 2>/dev/null)
    [ -z "$last" ] && last=0
    if [ $((now - last)) -ge 600 ]; then
      echo "$(date '+%Y-%m-%d %H:%M:%S') watchdog: heartbeat stale (${age}s), restoring stock state" >> "$LOG"
      echo "$now" > "$LAST"
    fi
    echo 1 > /sys/devices/system/cpu/cpu1/online 2>/dev/null
    echo 1 > /sys/devices/system/cpu/cpu4/online 2>/dev/null
    echo performance > "$DMC" 2>/dev/null
    echo 1 > /sys/class/led_anim/enable 2>/dev/null
    # D4 remediation 2026-11-25: thermald too - if the saver died while
# it was frozen, fan supervision must come back with everything else.
for p in $(pidof MainUI trimui_osdd musicserver thermald 2>/dev/null); do
      kill -CONT "$p" 2>/dev/null
    done
  fi
done
