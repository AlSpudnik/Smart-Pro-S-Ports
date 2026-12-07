#!/bin/sh
# FN CPU Power Save (menu-idle fix, 2026-10-26).
#
# Keeps the little cluster in ondemand with a 1200 MHz ceiling while the menu or
# apps are in use, and exits as soon as a game starts so per-game clock control
# (per-EMU cpufreq.sh / tg5050-performance.py) is never fought.
# Floor lowered from the stock 1008 MHz to 408 MHz so the menu can idle as low
# as the firmware allows.
#
# Stock original: /mnt/UDISK/.tg5050-setup/backups/menu-cpu-fix-stock/
POL0=/sys/devices/system/cpu/cpufreq/policy0
case "$1" in
	0)
		echo ondemand > "$POL0/scaling_governor"
		echo 408000 > "$POL0/scaling_min_freq"
		echo 1128000 > "$POL0/scaling_max_freq"
		exit 0
		;;
esac

game_running() {
	pgrep -f "ra64.trimui|PPSSPP|flycast|dolphin|OpenBOR|azahar|armsx2|/Emus/[A-Za-z0-9_]+/bin/" >/dev/null 2>&1
}

while :; do
	if game_running; then exit 0; fi
	echo ondemand > "$POL0/scaling_governor"
	echo 408000 > "$POL0/scaling_min_freq"
	echo 1128000 > "$POL0/scaling_max_freq"
	sleep 5
done
