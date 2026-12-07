#!/bin/sh
# wifi-boot-guard.sh - make boot-time WiFi connect robust (TG5050 fast boot).
#
# Background: the aic8800 wifi/bt modules load in the background for fast
# boot. hardwareservice starts at ~7 s and enables wifi only if the driver
# has registered wlan0 by then; if the driver is a moment later, the enable
# fails silently and wifi never connects until the user toggles the switch.
#
# This guard waits for the driver, gives the stock bring-up a grace period,
# and only if wifi is enabled in settings and nothing was started, runs the
# exact same bring-up commands hardwareservice uses:
#   ifconfig wlan0 up; wpa_supplicant ...; udhcpc -i wlan0 &
#
# It never touches anything when the stock bring-up worked, when wifi is
# disabled, or when the driver did not load. Log: disabled (2026-11-27)
LOG=/dev/null
: > "$LOG"

say() {
    echo "`cut -d' ' -f1 /proc/uptime`s  $*" >> "$LOG"
}

# 1) wait up to 15 s for the aic8800 driver
i=0
while [ $i -lt 150 ] && ! grep -q aic8800_fdrv /proc/modules; do
    sleep 0.1; i=$((i+1))
done
grep -q aic8800_fdrv /proc/modules || { say "driver not loaded; nothing to do"; exit 0; }
# WiFi-debug remediation 2026-11-25: aic8800_fdrv loads with
# aicwf_intf_dbg_level=1 (interface debug prints into the kernel log).
# Silence it every boot, whichever path loaded the module.
[ -w /sys/module/aic8800_fdrv/parameters/aicwf_intf_dbg_level ] && \
    echo 0 > /sys/module/aic8800_fdrv/parameters/aicwf_intf_dbg_level 2>/dev/null
say "driver loaded"

# 2) wait up to 5 s for wlan0 to appear
i=0
while [ $i -lt 50 ] && ! ifconfig wlan0 >/dev/null 2>&1; do
    sleep 0.1; i=$((i+1))
done
ifconfig wlan0 >/dev/null 2>&1 || { say "no wlan0 interface; nothing to do"; exit 0; }
say "wlan0 present"

# 3) only act when wifi is enabled in the persistent settings
[ "$(/usr/trimui/bin/systemval wifi)" = "1" ] || { say "wifi disabled in settings"; exit 0; }

# 4) grace period: the stock bring-up (hardwareservice) gets 5 s after
#    wlan0 appears to start wpa_supplicant itself
i=0
while [ $i -lt 50 ]; do
    pgrep wpa_supplicant >/dev/null 2>&1 && { say "stock bring-up already running; nothing to do"; exit 0; }
    sleep 0.1; i=$((i+1))
done

# 5) complete the bring-up ourselves, exactly like hardwareservice does
say "stock bring-up did not start wpa_supplicant; completing it"
ifconfig wlan0 up
/usr/sbin/wpa_supplicant -D nl80211 -i wlan0 -c /etc/wifi/wpa_supplicant/wpa_supplicant.conf -O /etc/wifi/sockets > /dev/null 2>&1 &
sleep 1
udhcpc -i wlan0 &
say "wpa_supplicant + udhcpc started"
exit 0
