#!/bin/sh
# Scene CPU mode (menu-idle fix, 2026-10-26).
#
# Stock behavior: this script looped forever re-asserting its mode, so after a
# performance-mode game exited, the MENU stayed pinned at 1416 MHz (high heat,
# fan spinning, fast battery drain).
#
# This copy applies the requested mode only while a game is actually running
# and exits once the menu is back, letting premainui.sh (ondemand, 408-1200 MHz,
# 3 cores online) own the idle state again. scene.sh still killalls and
# relaunches it on every scene event, so per-game modes are unchanged.
#
# Stock original: /mnt/UDISK/.tg5050-setup/backups/menu-cpu-fix-stock/
MODE="$1"
POL0=/sys/devices/system/cpu/cpufreq/policy0
case "$MODE" in
	1) ;;
	0)
		echo ondemand > "$POL0/scaling_governor"
		echo 408000 > "$POL0/scaling_min_freq"
		echo 1128000 > "$POL0/scaling_max_freq"
		exit 0
		;;
	*) exit 0 ;;
esac

game_running() {
	pgrep -f "ra64.trimui|PPSSPP|flycast|dolphin|OpenBOR|azahar|armsx2|/Emus/[A-Za-z0-9_]+/bin/" >/dev/null 2>&1
}

menu_state() {
	echo ondemand > "$POL0/scaling_governor"
	echo 408000 > "$POL0/scaling_min_freq"
	echo 1128000 > "$POL0/scaling_max_freq"
}

seen=0
idle=0
tries=0
while :; do
	echo ondemand > "$POL0/scaling_governor"
	echo 408000 > "$POL0/scaling_min_freq"
	echo 1128000 > "$POL0/scaling_max_freq"
	if game_running; then
		seen=$((seen+1)); idle=0
	elif [ "$seen" -gt 0 ]; then
		idle=$((idle+1))
		[ "$idle" -ge 2 ] && break
	else
		tries=$((tries+1))
		[ "$tries" -ge 2 ] && break
	fi
	sleep 5
done
# Always hand the menu back its idle state, no matter why the loop ended
# (game exited, or the FN toggle re-armed itself with no game at all).
menu_state
exit 0
