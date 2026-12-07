#!/bin/sh
# hardware-fixes.sh - fast-boot hardware hooks (TG5050 stock OS).
#
# Fast boot: only quick, ordering-critical shell work runs here, before
# MainUI. Everything heavy (python patchers, zram, fan-mode restore, rumble
# gate) lives in the lazy stage: System/starts/04-boot-lazy.sh ->
# System/tools/boot-lazy.py, which waits for the menu and then runs at low
# priority.
#
# Stock thermald owns fan control within the unlocked range; the range is
# re-opened at the exact moments it gets re-locked (game launch:
# tg5050-performance.py; menu restart: the premainui.sh line below).
TOOLS=/mnt/SDCARD/System/tools
cd / || exit 1

# Unlock the fan's user range once for the boot session (pure shell, fast).
/bin/sh "$TOOLS/fan-cap.sh" --once >/dev/null 2>&1

# Kernel console logging: quiet - errors only (console_loglevel 3).
[ -w /proc/sys/kernel/printk ] && echo "3 7 1 3" > /proc/sys/kernel/printk 2>/dev/null

# MainUI re-locks user_max_state at every menu restart (game exit).
# premainui.sh runs right after that write and before the next MainUI
# starts, so it re-opens the range there. Idempotent one-line append,
# re-applied at every boot in case a firmware update resets the file.
PM=/usr/trimui/bin/premainui.sh
MARKER='# TG5050 fan range unlock'
if [ -f "$PM" ] && ! grep -q "$MARKER" "$PM"; then
    # the stock file has no trailing newline; add one before appending
    [ -n "$(tail -c 1 "$PM")" ] && printf '\n' >> "$PM"
    printf '%s\n%s\n' \
        "$MARKER" \
        '/bin/sh /mnt/SDCARD/System/tools/fan-cap.sh --once >/dev/null 2>&1' >> "$PM"
fi

# Fan widget + heavy-tier cpufreq patches (install-hardware-fixes.py) and
# the runtrimui.sh fast-boot patch (boot-fast.py) are applied by the lazy
# boot stage after the menu is up - see 04-boot-lazy.sh.
exit 0
